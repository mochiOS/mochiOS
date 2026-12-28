#!/usr/bin/env bash
# Boot fresh copies. The guest writes persistent logs into Data.
set -euo pipefail
root=$(cd "$(dirname "$0")/../../.." && pwd)
images=$(realpath "${1:?directory with ab-layout.img and ab-slot-b.img}")
out=${2:?new output directory}
mkdir "$out"
for slot in A B; do
    image=ab-layout.img
    if [[ $slot == B ]]; then image=ab-slot-b.img; fi
    cp --sparse=always "$images/$image" "$out/$slot.img"
    cp /usr/share/OVMF/OVMF_VARS_4M.snakeoil.fd "$out/vars.fd"
    timeout "${BOOT_TIMEOUT:-65}" qemu-system-x86_64 \
        -machine q35,accel=kvm,smm=on -global driver=cfi.pflash01,property=secure,value=on \
        -cpu host -smp 2 -m 4096 -display none -monitor none -no-reboot \
        -device virtio-net-pci,netdev=n1,disable-legacy=on -netdev user,id=n1,restrict=on \
        -serial file:"$out/$slot.serial" \
        -drive if=pflash,unit=0,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.secboot.fd \
        -drive if=pflash,unit=1,format=raw,file="$out/vars.fd" \
        -drive if=none,id=osdisk,format=raw,file="$out/$slot.img" \
        -device virtio-blk-pci,disable-modern=on,drive=osdisk,bootindex=1 || test $? = 124
    grep -F "System $slot boot chain signature verified" "$out/$slot.serial"
    grep -F "init registered" "$out/$slot.serial"
    python3 "$root/scripts/tests/cext/check-boot.py" "$out/$slot.img" --slot "$slot" --desktop
done
