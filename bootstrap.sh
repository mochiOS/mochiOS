#!/usr/bin/env bash

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${PREFIX:-$HOME/.local}"
BIN_DIR="$PREFIX/bin"
BUILD_DIR="$ROOT/out/build/host-tools"
JOBS="${JOBS:-$(nproc)}"

export PATH="$BIN_DIR:$HOME/.cargo/bin:$PATH"

cd "$ROOT"

mkdir -p "$BIN_DIR" "$BUILD_DIR"

for command in cargo rustc python3; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "[error] Missing dependency: $command" >&2
        exit 1
    fi
done

install_rust_tool() {
    local name="$1"
    local source="$2"

    local options=()

    if [[ -f "$source/Cargo.lock" ]]; then
        options+=(--locked)
    fi

    echo "[build] $name"

    cargo install \
        --path "$source" \
        --root "$PREFIX" \
        --target-dir "$BUILD_DIR/$name" \
        --jobs "$JOBS" \
        "${options[@]}"

    echo "[installed] $name"
}

# Workspace tools
install_rust_tool mmake "$ROOT/tools/mmake"
install_rust_tool mws "$ROOT/tools/mws"

# Python-based development tools
python3 "$ROOT/scripts/dev/bootstrap.py" \
    --bin-dir "$BIN_DIR"

# Developer Kit
echo "[build] Developer Kit"

cargo build \
    --manifest-path "$ROOT/tools/devkit/Cargo.toml" \
    --release \
    --target-dir "$BUILD_DIR/devkit" \
    --jobs "$JOBS" \
    --package msign \
    --package mpack \
    --package eac \
    --package development-pki \
    --package kome \
    --package komeup

for tool in \
    msign \
    mpack \
    eac \
    development-pki \
    kome \
    komeup
do
    install -m 755 \
        "$BUILD_DIR/devkit/release/$tool" \
        "$BIN_DIR/$tool"

    echo "[installed] $tool"
done

echo
echo "[done] Development tools installed."
echo "[path] $BIN_DIR"