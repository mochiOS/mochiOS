#!/usr/bin/env bash
# Host integration, not an isolation test.
set -euo pipefail
cd "$(dirname "$0")/../../.."
out=$(realpath -m "${1:?output directory}")
mkdir -p "$out"
cargo run -q --manifest-path cexts/Cargo.toml -p protected-deck -- "$out/private.policy"
cargo rustc -q --manifest-path cexts/Cargo.toml --release -p protected-deck \
    --bin protected-deck --target x86_64-unknown-none -- -C relocation-model=static \
    -C link-arg=-no-pie -C link-arg="-T$PWD/cexts/examples/deck/domain.ld"
elf="$PWD/cexts/target/x86_64-unknown-none/release/protected-deck"
cmake -S ipm -B "$out/ipm" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DIPM_PRIVATE_IMAGE="$elf" -DIPM_PRIVATE_POLICY="$out/private.policy" \
    -DIPM_MNU_QUERIES='::ipm::Queries::count'
cmake --build "$out/ipm" --target ipm_domain
cc -std=c99 -Wall -Werror -Iipm/include -I"$out/ipm" -c scripts/tests/cext/private.c -o "$out/bridge.o"
cc -std=c99 -Wall -Werror -Iipm/include -c ipm/src/protected.c -o "$out/policy.o"
cc -std=c99 -Wall -Werror -Iipm/include -c ipm/src/endian.c -o "$out/endian.o"

cargo build -q --manifest-path mboot/Cargo.toml --lib
cargo build -q --manifest-path cexts/Cargo.toml -p cext --features host-test -p protected -p protected-deck --lib
rustc -C panic=abort --cfg test --edition 2024 scripts/tests/cext/private.rs \
    -L dependency=cexts/target/debug/deps -L dependency=mboot/target/debug/deps \
    --extern mboot=mboot/target/debug/libmboot.rlib \
    --extern cext=cexts/target/debug/libcext.rlib \
    --extern protected_deck=cexts/target/debug/libprotected_deck.rlib \
    --extern protected=cexts/target/debug/libprotected.rlib \
    -C link-arg="$out/bridge.o" -C link-arg="$out/policy.o" -C link-arg="$out/endian.o" \
    -o "$out/test"
"$out/test" "$elf"
