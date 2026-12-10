#!/usr/bin/env bash
# Prime the Cargo cache before producers that build offline.
workspace_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$workspace_root"
set -euo pipefail
toolchain=$(sed -n 's/^KERNEL_RUST_TOOLCHAIN=//p' build/defaults.config | tr -d '"' | tail -n1)
test -n "$toolchain"
export RUSTUP_TOOLCHAIN="$toolchain"

cargo_patches=(
  --config "patch.crates-io.libc.path='${workspace_root}/libraries/libc'"
  --config "patch.\"https://github.com/mochiOS/libc\".libc.path='${workspace_root}/libraries/libc'"
  --config "patch.\"https://github.com/mochiOS/mnu\".mnu-abi.path='${workspace_root}/core/crates/abi'"
  --config "patch.\"https://github.com/mochiOS/mBoot\".mboot-protocol.path='${workspace_root}/services/mboot-protocol'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochi-user-platform.path='${workspace_root}/user/crates/platform'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochi-user-syscall.path='${workspace_root}/user/crates/syscall'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-capability-protocol.path='${workspace_root}/user/crates/capability-protocol'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-user-database.path='${workspace_root}/user/crates/user-database'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-user-protocol.path='${workspace_root}/user/crates/user-protocol'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-viewkit-gpu-protocol.path='${workspace_root}/user/crates/viewkit-gpu-protocol'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-virtio-gpu-protocol.path='${workspace_root}/user/crates/virtio-gpu-protocol'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-linux-gui-protocol.path='${workspace_root}/user/crates/linux-gui-protocol'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-linux-portal-protocol.path='${workspace_root}/user/crates/linux-portal-protocol'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-signature-protocol.path='${workspace_root}/user/crates/signature-protocol'"
  --config "patch.\"https://github.com/mochiOS/syscalls\".mochios-tls-client.path='${workspace_root}/user/crates/tls-client'"
  --config "patch.crates-io.mochios-mdriver-protocol.path='${workspace_root}/boot/crates/mdriver-protocol'"
  --config "patch.crates-io.viewkit.path='${workspace_root}/libraries/viewkit'"
  --config "patch.\"https://github.com/mochiOS/viewkit\".viewkit.path='${workspace_root}/libraries/viewkit'"
)

sysroot_manifest="$(rustc --print sysroot)/lib/rustlib/src/rust/library/sysroot/Cargo.toml"
echo "[fetch] ${sysroot_manifest}"
# Cargo discovers config from cwd, even with an external manifest.
# Keep workspace patches out of the toolchain's locked dependencies.
(
  cd "$(dirname "${sysroot_manifest}")"
  cargo fetch --locked --manifest-path "${sysroot_manifest}"
)

fetch_project() (
  local manifest="$1" resolution
  resolution=$(mktemp -d)
  trap 'rm -rf -- "$resolution"' EXIT
  if [[ -f "$(dirname "$manifest")/Cargo.lock" ]]; then
    cp "$(dirname "$manifest")/Cargo.lock" "$resolution/Cargo.lock"
  fi
  # Fetch with the workspace patches while keeping each producer's own lock intact.
  CARGO_RESOLVER_LOCKFILE_PATH="$resolution/Cargo.lock" cargo fetch "${cargo_patches[@]}" --manifest-path "$manifest"
)

for manifest in \
  libraries/viewkit/Cargo.toml \
  applications/file/Cargo.toml
do
  echo "[fetch] ${manifest}"
  fetch_project "${manifest}"
done

while IFS= read -r directory; do
  ancestor="$(dirname "${directory}")"
  while [ "${ancestor}" != "." ] && [ "${ancestor}" != "/" ]; do
    if [ -f "${ancestor}/Cargo.lock" ]; then
      echo "[skip] ${directory}: covered by ${ancestor}/Cargo.lock"
      continue 2
    fi
    ancestor="$(dirname "${ancestor}")"
  done

  manifest="${directory}/Cargo.toml"
  if [ -f "${manifest}" ]; then
    echo "[fetch] ${manifest}"
    fetch_project "${manifest}"
  fi
done < <(
  find . \
    -name Cargo.lock \
    -type f \
    -not -path './.repo/*' \
    -not -path './libraries/rust/*' \
    -not -path './libraries/ports/*' \
    -not -path './.mdp/*' \
    -not -path '*/.git/*' \
    -not -path '*/out/*' \
    -not -path '*/target/*' \
    -printf '%h\n' | sort -u
)
