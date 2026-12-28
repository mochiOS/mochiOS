#!/usr/bin/env bash
# Boot fresh copies. The guest writes persistent logs into Data.
set -euo pipefail
root=$(cd "$(dirname "$0")/../../.." && pwd)
images=$(realpath "${1:?directory with ab-layout.img and ab-slot-b.img}")
out=${2:?new output directory}
mkdir "$out"
checks=(--desktop)
if [[ ${CEXT_SDK_TEST:-0} == 1 ]]; then checks+=(--sdk); fi
boot_slot() {
    local slot=$1 image
    image=ab-layout.img
    if [[ $slot == B ]]; then image=ab-slot-b.img; fi
    cp --sparse=always "$images/$image" "$out/$slot.img"
    cp /usr/share/OVMF/OVMF_VARS_4M.snakeoil.fd "$out/vars.fd"
    timeout "${BOOT_TIMEOUT:-65}" qemu-system-x86_64 \
        -machine q35,accel=kvm,smm=on -global driver=cfi.pflash01,property=secure,value=on \
        -cpu host -smp "${SMP:-2}" -m 4096 -display none -monitor none -no-reboot \
        -device virtio-net-pci,netdev=n1,disable-legacy=on -netdev user,id=n1,restrict=on \
        -serial file:"$out/$slot.serial" \
        -drive if=pflash,unit=0,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.secboot.fd \
        -drive if=pflash,unit=1,format=raw,file="$out/vars.fd" \
        -drive if=none,id=osdisk,format=raw,file="$out/$slot.img" \
        -device virtio-blk-pci,disable-modern=on,drive=osdisk,bootindex=1 || test $? = 124
    grep -F "System $slot boot chain signature verified" "$out/$slot.serial"
    grep -F "init registered" "$out/$slot.serial"
    if [[ ${CEXT_SDK_TEST:-0} == 1 ]]; then
        grep -Fx "CEXT block + echo PASS" "$out/$slot.serial"
    fi
    python3 "$root/scripts/tests/cext/check-boot.py" "$out/$slot.img" --slot "$slot" "${checks[@]}"
}

# A failure in one slot must not hide the result for the other.
failed=0
for slot in A B; do
    set +e
    (set -e; boot_slot "$slot")
    status=$?
    set -e
    if ((status != 0)); then
        echo "FAIL System $slot (see $out/$slot.serial)" >&2
        failed=1
    fi
done
exit "$failed"
