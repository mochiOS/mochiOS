#!/usr/bin/env bash
# Build a developer-preview image from the project revisions recorded by Git.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
cd "$root"
install_tools=false
test_account=false
for option in "$@"; do
    case "$option" in
        --install-host-tools) install_tools=true ;;
        --test-account) test_account=true ;;
        *) echo "Usage: $0 [--install-host-tools] [--test-account]" >&2; exit 2 ;;
    esac
done
export RUSTUP_TOOLCHAIN=nightly-2026-05-14
export PATH="$HOME/.cargo/bin:/home/linuxbrew/.linuxbrew/bin:$PATH"
if "$install_tools"; then
    . /etc/os-release
    if [[ "$ID" != ubuntu || "$VERSION_ID" != 24.04 || $(uname -m) != x86_64 || $EUID == 0 ]]; then
        echo 'Automatic host setup requires an unprivileged user on x86-64 Ubuntu 24.04 with sudo.' >&2
        exit 1
    fi
    packages=(autoconf automake binutils bison build-essential ca-certificates cmake curl dosfstools
        e2fsprogs fakeroot file flex gawk git libgmp-dev libmpc-dev libmpfr-dev libtool
        mtools openssl ovmf patch perl pkg-config python3 python3-virt-firmware qemu-system-x86 repo sbsigntool strace
        texinfo unzip xz-utils zstd)
    if ! command -v rustup >/dev/null; then packages+=(rustup); fi
    missing=()
    for pkg in "${packages[@]}"; do
        if [[ $(dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null || true) != 'install ok installed' ]]; then
            missing+=("$pkg")
        fi
    done
    if (( ${#missing[@]} )); then
        sudo apt-get update
        sudo apt-get install --yes "${missing[@]}"
    fi
    rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal --component rust-src --no-self-update
    if ! command -v x86_64-elf-gcc >/dev/null; then
        if ! command -v brew >/dev/null; then
            installer=$(mktemp)
            trap 'rm -f -- "$installer"' EXIT
            curl -fsSL https://raw.githubusercontent.com/Homebrew/install/1ab2a262b99a9ad41ad610719358647902ede66a/install.sh -o "$installer"
            echo "1a3e980f037257256f665a6dd3a67091d6f760e62459ea73c1bbd2e454c6530b  $installer" | sha256sum -c -
            NONINTERACTIVE=1 bash "$installer"
        fi
        brew install x86_64-elf-gcc
    fi
fi
python3 scripts/dev/sync-image-sources.py
bash scripts/dev/fetch-cargo-dependencies.sh
if [[ ! -e .config ]]; then
    if ! grep -Eq '^channel[[:space:]]*=[[:space:]]*"developer-preview"' version.toml; then
        echo 'Configure signing for this release channel before building.' >&2
        exit 1
    fi
    printf '%s\n' DEVELOPMENT_SYSTEM_SIGNATURES=y REQUIRE_UEFI_SECURE_BOOT=y \
        DEVELOPMENT_UEFI_SIGNING=y APPLICATION_TERRA_BUILTIN=y > .config
    if "$test_account"; then echo DEVELOPMENT_DEFAULT_ACCOUNT=y >> .config; fi
elif "$test_account" && ! grep -qx DEVELOPMENT_DEFAULT_ACCOUNT=y .config; then
    echo 'The existing .config has no development test account; use a fresh checkout for this option.' >&2
    exit 1
fi
cargo install --locked --path tools/mmake --root "$root/out/host/mmake" --target-dir "$root/out/host/mmake/target"
export PATH="$root/tools/mdp:$root/tools/mdev:$root/out/host/mmake/bin:$PATH"
exec mmake -j "${MMAKE_JOBS:-4}" image
