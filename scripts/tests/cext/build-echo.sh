#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
export RUSTFLAGS="-C relocation-model=pic -C link-arg=-pie -C link-arg=--no-dynamic-linker -C link-arg=--export-dynamic-symbol=mcx_entry_v1 -C link-arg=--entry=mcx_entry_v1 -C link-arg=-z -C link-arg=separate-code"
elf=$(mktemp)
trap 'rm -f -- "$elf"' EXIT
bundle=$1/echo.cext
mkdir -p "$bundle"
rustc +nightly-2026-05-14 --edition 2024 --target x86_64-unknown-none -C panic=abort -C opt-level=s $RUSTFLAGS scripts/tests/cext/echo.rs -o "$elf"
cp scripts/tests/cext/echo.toml "$bundle/manifest.toml"
python3 scripts/mmake/pack-cext-v1.py package "$bundle/manifest.toml" "$elf" "$bundle/entry.mcx"
