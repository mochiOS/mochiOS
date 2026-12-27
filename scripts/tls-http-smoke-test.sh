#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
if ! grep -qx 'DEVELOPMENT_TEST_WEB_PKI=y' "$ROOT_DIR/.config"; then
    echo "Enable DEVELOPMENT_TEST_WEB_PKI in mmake menuconfig for the test image." >&2
    exit 1
fi

echo "[step] build test-only bad CertificateVerify server"
CARGO_TARGET_DIR="${ROOT_DIR}/out/tls-http-smoke-host-target" \
    cargo build --release \
    --manifest-path "${SCRIPT_DIR}/tools/tls-bad-cv-server/Cargo.toml"

echo "[step] run deterministic TLS and HTTP client smoke test"
TLS_HTTP_CLIENT_SMOKE=1 \
QEMU_TIMEOUT_SECONDS="${QEMU_TIMEOUT_SECONDS:-240}" \
    "${SCRIPT_DIR}/smoke-test.sh"
