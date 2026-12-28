#!/usr/bin/env bash
# mBoot pins a GPT extent in the signed policy. It does not consume an EFI trial.
set -euo pipefail
images=$(realpath "${1:?image directory}")
only=$(realpath "${2:?system-only initfs}")
full=$(realpath "${3:?normal protected initfs}")
mkdir "${4:?new output directory}"
out=$(realpath "$4")
cd "$(dirname "$0")/../../../mboot"
export MNU_DIR="$PWD/../core" MOCHIOS_SYSTEM_DIR="$PWD/../boot"
export MBOOT_HOST_CARGO="$(command -v cargo)" MBOOT_HOST_RUSTC="$(command -v rustc)"
export MOCHIOS_SYSTEM_ELF="$MOCHIOS_SYSTEM_DIR/target/x86_64-unknown-none/release/mochios-system"
export MDRIVER_KERNEL="$PWD/mdriver/output/artifacts/vmlinux"
export MDRIVER_INITRAMFS="$PWD/mdriver/output/artifacts/initramfs.cpio"
export HV_TIMEOUT_SECONDS=100 HV_MEMORY_MIB=3072

extent() {
    sfdisk -J "$MBOOT_SYSTEM_DISK" | python3 -c '
import json, sys
table = json.load(sys.stdin)["partitiontable"]
if table["sectorsize"] != 512:
    raise ValueError("expected 512-byte sectors")
p, = [p for p in table["partitions"] if p.get("name") == "mochiOS " + sys.argv[1]]
print(p["start"], p["size"])' "$1"
}

run_driver() {
    cp firmware/OVMF_VARS_4M.fd "$dir/vars.fd"
    truncate -s 32M "$dir/$slot-test.img"
    printf 'mochiOS virtio-blk DMA test\n' | dd of="$dir/$slot-test.img" conv=notrunc status=none
    timeout 40 qemu-system-x86_64 -accel kvm -cpu host -machine q35,kernel-irqchip=split \
        -boot menu=off,strict=on -smp 1 -m 4096 \
        -drive if=pflash,format=raw,readonly=on,file=firmware/OVMF_CODE_4M.fd \
        -drive if=pflash,format=raw,file="$dir/vars.fd" \
        -drive if=none,id=boot,format=raw,file="$HV_DISK_IMAGE" \
        -device virtio-blk-pci,drive=boot,addr=0x2,bootindex=1 \
        -drive if=none,id=test,format=raw,file="$dir/$slot-test.img" \
        -device virtio-blk-pci,drive=test,addr=0x3,disable-legacy=on,iommu_platform=on \
        -drive if=none,id=system,format=raw,readonly=on,file="$MBOOT_SYSTEM_DISK" \
        -device virtio-blk-pci,drive=system,addr=0x4 -device amd-iommu,intremap=on \
        -display none -monitor none -serial file:"$HV_SERIAL_LOG" -net none -no-reboot -no-shutdown || test $? = 124
    if [[ $mode == deny ]]; then
        grep -Fq "IPM denied initial executable pages; all frozen" "$HV_SERIAL_LOG"
        if grep -Eq 'starting mDriver Linux|System snapshot payload read|mDriver protected block device ready' "$HV_SERIAL_LOG"; then
            exit 1
        fi
        return
    fi
    grep -Fq "mDriver protected block device ready" "$HV_SERIAL_LOG"
    awk '/IPM approved initial executable pages/ { approved++ }
         /starting mDriver Linux/ { if (approved != 1) exit 1; started++ }
         END { if (started != 1) exit 1 }' "$HV_SERIAL_LOG"
}

run_slot() (
    mode=$1 slot=$2 dir="$out/$1"
    mkdir -p "$dir"
    export MBOOT_SYSTEM_DISK="$images/ab-layout.img"
    if [[ $slot == B ]]; then export MBOOT_SYSTEM_DISK="$images/ab-slot-b.img"; fi
    read -r MBOOT_SYSTEM_LBA MBOOT_SYSTEM_SECTORS < <(extent "System $slot")
    export MBOOT_SYSTEM_LBA MBOOT_SYSTEM_SECTORS
    export HV_DISK_IMAGE="$dir/boot.img" HV_SERIAL_LOG="$dir/$slot.serial"
    export MOCHIOS_INITFS="$only" HV_CONFIG=config/qemu-system.toml
    export HV_DESKTOP_MARKER='[mBoot] System snapshot payload read'
    unset MBOOT_EXEC_IMAGES MBOOT_DATA_ADAPTER HV_DATA_VOLUME
    action=system-disk
    case $mode in
        data)
            action=system-disk-data
            export MOCHIOS_INITFS="$full" HV_CONFIG=config/qemu-system-data.toml
            export MBOOT_DATA_ADAPTER="$MOCHIOS_SYSTEM_DIR/target/x86_64-unknown-none/release/block-adapter"
            export HV_DATA_VOLUME="$dir/$slot.img"
            read -r first count < <(extent Data)
            dd if="$MBOOT_SYSTEM_DISK" of="$HV_DATA_VOLUME" bs=1M iflag=skip_bytes,count_bytes \
                skip=$((first * 512)) count=$((count * 512)) status=none
            services="$images/rootfs/system/services"
            for name in logger capability signature package service-manager filesystem posix drivers mboot-agent input; do
                MBOOT_EXEC_IMAGES="${MBOOT_EXEC_IMAGES:-}${MBOOT_EXEC_IMAGES:+:}$services/$name.service"
            done
            export MBOOT_EXEC_IMAGES="$MBOOT_EXEC_IMAGES:$services/display.driver"
            export HV_DESKTOP_MARKER='IPM approved executable slot 9 count='
            ;;
        mdriver|deny)
            export HV_CONFIG=config/qemu-system-storage.toml
            if [[ $mode == deny ]]; then action=system-disk-pages-reject; fi
            ;;
        only) ;;
        *) exit 2 ;;
    esac
    bash scripts/development-image.sh "$action" make image CONFIG="$HV_CONFIG" OUTPUT_DIR="$dir" \
        IMAGE="$HV_DISK_IMAGE" MOCHIOS_SYSTEM_ELF="$MOCHIOS_SYSTEM_ELF" MOCHIOS_INITFS="$MOCHIOS_INITFS" \
        MDRIVER_KERNEL="$MDRIVER_KERNEL" MDRIVER_INITRAMFS="$MDRIVER_INITRAMFS" >"$dir/$slot.build" 2>&1
    if [[ $mode == mdriver || $mode == deny ]]; then
        run_driver
    else
        bash scripts/test-image.sh >"$dir/$slot.log" 2>&1
        grep -Fq 'test-disk-image: PASS' "$dir/$slot.log"
    fi
    grep -Fq "System snapshot verified at LBA $MBOOT_SYSTEM_LBA sectors $MBOOT_SYSTEM_SECTORS" "$HV_SERIAL_LOG"
    if [[ $mode == deny ]]; then
        echo "PASS rejected initial pages before mDriver launch ($slot)"
        return
    fi
    grep -Fq 'System snapshot payload read' "$HV_SERIAL_LOG"
    if [[ $mode == data ]]; then
        for op in 1 4 2; do grep -Fq "IPM confirmed Data operation $op" "$HV_SERIAL_LOG"; done
        for i in {1..9}; do grep -Fq "IPM approved executable slot $i count=" "$HV_SERIAL_LOG"; done
    fi
    echo "PASS $mode System $slot at LBA $MBOOT_SYSTEM_LBA"
)

for mode in ${MODES:-data mdriver only deny}; do
    for slot in A B; do run_slot "$mode" "$slot"; done
done
