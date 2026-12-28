#!/usr/bin/env bash
set -euo pipefail
[[ $# -eq 8 ]] || { echo "usage: $0 <ab-image> <esp-image> <system-size-image> <seed-tool> <kernel> <kernel-meta> <initfs> <gpt-probe>" >&2; exit 2; }
image=$1
esp_image=$2
system_image=$3
seed_tool=$4
kernel=$5
kernel_meta=$6
initfs=$7
gpt_probe=$8
temp_dir=$(mktemp -d "$(dirname "$image")/ab-layout-test.XXXXXX")
trap 'rm -rf -- "$temp_dir"' EXIT

esp_mb=$(( $(stat -c %s "$esp_image") / 1048576 ))
system_mb=$(( $(stat -c %s "$system_image") / 1048576 ))
data_mb=128
state_mb=1
boot_mb=128
esp_start=1
boot_a_start=$((esp_start + esp_mb))
a_start=$((boot_a_start + boot_mb))
boot_b_start=$((a_start + system_mb))
b_start=$((boot_b_start + boot_mb))
data_start=$((b_start + system_mb))
state_start=$((data_start + data_mb))
disk_mb=$((state_start + state_mb + 1))
[[ $(stat -c %s "$image") -eq $((disk_mb * 1048576)) ]]

sfdisk -J "$image" | jq -e \
    --argjson esp_start "$((esp_start * 2048))" --argjson esp_size "$((esp_mb * 2048))" \
    --argjson boot_a_start "$((boot_a_start * 2048))" --argjson boot_b_start "$((boot_b_start * 2048))" \
    --argjson boot_size "$((boot_mb * 2048))" \
    --argjson a_start "$((a_start * 2048))" --argjson b_start "$((b_start * 2048))" \
    --argjson system_size "$((system_mb * 2048))" \
    --argjson data_start "$((data_start * 2048))" --argjson data_size "$((data_mb * 2048))" \
    --argjson state_start "$((state_start * 2048))" --argjson state_size "$((state_mb * 2048))" '
    .partitiontable.label == "gpt" and .partitiontable.sectorsize == 512 and
    (.partitiontable.partitions | length) == 7 and
    (.partitiontable.partitions[0] | .start == $esp_start and .size == $esp_size and .name == "mochiOS ESP") and
    (.partitiontable.partitions[1] | .start == $boot_a_start and .size == $boot_size and .name == "mochiOS Boot A" and (.type | ascii_downcase) == "6d6f6368-694f-5300-8000-6d5061727404") and
    (.partitiontable.partitions[2] | .start == $a_start and .size == $system_size and .name == "mochiOS System A" and (.type | ascii_downcase) == "6d6f6368-694f-5300-8000-6d5061727401") and
    (.partitiontable.partitions[3] | .start == $boot_b_start and .size == $boot_size and .name == "mochiOS Boot B" and (.type | ascii_downcase) == "6d6f6368-694f-5300-8000-6d5061727404") and
    (.partitiontable.partitions[4] | .start == $b_start and .size == $system_size and .name == "mochiOS System B" and (.type | ascii_downcase) == "6d6f6368-694f-5300-8000-6d5061727401") and
    (.partitiontable.partitions[5] | .start == $data_start and .size == $data_size and .name == "mochiOS Data" and (.type | ascii_downcase) == "6d6f6368-694f-5300-8000-6d5061727402") and
    (.partitiontable.partitions[6] | .start == $state_start and .size == $state_size and .name == "mochiOS Boot State" and (.type | ascii_downcase) == "6d6f6368-694f-5300-8000-6d5061727403")
    ' >/dev/null

esp_guid=$(sfdisk -J "$image" | jq -er '.partitiontable.partitions[0].uuid')
"$gpt_probe" "$image" "$esp_guid" "$((esp_start * 2048))" "$((esp_start * 2048 + esp_mb * 2048 - 1))"
if "$gpt_probe" "$image" "00000000-0000-0000-0000-000000000001" \
    "$((esp_start * 2048))" "$((esp_start * 2048 + esp_mb * 2048 - 1))" >/dev/null 2>&1; then
    echo "GPT identity probe accepted the wrong ESP GUID" >&2
    exit 1
fi

cmp -s "$esp_image" <(dd if="$image" bs=1M skip="$esp_start" count="$esp_mb" status=none)
initfs_image=$initfs
initfs_source=$(dirname "$initfs")/mdp-initfs
for bundle in disk; do
    manifest="$initfs_source/$bundle.cext/manifest.toml"
    expected_abi=$(sed -n 's/^abi = \([0-9][0-9]*\)$/\1/p' "$manifest")
    [[ $expected_abi =~ ^[1-9][0-9]*$ ]] || { echo "invalid $bundle CEXT ABI" >&2; exit 1; }
    debugfs -R "dump /$bundle.cext/entry $temp_dir/$bundle.entry" "$initfs_image" >/dev/null 2>&1
    [[ -s "$temp_dir/$bundle.entry" ]] || { echo "missing $bundle CEXT in initfs" >&2; exit 1; }
    cmp -s "$manifest" <(debugfs -R "cat /$bundle.cext/manifest.toml" "$initfs_image" 2>/dev/null)
    [[ $(dd if="$temp_dir/$bundle.entry" bs=1 count=4 status=none) == MCEX ]] || {
        echo "invalid $bundle CEXT package magic" >&2; exit 1;
    }
    read -r abi_low abi_high < <(od -An -tu1 -j4 -N2 "$temp_dir/$bundle.entry")
    [[ $((abi_low + abi_high * 256)) -eq $expected_abi ]] || {
        echo "$bundle CEXT package ABI does not match its manifest" >&2; exit 1;
    }
done
if debugfs -R 'ls -p /' "$initfs_image" 2>/dev/null \
    | awk -F/ '$6 == "ext2.cext" { found=1 } END { exit !found }'; then
    echo "retired filesystem CEXT must not be staged in initfs" >&2
    exit 1
fi
boot_a_image=$temp_dir/boot-a.img
boot_b_image=$temp_dir/boot-b.img
dd if="$image" of="$boot_a_image" bs=1M skip="$boot_a_start" count="$boot_mb" status=none
dd if="$image" of="$boot_b_image" bs=1M skip="$boot_b_start" count="$boot_mb" status=none
cmp -s "$boot_a_image" "$boot_b_image"
[[ $(dd if="$boot_a_image" bs=1 count=8 status=none | od -An -tx1 | tr -d ' \n') == 4d4f534c4f540000 ]] || {
    echo "invalid Boot slot magic" >&2; exit 1;
}
[[ $(od -An -tu1 -j12 -N1 "$boot_a_image" | tr -d ' ') -eq 1 ]] || {
    echo "invalid Boot slot architecture" >&2; exit 1;
}
[[ $(od -An -tu8 -j16 -N8 "$boot_a_image" | tr -d ' ') -eq $((boot_mb * 1048576)) ]] || {
    echo "invalid Boot slot image size" >&2; exit 1;
}
for specification in "manifest:24:$temp_dir/system.manifest" "kernel:40:$kernel" "kernel-meta:56:$kernel_meta" "initfs:72:$initfs"; do
    IFS=: read -r name field expected <<< "$specification"
    offset=$(od -An -tu8 -j "$field" -N8 "$boot_a_image" | tr -d ' ')
    length=$(od -An -tu8 -j "$((field + 8))" -N8 "$boot_a_image" | tr -d ' ')
    [[ $offset =~ ^[1-9][0-9]*$ && $length =~ ^[1-9][0-9]*$ ]] || {
        echo "invalid $name Boot slot region" >&2; exit 1;
    }
    extracted=$temp_dir/$name
    dd if="$boot_a_image" of="$extracted" bs=1M iflag=skip_bytes,count_bytes \
        skip="$offset" count="$length" status=none
    if [[ $name == manifest ]]; then
        [[ $length -eq 292 ]] || { echo "invalid System signature manifest length" >&2; exit 1; }
    else
        cmp -s "$expected" "$extracted" || { echo "Boot slot $name differs from build output" >&2; exit 1; }
    fi
done
system_a_image=$temp_dir/system-a.img
system_b_image=$temp_dir/system-b.img
dd if="$image" of="$system_a_image" bs=1M skip="$a_start" count="$system_mb" status=none
dd if="$image" of="$system_b_image" bs=1M skip="$b_start" count="$system_mb" status=none
cmp -s "$system_a_image" "$system_b_image"
for path in \
    /system/.installed \
    /system/bin/msh \
    /system/applications/Binder.app/entry.elf \
    /system/libraries/fonts/InterVariable.ttf \
    /system/libraries/wallpapers/default.png \
    /system/services/service-manager.service; do
    debugfs -R "stat $path" "$system_a_image" 2>/dev/null | grep -q 'Type:' || {
        echo "system partition is missing $path" >&2; exit 1;
    }
done
for path in /home /var /tmp /bin /applications /libraries; do
    if debugfs -R "stat $path" "$system_a_image" 2>&1 | grep -q 'Type:'; then
        echo "system partition unexpectedly contains data path $path" >&2; exit 1;
    fi
done
"$seed_tool" "$temp_dir/expected-state.img"
cmp -s "$temp_dir/expected-state.img" <(dd if="$image" bs=1M skip="$state_start" count="$state_mb" status=none)

magic=$(dd if="$image" bs=1 skip=$((data_start * 1048576 + 1080)) count=2 status=none | od -An -tx1 | tr -d ' \n')
[[ $magic == 53ef ]] || { echo "data partition has no ext filesystem superblock" >&2; exit 1; }
data_image=$temp_dir/data.img
dd if="$image" of="$data_image" bs=1M skip="$data_start" count="$data_mb" status=none
for directory in /bin /applications /libraries /libraries/fonts /home/root /var/config /var/lib/accounts /var/lib/diagnostics /var/lib/packages /var/lib/security /var/log/services /tmp; do
    debugfs -R "stat $directory" "$data_image" 2>/dev/null | grep -q 'Type: directory' || {
        echo "data partition is missing $directory" >&2; exit 1;
    }
done
owners=$(dirname "$image")/rootfs/.mochios-ownership
if [[ -f $owners ]]; then
    while read -r path uid gid; do
        [[ $path == libraries/users/* ]] || continue
        debugfs -R "stat /$path" "$data_image" 2>/dev/null |
            grep -Eq "User: +$uid +Group: +$gid( |$)" || {
                echo "wrong Data owner for $path" >&2; exit 1;
            }
    done < "$owners"
fi
for db in users.db groups.db; do
    path=/var/lib/accounts/$db
    cmp -s "$(dirname "$image")/rootfs$path" <(debugfs -R "cat $path" "$data_image" 2>/dev/null) || {
        echo "data partition has the wrong initial $db" >&2; exit 1;
    }
    metadata=$(debugfs -R "stat $path" "$data_image" 2>/dev/null)
    if ! grep -Eq 'Type: +regular +Mode: +0600( |$)' <<< "$metadata" ||
       ! grep -Eq 'User: +0 +Group: +0( |$)' <<< "$metadata"; then
        echo "unsafe ownership or permissions on $path" >&2; exit 1
    fi
done
for path in /system /system/bin /system/applications /system/libraries; do
    if debugfs -R "stat $path" "$data_image" 2>&1 | grep -q 'Type:'; then
        echo "data partition unexpectedly contains system path $path" >&2; exit 1;
    fi
done
echo "A/B layout validated: per-slot boot assets, two identical system slots, seeded data, initialized boot state"
