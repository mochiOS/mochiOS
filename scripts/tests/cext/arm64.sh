#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export MBOOT_UI_LOGO="$PWD/resources/system/icons/mochimochi-kun.png"
cargo build --offline --manifest-path boot/crates/boot-selection/Cargo.toml --bin boot-selection-seed --target-dir "$work/host"
seed=$work/host/debug/boot-selection-seed
for mode in legacy A B; do
    dir=$work/$mode
    mkdir -p "$dir"
    MCX_SLOT="$mode" rustc +nightly-2026-05-14 --edition 2024 -C panic=abort -C opt-level=2 -C link-arg=--image-base=0x400000 --target aarch64-unknown-none scripts/tests/cext/arm64-probe.rs -o "$dir/probe"
    if [[ $mode == legacy ]]; then
        truncate -s 16M "$dir/disk"
        printf 'label: gpt\nstart=2048,size=8192,type=6d6f6368-694f-5300-8000-6d5061727401,name="mochiOS System"\nstart=10240,size=8192,type=6d6f6368-694f-5300-8000-6d5061727402,name="mochiOS Data"\n'| sfdisk "$dir/disk" >/dev/null
        printf 'MCX-TEST' | dd of="$dir/disk" bs=512 seek=2048 status=none conv=notrunc
    else
        truncate -s 32M "$dir/disk"
        sfdisk "$dir/disk" >/dev/null <<'GPT'
label: gpt
start=2048,size=2048,type=U,name="mochiOS ESP"
start=4096,size=2048,type=6d6f6368-694f-5300-8000-6d5061727404,name="mochiOS Boot A"
start=6144,size=8192,type=6d6f6368-694f-5300-8000-6d5061727401,name="mochiOS System A"
start=14336,size=2048,type=6d6f6368-694f-5300-8000-6d5061727404,name="mochiOS Boot B"
start=16384,size=8192,type=6d6f6368-694f-5300-8000-6d5061727401,name="mochiOS System B"
start=24576,size=8192,type=6d6f6368-694f-5300-8000-6d5061727402,name="mochiOS Data"
start=32768,size=2048,type=6d6f6368-694f-5300-8000-6d5061727403,name="mochiOS Boot State"
GPT
        if [[ $mode == A ]]; then "$seed" "$dir/state"; else "$seed" "$dir/state" B; fi
        dd if="$dir/state" of="$dir/disk" bs=512 seek=32768 status=none conv=notrunc
        printf 'SYSTEM-A' | dd of="$dir/disk" bs=512 seek=6144 status=none conv=notrunc
        printf 'SYSTEM-B' | dd of="$dir/disk" bs=512 seek=16384 status=none conv=notrunc
    fi
    truncate -s 1M "$dir/initfs"
    mke2fs -q -t ext2 -b 1024 -F "$dir/initfs"
    perl scripts/mmake/pack-boot-module.pl pack "$dir/initfs" 1048576 "$dir/probe" boot/config/kernel.conf
    export MOCHIOS_ARM64_BOOT_MODULE="$dir/initfs" MOCHIOS_ARM64_BOOT_DISK="$dir/disk"
    RUSTFLAGS='--cfg curve25519_dalek_backend="serial"' cargo +nightly-2026-05-14 build --offline -Z build-std=core,alloc --release --target aarch64-unknown-none --manifest-path boot/Cargo.toml --no-default-features --features arm64-native --bin mochios-native > "$dir/build.log" 2>&1 || { tail -16 "$dir/build.log"; exit 1; }
    llvm-objcopy-18 -O binary boot/target/aarch64-unknown-none/release/mochios-native "$dir/Image"
    timeout 12 qemu-system-aarch64 -M virt,gic-version=2 -cpu cortex-a53 -m 1024 -smp 1 -display none -monitor none -serial null -nic none -kernel "$dir/Image" -d in_asm -D "$dir/trace" || test $? = 124
    for result in pass fail; do
        pc=$(nm "$dir/probe" | awk -v sym="probe_$result" '$3 == sym {print $1}')
        [[ -n $pc ]]
        address=$(printf '0x%08x:' "0x$pc")
        if grep -Fq "$address" "$dir/trace"; then
            [[ $result == pass ]] || exit 1
        else
            [[ $result == fail ]] || exit 1
        fi
    done
    echo "PASS arm64 RAM boot transport $mode"
done
