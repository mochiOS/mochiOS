#!/usr/bin/env bash
# mmake build 後に実行する。試験版の filesystem.service は一時イメージだけに組み込む。
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
case ${1:-} in
    '') export DIRECTORY_FEATURE=directory-acceptance; target=system-data-directory-update-test ;;
    integrity) export DIRECTORY_FEATURE=content-acceptance; target=system-data-directory-readback-test ;;
    loss) export DIRECTORY_FEATURE=loss-acceptance; target=system-data-directory-loss-test ;;
    stop) export DIRECTORY_FEATURE=stop-acceptance; target=system-data-directory-stop-test ;;
    generation) export DIRECTORY_FEATURE=generation-acceptance; target=system-data-directory-content-test ;;
    replay) export DIRECTORY_FEATURE=replay-acceptance; target=system-data-directory-content-test ;;
    authority) export DIRECTORY_FEATURE=authority-acceptance; target=system-data-directory-content-test ;;
    content) export DIRECTORY_FEATURE=content-acceptance; target=system-data-directory-content-test ;;
    extent) export DIRECTORY_FEATURE=extent-acceptance; target=system-data-directory-extent-test ;;
    *) exit 2 ;;
esac
base="$root/out/build/os/image"
grep -qx DEVELOPMENT_SYSTEM_SIGNATURES=y .config
test -s "$base/initfs.img"
test -r /dev/kvm && test -w /dev/kvm || exit 1

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
unset MOCHIOS_TEST_PRIOR_FILE_GENERATION
if [[ $DIRECTORY_FEATURE == replay-acceptance ]]; then
    # 同じファイル番号を使う独立した試験媒体で、参照の世代だけを前の起動から引き継ぐ。
    evidence_root=${EA_EVIDENCE_DIR:-$work}
    mkdir -p -- "$evidence_root"
    EA_EVIDENCE_DIR=$(mktemp -d "$evidence_root/file-replay.XXXXXXXX")
    export EA_EVIDENCE_DIR
    bash scripts/tests/protected-directory.sh extent
    first=("$EA_EVIDENCE_DIR"/system-data-directory-extent.boot-1.*)
    [[ ${#first[@]} == 1 && $(<"${first[0]}/result") == PASS ]]
    prior=$(awk '/^\[mBoot\] Data directory generation / { sub(/\r$/, ""); print $NF }' "${first[0]}/serial.log")
    [[ $prior =~ ^[1-9][0-9]*$ ]]
    export MOCHIOS_TEST_PRIOR_FILE_GENERATION="$prior"
fi

export MDP_CONTEXT="$root" MDP_VARIABLES="$work/vars.json" MMAKE_JOBS=${JOBS:-3}
python3 tools/devkit/build-support/context.py

# 通常のサービスと同じ SDK と依存先を使い、試験対象だけを別の出力先でビルドする。
PYTHONPATH=tools/mdp/src python3 -B - <<'PY'
import json
import os
from pathlib import Path
import subprocess

from mdp.pipeline import expand

variables = Path(os.environ["MDP_VARIABLES"])
bindings = json.loads(variables.read_text())
bindings.update(json.loads(Path("out/cache/mdp/native-bindings.json").read_text()))
bindings.update(PROJECT=str(Path("services").resolve()),
                RUST_TARGET_DIR=str(variables.parent / "target"),
                SERVICE_FEATURES="--features filesystem-service/" + os.environ["DIRECTORY_FEATURE"])
step, = json.loads(Path("services/mdp.recipe.json").read_text())["steps"]
command = step.removesuffix("--workspace $(SERVICE_FEATURES)")
if command == step:
    raise ValueError("unexpected services build recipe")
command += "-p filesystem-service --locked $(SERVICE_FEATURES)"
subprocess.run(["bash", "-euo", "pipefail", "-c", expand(command, bindings)],
               cwd="services", check=True)
PY

image="$work/image"
rootfs="$image/rootfs"
msign="$root/out/build/os/host-tools/release/msign"
mkdir "$image"
cp -a "$base/rootfs" "$rootfs"
cp --sparse=always "$base"/{esp,initfs}.img "$image/"
export MBOOT_SERVICE_DIR="$rootfs/system/services"
install -m755 "$work/target/x86_64-unknown-mochios/release/filesystem-service" "$MBOOT_SERVICE_DIR/filesystem.service"

pkg="$rootfs/system/packages/filesystem"
"$msign" package bind-built-in services/filesystem/manifest.toml --rootfs "$rootfs" --output "$pkg/manifest.toml"
"$msign" package built-in-record "$pkg/manifest.toml" --output "$pkg/verification.bin"
# 保護規則の Data は 128 MiB 固定。通常の Data はコピーせず、同じ System と ESP の寸法で組み直す。
layout="$work/image.config"
esp=$(stat -c %s "$image/esp.img")
system=$(stat -c %s "$base/rootfs.img")
mib=$((1024 * 1024))
(( esp > 0 && system > 0 && esp % mib == 0 && system % mib == 0 ))
{
    printf 'IMAGE_ESP_SIZE_MB=%d\n' "$((esp / mib))"
    printf 'IMAGE_DATA_SIZE_MB=128\n'
    printf 'IMAGE_DISK_SIZE_MB=%d\n' "$(((esp + system) / mib + 128 + 2))"
} > "$layout"
scripts/mmake/make-ext2-image.sh "$rootfs" "$image/rootfs.img" rootfs "$layout"
scripts/mmake/make-data-image.sh "$root" "$work" "$layout"
scripts/mmake/make-disk-image.sh "$root" "$work" "$layout"

# GPT の System 区画に署名する。試験先の Data は mBoot の試験がコピーする。
export MBOOT_SYSTEM_DISK="$image/disk.img"
read -r MBOOT_SYSTEM_LBA MBOOT_SYSTEM_SECTORS < <(
    sfdisk -J "$MBOOT_SYSTEM_DISK" | python3 -c '
import json, sys
table = json.load(sys.stdin)["partitiontable"]
if table["sectorsize"] != 512:
    raise ValueError("expected 512-byte sectors")
system, = [row for row in table["partitions"] if row.get("name") == "mochiOS System"]
print(system["start"], system["size"])'
)
export MBOOT_SYSTEM_LBA MBOOT_SYSTEM_SECTORS
export MOCHIOS_INITFS="$image/initfs.img" MOCHIOS_SYSTEM_DIR="$root/boot"
export HV_ACCEL=kvm HV_CPUS=${HV_CPUS:-3} HV_TIMEOUT_SECONDS=${HV_TIMEOUT_SECONDS:-100}
make -C mboot "$target"
if [[ $target == system-data-directory-readback-test ]]; then
    make -C mboot system-data-directory-disclosure-test
fi
