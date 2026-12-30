#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
CONFIG_FILE="${ROOT_DIR}/.config"
ENV_DEBUG_QEMU_KVM_SET=0
ENV_DEBUG_QEMU_CPU_SET=0
ENV_DEBUG_QEMU_AMD_IOMMU_OVERRIDE="${DEBUG_QEMU_AMD_IOMMU-}"
ENV_DEBUG_QEMU_SMP_SET=0
ENV_DEBUG_QEMU_GUI_SET=0
ENV_DEBUG_QEMU_DEBUG_SET=0
ENV_DEBUG_QEMU_REQUIRE_USB_SET=0
ENV_DEBUG_QEMU_VIRTIO_GPU_SET=0
ENV_DEBUG_QEMU_GPU_BACKEND_SET=0
ENV_DRIVER_XHCI_SET=0
ENV_QEMU_NETWORK_SET=0
ENV_QEMU_NETWORK_MAC_SET=0
if [[ -v DEBUG_QEMU_KVM ]]; then ENV_DEBUG_QEMU_KVM_SET=1; ENV_DEBUG_QEMU_KVM="${DEBUG_QEMU_KVM}"; fi
if [[ -v DEBUG_QEMU_CPU ]]; then ENV_DEBUG_QEMU_CPU_SET=1; ENV_DEBUG_QEMU_CPU="${DEBUG_QEMU_CPU}"; fi
if [[ -v DEBUG_QEMU_SMP ]]; then ENV_DEBUG_QEMU_SMP_SET=1; ENV_DEBUG_QEMU_SMP="${DEBUG_QEMU_SMP}"; fi
if [[ -v DEBUG_QEMU_GUI ]]; then ENV_DEBUG_QEMU_GUI_SET=1; ENV_DEBUG_QEMU_GUI="${DEBUG_QEMU_GUI}"; fi
if [[ -v DEBUG_QEMU_DEBUG ]]; then ENV_DEBUG_QEMU_DEBUG_SET=1; ENV_DEBUG_QEMU_DEBUG="${DEBUG_QEMU_DEBUG}"; fi
if [[ -v DEBUG_QEMU_REQUIRE_USB ]]; then ENV_DEBUG_QEMU_REQUIRE_USB_SET=1; ENV_DEBUG_QEMU_REQUIRE_USB="${DEBUG_QEMU_REQUIRE_USB}"; fi
if [[ -v DEBUG_QEMU_VIRTIO_GPU ]]; then ENV_DEBUG_QEMU_VIRTIO_GPU_SET=1; ENV_DEBUG_QEMU_VIRTIO_GPU="${DEBUG_QEMU_VIRTIO_GPU}"; fi
if [[ -v DEBUG_QEMU_GPU_BACKEND ]]; then ENV_DEBUG_QEMU_GPU_BACKEND_SET=1; ENV_DEBUG_QEMU_GPU_BACKEND="${DEBUG_QEMU_GPU_BACKEND}"; fi
if [[ -v DRIVER_XHCI ]]; then ENV_DRIVER_XHCI_SET=1; ENV_DRIVER_XHCI="${DRIVER_XHCI}"; fi
if [[ -v QEMU_NETWORK ]]; then ENV_QEMU_NETWORK_SET=1; ENV_QEMU_NETWORK="${QEMU_NETWORK}"; fi
if [[ -v QEMU_NETWORK_MAC ]]; then ENV_QEMU_NETWORK_MAC_SET=1; ENV_QEMU_NETWORK_MAC="${QEMU_NETWORK_MAC}"; fi
if [[ -f "${CONFIG_FILE}" ]]; then
    # shellcheck disable=SC1090
    source "${CONFIG_FILE}"
fi
if [[ "${ENV_DEBUG_QEMU_KVM_SET}" == "1" ]]; then DEBUG_QEMU_KVM="${ENV_DEBUG_QEMU_KVM}"; fi
DEBUG_QEMU_AMD_IOMMU="${ENV_DEBUG_QEMU_AMD_IOMMU_OVERRIDE:-${DEBUG_QEMU_AMD_IOMMU:-n}}"
if [[ "${ENV_DEBUG_QEMU_CPU_SET}" == "1" ]]; then DEBUG_QEMU_CPU="${ENV_DEBUG_QEMU_CPU}"; fi
if [[ "${ENV_DEBUG_QEMU_SMP_SET}" == "1" ]]; then DEBUG_QEMU_SMP="${ENV_DEBUG_QEMU_SMP}"; fi
if [[ "${ENV_DEBUG_QEMU_GUI_SET}" == "1" ]]; then DEBUG_QEMU_GUI="${ENV_DEBUG_QEMU_GUI}"; fi
if [[ "${ENV_DEBUG_QEMU_DEBUG_SET}" == "1" ]]; then DEBUG_QEMU_DEBUG="${ENV_DEBUG_QEMU_DEBUG}"; fi
if [[ "${ENV_DEBUG_QEMU_REQUIRE_USB_SET}" == "1" ]]; then DEBUG_QEMU_REQUIRE_USB="${ENV_DEBUG_QEMU_REQUIRE_USB}"; fi
if [[ "${ENV_DEBUG_QEMU_VIRTIO_GPU_SET}" == "1" ]]; then DEBUG_QEMU_VIRTIO_GPU="${ENV_DEBUG_QEMU_VIRTIO_GPU}"; fi
if [[ "${ENV_DEBUG_QEMU_GPU_BACKEND_SET}" == "1" ]]; then DEBUG_QEMU_GPU_BACKEND="${ENV_DEBUG_QEMU_GPU_BACKEND}"; fi
if [[ "${ENV_DRIVER_XHCI_SET}" == "1" ]]; then DRIVER_XHCI="${ENV_DRIVER_XHCI}"; fi
if [[ "${ENV_QEMU_NETWORK_SET}" == "1" ]]; then QEMU_NETWORK="${ENV_QEMU_NETWORK}"; fi
if [[ "${ENV_QEMU_NETWORK_MAC_SET}" == "1" ]]; then QEMU_NETWORK_MAC="${ENV_QEMU_NETWORK_MAC}"; fi
QEMU_VIRTIO_GPU_ENABLED="${DEBUG_QEMU_VIRTIO_GPU:-${DEBUG_QEMU_GPU_BACKEND:-n}}"
ARTIFACT_DIR="${ARTIFACT_DIR:-${ROOT_DIR}/out/images/system}"
RUNNER_DIR="${MDEV_RUNTIME_DIR:-${ROOT_DIR}/out/runner}"
RUNNER_LOCK="${MDEV_RUNTIME_DIR:+${MDEV_RUNTIME_DIR}.lock}"
RUNNER_LOCK="${RUNNER_LOCK:-${ROOT_DIR}/out/runner.lock}"
RUN_DIR="${RUNNER_DIR}"
SERIAL_LOG="${RUN_DIR}/serial.log"
DRIVERS_LOG="${RUN_DIR}/drivers.log"
DISPLAY_LOG="${RUN_DIR}/display.driver.log"
SERVICE_MANAGER_LOG="${RUN_DIR}/service-manager.log"
NETWORK_LOG="${RUN_DIR}/network.log"
USER_LOG="${RUN_DIR}/user.log"
NETWORK_SERVER_LOG="${RUN_DIR}/network-smoke-server.log"
NETWORK_SERVER_READY="${RUN_DIR}/network-smoke-server.ready"
TLS_HTTP_SERVER_LOG="${RUN_DIR}/tls-http-smoke-server.log"
TLS_HTTP_SERVER_READY="${RUN_DIR}/tls-http-smoke-server.ready"
TLS_BAD_CV_SERVER_LOG="${RUN_DIR}/tls-bad-cv-server.log"
TLS_BAD_CV_SERVER_READY="${RUN_DIR}/tls-bad-cv-server.ready"
TLS_BAD_CV_SERVER="${ROOT_DIR}/out/tls-http-smoke-host-target/release/mochios-tls-bad-cv-server"
MONITOR_SOCKET="${RUN_DIR}/monitor.sock"
GPU_SCREENSHOT="${RUN_DIR}/virtio-gpu.ppm"
ROOTFS_IMAGE="${RUN_DIR}/rootfs.img"
DATA_IMAGE="${RUN_DIR}/data.img"
MBOOT_VIRTIO_TRACE="${RUN_DIR}/mboot-virtio.trace"
SMOKE_USER_DATABASE_FIXTURE="${SMOKE_USER_DATABASE_FIXTURE:-}"
SMOKE_AUTO_LOGIN="${SMOKE_AUTO_LOGIN:-0}"
SMOKE_CHECK_SERVICE_LOGS="${SMOKE_CHECK_SERVICE_LOGS:-0}"
SMOKE_EXPECT_SYSTEM_REJECTION="${SMOKE_EXPECT_SYSTEM_REJECTION:-0}"
SMOKE_EXPECT_SYSTEM_LAYOUT_PASS="${SMOKE_EXPECT_SYSTEM_LAYOUT_PASS:-0}"
SMOKE_EXPECT_UEFI_REJECTION="${SMOKE_EXPECT_UEFI_REJECTION:-0}"
SMOKE_EXPECT_ROLLBACK_REJECTION="${SMOKE_EXPECT_ROLLBACK_REJECTION:-0}"
IMAGE_DATA_SIZE_MB="${IMAGE_DATA_SIZE_MB:-128}"
default_rootfs_size_mb=$((IMAGE_DISK_SIZE_MB - IMAGE_ESP_SIZE_MB - IMAGE_DATA_SIZE_MB - 2))
SMOKE_ROOTFS_START_SECTOR="${SMOKE_ROOTFS_START_SECTOR:-$((2048 + IMAGE_ESP_SIZE_MB * 2048))}"
SMOKE_ROOTFS_SIZE_SECTORS="${SMOKE_ROOTFS_SIZE_SECTORS:-$((default_rootfs_size_mb * 2048))}"
SMOKE_DATA_START_SECTOR="${SMOKE_DATA_START_SECTOR:-$((SMOKE_ROOTFS_START_SECTOR + SMOKE_ROOTFS_SIZE_SECTORS))}"
SMOKE_DATA_SIZE_SECTORS="${SMOKE_DATA_SIZE_SECTORS:-$((IMAGE_DATA_SIZE_MB * 2048))}"
SMOKE_GUEST_COMMAND="${SMOKE_GUEST_COMMAND:-}"
SMOKE_GUEST_EXPECT="${SMOKE_GUEST_EXPECT:-}"
SMOKE_GUEST_EXPECTED_EXIT="${SMOKE_GUEST_EXPECTED_EXIT:-0}"
secure_boot_default=0
if grep -qx 'REQUIRE_UEFI_SECURE_BOOT=y' "${ROOT_DIR}/.config" 2>/dev/null; then secure_boot_default=1; fi
QEMU_SECURE_BOOT="${QEMU_SECURE_BOOT:-${secure_boot_default}}"
if [[ "${QEMU_SECURE_BOOT}" == "1" ]]; then
    OVMF_CODE="${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.secboot.fd}"
    OVMF_VARS_TEMPLATE="${OVMF_VARS_TEMPLATE:-/usr/share/OVMF/OVMF_VARS_4M.snakeoil.fd}"
else
    OVMF_CODE="${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}"
    OVMF_VARS_TEMPLATE="${OVMF_VARS_TEMPLATE:-/usr/share/OVMF/OVMF_VARS_4M.fd}"
fi
OVMF_VARS_EXTERNAL="${OVMF_VARS_FILE:-}"
OVMF_VARS="${OVMF_VARS_EXTERNAL:-${RUN_DIR}/OVMF_VARS_4M.fd}"
GUI_MODE=1
if [[ "${DRIVER_XHCI:-n}" == "y" ]]; then
    ENABLE_XHCI="1"
else
    ENABLE_XHCI="0"
fi
QEMU_NETWORK="${QEMU_NETWORK:-${DRIVER_VIRTIO_NET:-y}}"
QEMU_TOUCH="${QEMU_TOUCH:-n}"
QEMU_NETWORK_MAC="${QEMU_NETWORK_MAC:-52:54:00:12:34:56}"
QEMU_NETWORK_PCAP="${QEMU_NETWORK_PCAP:-}"
QEMU_TCP_ECHO_SERVER="${QEMU_TCP_ECHO_SERVER:-${QEMU_NETWORK}}"
QEMU_SMP="${DEBUG_QEMU_SMP:-1}"
QEMU_MEMORY_MIB="${QEMU_MEMORY_MIB:-2048}"
QEMU_GL_DISPLAY="${QEMU_GL_DISPLAY:-auto}"
QEMU_QMP_DIAGNOSTICS="${QEMU_QMP_DIAGNOSTICS:-n}"
QEMU_LOW_LEVEL_TRACE="${QEMU_LOW_LEVEL_TRACE:-n}"
DRM_RENDER_NODE=""
for candidate in /dev/dri/renderD*; do
    if [[ -r "${candidate}" && -w "${candidate}" ]]; then
        DRM_RENDER_NODE="${candidate}"
        break
    fi
done

die() {
    echo "fatal: $*" >&2
    exit 1
}

# Runtime-only resource selection keeps the same image across memory tests.
[[ "$QEMU_MEMORY_MIB" =~ ^[1-9][0-9]{0,6}$ ]] || die "QEMU_MEMORY_MIB must be a positive integer"

if [[ "${EUID}" -eq 0 ]]; then
    die "runner must be started as a regular user; grant /dev/kvm access through the kvm group instead of using sudo"
fi

need_cmd() {
    command -v "$1" >/dev/null 2>&1 || die "required command not found: $1"
}

need_file() {
    [[ -f "$1" ]] || die "required file not found: $1"
}

need_cmd flock

mkdir -p "$(dirname "${RUNNER_LOCK}")"
exec 9>"${RUNNER_LOCK}"
flock -n 9 || die "another mochiOS QEMU runner is already active"

if [[ -z "${MDEV_RUNTIME_DIR:-}" ]]; then
    rm -rf -- "${RUNNER_DIR}"
else
    [[ -n "${MDEV_IMAGE:-}" ]] || die "mdev must provide its private disk"
    [[ "${SMOKE_TEST:-0}" != "1" ]] || die "use the isolated smoke runner for smoke tests"
fi
mkdir -p "${RUNNER_DIR}"

case "${QEMU_NETWORK}" in y|n) ;; *) die "QEMU_NETWORK must be 'y' or 'n'" ;; esac
case "${QEMU_TCP_ECHO_SERVER}" in
    y|n) ;;
    *) die "QEMU_TCP_ECHO_SERVER must be 'y' or 'n'" ;;
esac
case "${QEMU_QMP_DIAGNOSTICS}" in
    y|n) ;;
    *) die "QEMU_QMP_DIAGNOSTICS must be 'y' or 'n'" ;;
esac
case "${QEMU_LOW_LEVEL_TRACE}" in
    y|n) ;;
    *) die "QEMU_LOW_LEVEL_TRACE must be 'y' or 'n'" ;;
esac
case "${SMOKE_AUTO_LOGIN}" in
    0|1) ;;
    *) die "SMOKE_AUTO_LOGIN must be 0 or 1" ;;
esac
case "${SMOKE_CHECK_SERVICE_LOGS}" in
    0|1) ;;
    *) die "SMOKE_CHECK_SERVICE_LOGS must be 0 or 1" ;;
esac
case "${SMOKE_EXPECT_SYSTEM_REJECTION}" in
    0|1) ;;
    *) die "SMOKE_EXPECT_SYSTEM_REJECTION must be 0 or 1" ;;
esac
case "${SMOKE_EXPECT_SYSTEM_LAYOUT_PASS}" in
    0|1) ;;
    *) die "SMOKE_EXPECT_SYSTEM_LAYOUT_PASS must be 0 or 1" ;;
esac
case "${SMOKE_EXPECT_UEFI_REJECTION}" in
    0|1) ;;
    *) die "SMOKE_EXPECT_UEFI_REJECTION must be 0 or 1" ;;
esac
case "${SMOKE_EXPECT_ROLLBACK_REJECTION}" in
    0|1) ;;
    *) die "SMOKE_EXPECT_ROLLBACK_REJECTION must be 0 or 1" ;;
esac
case "${QEMU_SECURE_BOOT}" in
    0|1) ;;
    *) die "QEMU_SECURE_BOOT must be 0 or 1" ;;
esac
[[ "${SMOKE_ROOTFS_START_SECTOR}" =~ ^[1-9][0-9]*$ ]] ||
    die "SMOKE_ROOTFS_START_SECTOR must be a positive integer"
[[ "${SMOKE_ROOTFS_SIZE_SECTORS}" =~ ^[1-9][0-9]*$ ]] ||
    die "SMOKE_ROOTFS_SIZE_SECTORS must be a positive integer"
[[ "${SMOKE_DATA_START_SECTOR}" =~ ^[1-9][0-9]*$ ]] ||
    die "SMOKE_DATA_START_SECTOR must be a positive integer"
[[ "${SMOKE_DATA_SIZE_SECTORS}" =~ ^[1-9][0-9]*$ ]] ||
    die "SMOKE_DATA_SIZE_SECTORS must be a positive integer"
[[ "${QEMU_NETWORK_MAC}" =~ ^([[:xdigit:]]{2}:){5}[[:xdigit:]]{2}$ ]] ||
    die "QEMU_NETWORK_MAC must be a MAC address: ${QEMU_NETWORK_MAC}"

QEMU_ACCEL="${QEMU_ACCELERATOR:-}"
if [[ -z "${QEMU_ACCEL}" ]]; then
    if [[ "${DEBUG_QEMU_KVM:-y}" == "y" || "${KVM:-0}" == "1" ]]; then
        QEMU_ACCEL="kvm"
    else
        QEMU_ACCEL="tcg"
    fi
fi

case "${QEMU_ACCEL}" in
    kvm)
        [[ -r /dev/kvm && -w /dev/kvm ]] ||
            die "KVM requested but /dev/kvm is not readable and writable; add ${USER:-the current user} to the kvm group and start a new login session (do not run with sudo)"
        ;;
    tcg) ;;
    *) die "QEMU_ACCELERATOR must be 'kvm' or 'tcg': ${QEMU_ACCEL}" ;;
esac

if [[ -n "${DEBUG_QEMU_CPU:-}" ]]; then
    QEMU_CPU="${DEBUG_QEMU_CPU}"
elif [[ "${QEMU_ACCEL}" == "kvm" ]]; then
    QEMU_CPU="host"
else
    QEMU_CPU="qemu64"
fi

case "${DEBUG_QEMU_GPU_BACKEND:-n}" in
    y)
        QEMU_GPU_BACKEND="virgl"
        ;;
    n)
        QEMU_GPU_BACKEND="2d"
        ;;
    *)
        die "DEBUG_QEMU_GPU_BACKEND must be 'y' or 'n': ${DEBUG_QEMU_GPU_BACKEND}"
        ;;
esac

case "${QEMU_GL_DISPLAY}" in
    auto | egl-headless | gtk | sdl) ;;
    *) die "QEMU_GL_DISPLAY must be 'auto', 'egl-headless', 'gtk', or 'sdl': ${QEMU_GL_DISPLAY}" ;;
esac

need_cmd qemu-system-x86_64
case "${QEMU_CPU%%,*}" in
    amd64|x86_64) die "DEBUG_QEMU_CPU expects a CPU model, not an architecture. Use host with KVM or qemu64 with TCG." ;;
esac
case "$DEBUG_QEMU_AMD_IOMMU" in
    y)
        iommu_options=$(qemu-system-x86_64 -device amd-iommu,help 2>&1) ||
            die "This QEMU does not support amd-iommu"
        iommu_device=amd-iommu
        if [[ "$iommu_options" == *dma-remap=* ]]; then
            iommu_device+=,dma-remap=on
        fi
        ;;
    n) ;;
    *) die "DEBUG_QEMU_AMD_IOMMU must be y or n" ;;
esac
need_cmd dd
need_cmd debugfs
need_cmd grep
need_cmd find
need_cmd sed
need_cmd sort
need_cmd tee
need_cmd wc

QEMU_TIMEOUT_SECONDS="${QEMU_TIMEOUT_SECONDS:-120}"
[[ "${QEMU_TIMEOUT_SECONDS}" =~ ^[1-9][0-9]*$ ]] ||
    die "QEMU_TIMEOUT_SECONDS must be a positive integer"
QEMU_NETWORK_SETTLE_SECONDS="${QEMU_NETWORK_SETTLE_SECONDS:-5}"
[[ "${QEMU_NETWORK_SETTLE_SECONDS}" =~ ^[0-9]+$ ]] ||
    die "QEMU_NETWORK_SETTLE_SECONDS must be a non-negative integer"
NETWORK_CLIENT_SMOKE="${NETWORK_CLIENT_SMOKE:-${SMOKE_TEST:-0}}"
case "${NETWORK_CLIENT_SMOKE}" in 0|1) ;; *) die "NETWORK_CLIENT_SMOKE must be 0 or 1" ;; esac
[[ "${SMOKE_GUEST_EXPECTED_EXIT}" =~ ^[0-9]+$ ]] ||
    die "SMOKE_GUEST_EXPECTED_EXIT must be a non-negative integer"
TLS_HTTP_CLIENT_SMOKE="${TLS_HTTP_CLIENT_SMOKE:-0}"
case "${TLS_HTTP_CLIENT_SMOKE}" in 0|1) ;; *) die "TLS_HTTP_CLIENT_SMOKE must be 0 or 1" ;; esac
ACCOUNTS_HTTPS_SMOKE="${ACCOUNTS_HTTPS_SMOKE:-0}"
case "${ACCOUNTS_HTTPS_SMOKE}" in 0|1) ;; *) die "ACCOUNTS_HTTPS_SMOKE must be 0 or 1" ;; esac
MPKG_RUNTIME_SMOKE="${MPKG_RUNTIME_SMOKE:-${SMOKE_TEST:-0}}"
case "${MPKG_RUNTIME_SMOKE}" in 0|1) ;; *) die "MPKG_RUNTIME_SMOKE must be 0 or 1" ;; esac
default_tcp_echo_port=$((20000 + $$ % 20000))
QEMU_TCP_ECHO_PORT="${QEMU_TCP_ECHO_PORT:-${NETWORK_SMOKE_PORT:-${default_tcp_echo_port}}}"
[[ "${QEMU_TCP_ECHO_PORT}" =~ ^[1-9][0-9]*$ && "${QEMU_TCP_ECHO_PORT}" -le 65535 ]] ||
    die "QEMU_TCP_ECHO_PORT must be a valid TCP port"
NETWORK_SMOKE_PORT="${QEMU_TCP_ECHO_PORT}"
TLS_HTTP_SMOKE_PORT="${TLS_HTTP_SMOKE_PORT:-$((40000 + $$ % 20000))}"
[[ "${TLS_HTTP_SMOKE_PORT}" =~ ^[1-9][0-9]*$ && "${TLS_HTTP_SMOKE_PORT}" -le 65530 ]] ||
    die "TLS_HTTP_SMOKE_PORT must be a valid base port with room for six listeners"
if [[ "${QEMU_TCP_ECHO_SERVER}" == "y" && "${QEMU_NETWORK}" != "y" ]]; then
    die "QEMU_TCP_ECHO_SERVER=y requires QEMU_NETWORK=y"
fi
if [[ "${NETWORK_CLIENT_SMOKE}" == "1" && "${QEMU_TCP_ECHO_SERVER}" != "y" ]]; then
    die "NETWORK_CLIENT_SMOKE requires QEMU_TCP_ECHO_SERVER=y"
fi
VIRTIO_GPU_TEST_KEYS="${VIRTIO_GPU_TEST_KEYS:-t e s t dot a p p ret}"
VIRTIO_GPU_TEST_APP_PATH="${VIRTIO_GPU_TEST_APP_PATH:-/system/applications/test.app/entry.elf}"
VIRTIO_GPU_POINTER_STRESS="${VIRTIO_GPU_POINTER_STRESS:-n}"
VIRTIO_GPU_STRESS_SWEEPS="${VIRTIO_GPU_STRESS_SWEEPS:-12}"
if [[ -z "${VIRTIO_GPU_PIXEL_CHECK+x}" ]]; then
    if [[ "${QEMU_GPU_BACKEND}" == "virgl" ]]; then
        VIRTIO_GPU_PIXEL_CHECK=n
        echo "[skip] virgl pixel capture: QEMU GL scanout has no HMP DisplaySurface"
    else
        VIRTIO_GPU_PIXEL_CHECK=y
    fi
fi
[[ "${VIRTIO_GPU_STRESS_SWEEPS}" =~ ^[1-9][0-9]*$ ]] ||
    die "VIRTIO_GPU_STRESS_SWEEPS must be a positive integer"

need_file "${MDEV_IMAGE:-${ARTIFACT_DIR}/disk.img}"
need_file "${OVMF_CODE}"
need_file "${OVMF_VARS_TEMPLATE}"
need_file "${SCRIPT_DIR}/check-smoke-logs.sh"
if [[ "${QEMU_TCP_ECHO_SERVER}" == "y" ]]; then
    need_cmd perl
    need_file "${SCRIPT_DIR}/network-smoke-server.pl"
fi
if [[ "${NETWORK_CLIENT_SMOKE}" == "1" ]]; then
    need_cmd nc
fi
if [[ "${TLS_HTTP_CLIENT_SMOKE}" == "1" ]]; then
    need_cmd python3
    need_file "${SCRIPT_DIR}/tls-http-smoke-server.py"
    need_file "${TLS_BAD_CV_SERVER}"
fi

if [[ ! -f "${OVMF_VARS}" || ( -z "${OVMF_VARS_EXTERNAL}" && -z "${MDEV_RUNTIME_DIR:-}" ) ]]; then
    cp "${OVMF_VARS_TEMPLATE}" "${OVMF_VARS}"
fi
OS_DISK="${MDEV_IMAGE:-${ARTIFACT_DIR}/disk.img}"
if [[ -n "${MDEV_PACKAGE:-}" ]]; then
    python3 "${SCRIPT_DIR}/testing/inbox.py"
fi
if [[ "${SMOKE_TEST:-0}" == "1" ]]; then
    OS_DISK="${RUN_DIR}/disk.img"
    if [[ "${SMOKE_PROGRESS:-0}" == "1" ]]; then echo "[smoke] copying isolated disk for this boot"; fi
    cp --reflink=auto --sparse=always "${ARTIFACT_DIR}/disk.img" "${OS_DISK}"
fi
: > "${SERIAL_LOG}"

if [[ -n "${SMOKE_USER_DATABASE_FIXTURE}" ]]; then
    need_file "${SMOKE_USER_DATABASE_FIXTURE}"
    if [[ "${SMOKE_PROGRESS:-0}" == "1" ]]; then echo "[smoke] extracting selected data partition"; fi
    dd if="${OS_DISK}" of="${DATA_IMAGE}" bs=1M iflag=skip_bytes,count_bytes \
        skip="$((SMOKE_DATA_START_SECTOR * 512))" \
        count="$((SMOKE_DATA_SIZE_SECTORS * 512))" status=none
    [[ $(stat -c %s "${DATA_IMAGE}") -eq $((SMOKE_DATA_SIZE_SECTORS * 512)) ]] ||
        die "selected data partition extraction was incomplete"
    if [[ "${SMOKE_PROGRESS:-0}" == "1" ]]; then echo "[smoke] preparing isolated test account"; fi
    debugfs -w -R 'rm /var/lib/accounts/users.db' "${DATA_IMAGE}" >/dev/null 2>&1
    debugfs -w -R "write ${SMOKE_USER_DATABASE_FIXTURE} /var/lib/accounts/users.db" \
        "${DATA_IMAGE}" >/dev/null 2>&1 ||
        die "could not install the isolated smoke user database"
    debugfs -w -R 'set_inode_field /var/lib/accounts/users.db mode 0100600' \
        "${DATA_IMAGE}" >/dev/null 2>&1 ||
        die "could not secure the isolated smoke user database"
    if [[ "${SMOKE_PROGRESS:-0}" == "1" ]]; then echo "[smoke] writing selected data partition back to test disk"; fi
    dd if="${DATA_IMAGE}" of="${OS_DISK}" bs=1M oflag=seek_bytes \
        seek="$((SMOKE_DATA_START_SECTOR * 512))" conv=notrunc status=none
    rm -f "${DATA_IMAGE}"
    if [[ "${SMOKE_PROGRESS:-0}" == "1" ]]; then echo "[smoke] test disk ready; starting QEMU"; fi
fi

QEMU_MACHINE="q35,accel=${QEMU_ACCEL}"
if [[ "${QEMU_SECURE_BOOT}" == "1" ]]; then QEMU_MACHINE+=",smm=on"; fi

QEMU_ARGS=(
    -machine "${QEMU_MACHINE}"
    -m "${QEMU_MEMORY_MIB}M"
    -smp "${QEMU_SMP}"
    -cpu "${QEMU_CPU}"
    -rtc base=utc,clock=host
    -serial stdio
    -boot order=c,menu=off,strict=on
    -drive "if=pflash,format=raw,readonly=on,file=${OVMF_CODE}"
    -drive "if=pflash,format=raw,file=${OVMF_VARS}"
    -drive "id=osdisk,if=none,format=raw,file=${OS_DISK}"
    -device "virtio-blk-pci,disable-modern=on,drive=osdisk,bootindex=1"
    -object "rng-random,id=rng0,filename=/dev/urandom"
    -device "virtio-rng-pci,rng=rng0"
    -trace "enable=qemu_system_*request,file=${RUN_DIR}/qemu-trace.log"
)

if [[ "$DEBUG_QEMU_AMD_IOMMU" == y ]]; then
    QEMU_ARGS+=(-device "$iommu_device")
    echo "[run] guest IOMMU=$iommu_device"
fi

if [[ "${QEMU_SECURE_BOOT}" == "1" ]]; then
    QEMU_ARGS+=(-global "driver=cfi.pflash01,property=secure,value=on")
fi

if [[ "${QEMU_LOW_LEVEL_TRACE}" == "y" ]]; then
    QEMU_ARGS+=(
        -d guest_errors,int,cpu_reset
        -D "${RUN_DIR}/qemu-debug.log"
    )
fi

if [[ "${DEBUG_QEMU_MBOOT_TRACE:-n}" == "y" ]]; then
    QEMU_ARGS+=(-trace "enable=virtio_serial_*,file=${MBOOT_VIRTIO_TRACE}")
fi

if [[ "${QEMU_NETWORK}" == "y" ]]; then
    QEMU_ARGS+=(
        -netdev "user,id=net0"
        -device "virtio-net-pci,disable-legacy=on,netdev=net0,mac=${QEMU_NETWORK_MAC}"
    )
    if [[ -n "${QEMU_NETWORK_PCAP}" ]]; then
        QEMU_ARGS+=(
            -object "filter-dump,id=netdump,netdev=net0,file=${QEMU_NETWORK_PCAP}"
        )
    fi
fi

if [[ "${QEMU_VIRTIO_GPU_ENABLED}" == "y" ]]; then
    need_cmd nc
    if [[ "${QEMU_GPU_BACKEND}" == "virgl" ]]; then
        QEMU_ARGS+=(-device "virtio-gpu-gl-pci,id=virtio-gpu,disable-legacy=on")
    else
        QEMU_ARGS+=(-device "virtio-gpu-pci,id=virtio-gpu,disable-legacy=on")
    fi
fi

if [[ "${QEMU_TOUCH}" == "y" ]]; then
    [[ "${DRIVER_VIRTIO_TOUCH:-n}" == "y" ]] || die "QEMU_TOUCH requires DRIVER_VIRTIO_TOUCH=y"
    QEMU_ARGS+=(-device "virtio-multitouch-pci,disable-legacy=on")
fi

# Prefer absolute USB input when xHCI is available. Relative input is opt-in on these machines.
pointer_mode=${QEMU_POINTER:-auto}
if [[ $pointer_mode == auto ]]; then
    if [[ $ENABLE_XHCI == 1 ]]; then
        pointer_mode=tablet
    else
        pointer_mode=relative
    fi
fi
if [[ $ENABLE_XHCI == 1 ]]; then
    QEMU_ARGS+=(-device "qemu-xhci,id=xhci")
fi
case "$pointer_mode" in
    relative)
        [[ ${DRIVER_I8042:-n} == y || ${QEMU_POINTER:-auto} == auto ]] || die "Relative mouse requires DRIVER_I8042=y"
        ;;
    tablet)
        [[ $ENABLE_XHCI == 1 ]] || die "USB tablet requires DRIVER_XHCI=y"
        QEMU_ARGS+=(-device "usb-tablet,bus=xhci.0")
        ;;
    *) die "QEMU_POINTER must be auto, relative or tablet" ;;
esac

if [[ "${DEBUG_QEMU_GUI:-y}" != "y" || "${NOGUI:-0}" == "1" ]]; then
    GUI_MODE=0
    # Preserve a stopped guest for smoke diagnostics. Interactive sessions
    # must honor guest-initiated restart and power-off.
    QEMU_ARGS+=(-no-reboot -no-shutdown)
    if [[ "${QEMU_VIRTIO_GPU_ENABLED}" == "y" && "${QEMU_GPU_BACKEND}" == "virgl" ]]; then
        if [[ "${QEMU_GL_DISPLAY}" == "auto" ]]; then
            if [[ -n "${DRM_RENDER_NODE}" ]]; then
                QEMU_GL_DISPLAY="egl-headless"
            else
                die "headless virgl requires an accessible DRM render node; no usable /dev/dri/renderD* was found (set QEMU_GL_DISPLAY=gtk only for an explicit desktop GL run)"
            fi
        fi
        case "${QEMU_GL_DISPLAY}" in
            egl-headless) QEMU_ARGS+=(-display egl-headless) ;;
            gtk) QEMU_ARGS+=(-display gtk,gl=on) ;;
            sdl) QEMU_ARGS+=(-display sdl,gl=on) ;;
        esac
    else
        QEMU_ARGS+=(-display none)
    fi
    if [[ "${DEBUG_QEMU_VIRTIO_GPU:-n}" == "y" || "${NETWORK_CLIENT_SMOKE}" == "1" || "${TLS_HTTP_CLIENT_SMOKE}" == "1" || "${ACCOUNTS_HTTPS_SMOKE}" == "1" || "${SMOKE_AUTO_LOGIN}" == "1" || -n "${SMOKE_GUEST_COMMAND}" ]]; then
        QEMU_ARGS+=(-monitor "unix:${MONITOR_SOCKET},server=on,wait=off")
    else
        QEMU_ARGS+=(-monitor none)
    fi
elif [[ "${QEMU_VIRTIO_GPU_ENABLED}" == "y" && "${QEMU_GPU_BACKEND}" == "virgl" ]]; then
    if [[ "${QEMU_GL_DISPLAY}" == "auto" ]]; then
        QEMU_GL_DISPLAY="gtk"
    fi
    case "${QEMU_GL_DISPLAY}" in
        gtk) QEMU_ARGS+=(-display gtk,gl=on,show-cursor=off,window-close=off -monitor none) ;;
        sdl) QEMU_ARGS+=(-display sdl,gl=on,window-close=off -monitor none) ;;
        egl-headless) die "QEMU_GL_DISPLAY=egl-headless cannot provide a GUI window; use sdl or gtk" ;;
    esac
else
    QEMU_ARGS+=(-display gtk,show-cursor=off,window-close=off -monitor none)
fi

# The QEMU debugger controls the whole VM. Never expose it on TCP.
gdb_mode="${QEMU_GDB:-}"
if [[ -z "$gdb_mode" ]]; then
    gdb_mode=off
    if [[ "${DEBUG_QEMU_DEBUG:-n}" == y || "${DEBUG:-0}" != 0 ]]; then
        gdb_mode=wait
    fi
fi
debug_dir="${RUN_DIR}/debug"
gdb_socket="${debug_dir}/gdb.sock"
private_debug_dir() {
    [[ -d "$debug_dir" && ! -L "$debug_dir" && -O "$debug_dir" && "$(stat -c %a "$debug_dir")" == 700 ]]
}
clear_gdb_socket() {
    if private_debug_dir && [[ -S "$gdb_socket" && ! -L "$gdb_socket" && -O "$gdb_socket" ]]; then
        unlink -- "$gdb_socket"
    fi
}
# The per-VM runner lock is held through cleanup.
clear_gdb_socket
case "$gdb_mode" in
    off) ;;
    attach|wait)
        mkdir -m 700 -p -- "$debug_dir"
        private_debug_dir || die "GDB requires a private debug directory"
        [[ ! -e "$gdb_socket" && ! -L "$gdb_socket" ]] || die "GDB socket path already in use"
        QEMU_ARGS+=(-chardev "socket,id=localgdb,path=${gdb_socket//,/,,},server=on,wait=off" -gdb chardev:localgdb)
        if [[ "$gdb_mode" == wait ]]; then QEMU_ARGS+=(-S); fi
        ;;
    *) die "QEMU_GDB must be off, attach or wait" ;;
esac

QEMU_PID=""
QMP_DIAG_PID=""

if [[ "${GUI_MODE}" -eq 1 && "${QEMU_QMP_DIAGNOSTICS}" == "y" ]]; then
    QEMU_ARGS+=(-qmp "unix:${RUN_DIR}/qemu-qmp.sock,server=on,wait=off")
fi
NETWORK_SERVER_PID=""
TLS_HTTP_SERVER_PID=""
TLS_BAD_CV_SERVER_PID=""

cleanup() {
    if [[ -n "${QMP_DIAG_PID:-}" ]]; then
        kill -TERM "${QMP_DIAG_PID}" 2>/dev/null || true
        wait "${QMP_DIAG_PID}" 2>/dev/null || true
        QMP_DIAG_PID=""
    fi
    if [[ -n "${QEMU_PID:-}" ]]; then
        kill -TERM "${QEMU_PID}" 2>/dev/null || true
        for _ in {1..20}; do
            if ! kill -0 "${QEMU_PID}" 2>/dev/null; then
                break
            fi
            sleep 0.1
        done
        kill -KILL "${QEMU_PID}" 2>/dev/null || true
        wait "${QEMU_PID}" 2>/dev/null || true
    fi
    if [[ -n "${NETWORK_SERVER_PID:-}" ]]; then
        kill -TERM "${NETWORK_SERVER_PID}" 2>/dev/null || true
        wait "${NETWORK_SERVER_PID}" 2>/dev/null || true
        NETWORK_SERVER_PID=""
    fi
    if [[ -n "${TLS_HTTP_SERVER_PID:-}" ]]; then
        kill -TERM "${TLS_HTTP_SERVER_PID}" 2>/dev/null || true
        wait "${TLS_HTTP_SERVER_PID}" 2>/dev/null || true
        TLS_HTTP_SERVER_PID=""
    fi
    if [[ -n "${TLS_BAD_CV_SERVER_PID:-}" ]]; then
        kill -TERM "${TLS_BAD_CV_SERVER_PID}" 2>/dev/null || true
        wait "${TLS_BAD_CV_SERVER_PID}" 2>/dev/null || true
        TLS_BAD_CV_SERVER_PID=""
    fi
}

cleanup_files() {
    if [[ "${SMOKE_TEST:-0}" == "1" && "${KEEP_SMOKE_ARTIFACTS:-0}" != "1" ]]; then
        rm -f "${OS_DISK}" "${ROOTFS_IMAGE}" "${DATA_IMAGE}"
        if [[ -z "${OVMF_VARS_EXTERNAL}" ]]; then rm -f "${OVMF_VARS}"; fi
    fi
}

cleanup_all() {
    cleanup
    clear_gdb_socket
    cleanup_files
}
trap cleanup_all EXIT

log_has() {
    grep -aFq "$1" "${SERIAL_LOG}"
}

hmp_command() {
    printf '%s\n' "$1" | nc -U -q 0 -w 2 "${MONITOR_SOCKET}" >/dev/null
}

hmp_screendump() {
    printf 'screendump %s virtio-gpu 0\n' "${GPU_SCREENSHOT}" |
        nc -U -q 0 -w 2 "${MONITOR_SOCKET}"
}

hmp_type_text() {
    local input="$1"
    local character
    local key
    local index
    for ((index = 0; index < ${#input}; index++)); do
        character="${input:index:1}"
        case "${character}" in
            ' ') key="spc" ;;
            '.') key="dot" ;;
            '-') key="minus" ;;
            '/') key="slash" ;;
            ':') key="shift-semicolon" ;;
            [a-z0-9]) key="${character}" ;;
            *) die "unsupported smoke-test keyboard character: ${character}" ;;
        esac
        hmp_command "sendkey ${key}"
        sleep 0.05
    done
    hmp_command "sendkey ret"
}

wait_for_log() {
    local label="$1"
    local pattern="$2"
    local timeout="$3"
    local deadline=$((SECONDS + timeout))
    while ((SECONDS < deadline)); do
        log_has "${pattern}" && return 0
        kill -0 "${QEMU_PID}" 2>/dev/null ||
            die "QEMU exited while waiting for ${label}; see ${SERIAL_LOG}"
        sleep 0.1
    done
    die "timed out waiting for ${label}: pattern='${pattern}' log=${SERIAL_LOG}"
}

wait_for_new_log() {
    local label="$1"
    local first_line="$2"
    local pattern="$3"
    local timeout="$4"
    local deadline=$((SECONDS + timeout))
    while ((SECONDS < deadline)); do
        if sed -n "${first_line},\$p" "${SERIAL_LOG}" | grep -aFq -- "${pattern}"; then
            return 0
        fi
        kill -0 "${QEMU_PID}" 2>/dev/null ||
            die "QEMU exited while waiting for ${label}; see ${SERIAL_LOG}"
        sleep 0.1
    done
    die "timed out waiting for ${label}: pattern='${pattern}' log=${SERIAL_LOG}"
}

run_guest_command() {
    local expected_exit="$1"
    local command="$2"
    shift 2
    local first_line=$(($(wc -l < "${SERIAL_LOG}") + 1))
    local exit_relative
    local prompt_line
    local pattern
    hmp_type_text "${command}"
    for pattern in "$@"; do
        wait_for_new_log "guest command '${command}'" "${first_line}" "${pattern}" 30
    done
    wait_for_new_log "guest command exit '${command}'" "${first_line}" \
        "Process exiting with code: ${expected_exit}" 30
    exit_relative="$(
        sed -n "${first_line},\$p" "${SERIAL_LOG}" |
            grep -anF -- "Process exiting with code: ${expected_exit}" |
            tail -n 1 |
            cut -d: -f1
    )"
    [[ -n "${exit_relative}" ]] || die "could not locate guest command exit line"
    prompt_line=$((first_line + exit_relative))
    wait_for_new_log "shell prompt after '${command}'" "${prompt_line}" "/ $" 10
}

start_network_echo_server() {
    local mode="persistent"
    : > "${NETWORK_SERVER_LOG}"
    perl "${SCRIPT_DIR}/network-smoke-server.pl" \
        "${NETWORK_SMOKE_PORT}" "${NETWORK_SERVER_READY}" "${mode}" \
        > "${NETWORK_SERVER_LOG}" 2>&1 &
    NETWORK_SERVER_PID=$!
    for _ in {1..100}; do
        if [[ -s "${NETWORK_SERVER_READY}" ]]; then
            echo "[run] TCP echo server guest=10.0.2.2:${NETWORK_SMOKE_PORT} mode=${mode}"
            return 0
        fi
        kill -0 "${NETWORK_SERVER_PID}" 2>/dev/null ||
            die "network smoke server exited before becoming ready; see ${NETWORK_SERVER_LOG}"
        sleep 0.05
    done
    die "network smoke server did not become ready; see ${NETWORK_SERVER_LOG}"
}

start_tls_http_server() {
    : > "${TLS_HTTP_SERVER_LOG}"
    rm -f "${TLS_HTTP_SERVER_READY}"
    python3 "${SCRIPT_DIR}/tls-http-smoke-server.py" \
        "${TLS_HTTP_SMOKE_PORT}" "${TLS_HTTP_SERVER_READY}" \
        > "${TLS_HTTP_SERVER_LOG}" 2>&1 &
    TLS_HTTP_SERVER_PID=$!
    for _ in {1..100}; do
        if [[ -s "${TLS_HTTP_SERVER_READY}" ]]; then
            echo "[run] TLS HTTP smoke server guest=10.0.2.2:${TLS_HTTP_SMOKE_PORT}"
            return 0
        fi
        kill -0 "${TLS_HTTP_SERVER_PID}" 2>/dev/null ||
            die "TLS HTTP smoke server exited before becoming ready; see ${TLS_HTTP_SERVER_LOG}"
        sleep 0.05
    done
    die "TLS HTTP smoke server did not become ready; see ${TLS_HTTP_SERVER_LOG}"
}

start_tls_bad_cv_server() {
    : > "${TLS_BAD_CV_SERVER_LOG}"
    rm -f "${TLS_BAD_CV_SERVER_READY}"
    "${TLS_BAD_CV_SERVER}" \
        "$((TLS_HTTP_SMOKE_PORT + 4))" "${TLS_BAD_CV_SERVER_READY}" \
        "${ROOT_DIR}/user/crates/tls-client/test-fixtures/server.cert.pem" \
        "${ROOT_DIR}/user/crates/tls-client/test-fixtures/server.key.pem" \
        > "${TLS_BAD_CV_SERVER_LOG}" 2>&1 &
    TLS_BAD_CV_SERVER_PID=$!
    for _ in {1..100}; do
        if [[ -s "${TLS_BAD_CV_SERVER_READY}" ]]; then
            echo "[run] bad CertificateVerify server guest=10.0.2.2:$((TLS_HTTP_SMOKE_PORT + 4))"
            return 0
        fi
        kill -0 "${TLS_BAD_CV_SERVER_PID}" 2>/dev/null ||
            die "bad CertificateVerify server exited before becoming ready; see ${TLS_BAD_CV_SERVER_LOG}"
        sleep 0.05
    done
    die "bad CertificateVerify server did not become ready; see ${TLS_BAD_CV_SERVER_LOG}"
}

start_qemu() {
    echo "[run] qemu pointer=${pointer_mode} accelerator=${QEMU_ACCEL} cpu=${QEMU_CPU} gpu=${QEMU_GPU_BACKEND} gl-display=${QEMU_GL_DISPLAY} network=${QEMU_NETWORK} mac=${QEMU_NETWORK_MAC}"

    qemu-system-x86_64 "${QEMU_ARGS[@]}" > >(tee -a "${SERIAL_LOG}") 2>&1 &

    QEMU_PID=$!
    if [[ "$gdb_mode" != off ]]; then
        local attempt
        for ((attempt=0; attempt<100; attempt++)); do
            kill -0 "$QEMU_PID" 2>/dev/null || die "QEMU exited before GDB became available"
            if [[ -S "$gdb_socket" ]]; then
                echo "[run] GDB ($gdb_mode): target remote $gdb_socket"
                return
            fi
            sleep 0.05
        done
        die "Timed out waiting for the QEMU GDB socket"
    fi
}

start_qmp_diagnostics() {
    local qmp_socket="${RUN_DIR}/qemu-qmp.sock"
    local qmp_log="${RUN_DIR}/qemu-qmp.log"

    (
        for _ in {1..100}; do
            [[ -S "${qmp_socket}" ]] && break
            kill -0 "${QEMU_PID}" 2>/dev/null || exit 0
            sleep 0.05
        done
        [[ -S "${qmp_socket}" ]] || exit 0

        while kill -0 "${QEMU_PID}" 2>/dev/null; do
            response=$(
                {
                    printf '%s\n' '{"execute":"qmp_capabilities"}'
                    printf '%s\n' '{"execute":"query-status","id":"status"}'
                    sleep 0.05
                } | nc -U -q 1 -w 2 "${qmp_socket}" 2>/dev/null || true
            )
            if printf '%s' "${response}" |
                grep -Eq '"status"[[:space:]]*:[[:space:]]*"(shutdown|paused|internal-error)"'; then
                {
                    printf '[qmp] stopped at %s\n' "$(date --iso-8601=seconds)"
                    printf '%s\n' "${response}"
                    {
                        printf '%s\n' '{"execute":"qmp_capabilities"}'
                        printf '%s\n' '{"execute":"query-status","id":"final-status"}'
                        printf '%s\n' '{"execute":"query-cpus-fast","id":"cpus"}'
                        printf '%s\n' '{"execute":"human-monitor-command","arguments":{"command-line":"info registers -a"},"id":"registers"}'
                        printf '%s\n' '{"execute":"human-monitor-command","arguments":{"command-line":"info cpus"},"id":"info-cpus"}'
                        sleep 0.1
                    } | nc -U -q 1 -w 3 "${qmp_socket}" 2>&1 || true
                } >"${qmp_log}"
                exit 0
            fi
            sleep 0.05
        done
    ) &
    QMP_DIAG_PID=$!
}

if [[ "${QEMU_TCP_ECHO_SERVER}" == "y" ]]; then
    start_network_echo_server
fi
if [[ "${TLS_HTTP_CLIENT_SMOKE}" == "1" ]]; then
    start_tls_http_server
    start_tls_bad_cv_server
fi

start_qemu

if [[ "${GUI_MODE}" -eq 1 ]]; then
    if [[ "${QEMU_QMP_DIAGNOSTICS}" == "y" ]]; then
        start_qmp_diagnostics
    fi
    echo "[done] serial log: ${SERIAL_LOG}"
    set +e
    wait "${QEMU_PID}"
    QEMU_STATUS=$?
    set -e
    exit "${QEMU_STATUS}"
fi

NEXT_LINE=1
COMPLETED=0
LOGIN_READY_AT=0
LOGIN_SENT=0
DEADLINE=$((SECONDS + QEMU_TIMEOUT_SECONDS))
while ((SECONDS < DEADLINE)); do
    while IFS= read -r line; do
        if [[ "${line}" == *"PAGE FAULT"* || "${line}" == *"Faulting user context:"* || "${line}" == *"panic"* || "${line}" == *"Error: MochiOs("* ]]; then
            die "fatal runtime error observed during QEMU run"
        fi
        if [[ "${line}" == *"core.service: manifest read timed out"* ]]; then
            die "boot filesystem unavailable during QEMU run; see ${SERIAL_LOG}"
        fi
    done < <(sed -n "${NEXT_LINE},\$p" "${SERIAL_LOG}")

    NEXT_LINE="$(($(wc -l < "${SERIAL_LOG}") + 1))"

    if [[ "${SMOKE_EXPECT_SYSTEM_REJECTION}" == "1" ]] \
        && log_has "signature verification failed"; then
        COMPLETED=1
        break
    fi
    if [[ "${SMOKE_EXPECT_UEFI_REJECTION}" == "1" ]] && log_has "[mBoot]"; then
        die "UEFI executed an untrusted mBoot image"
    fi
    if [[ "${SMOKE_EXPECT_SYSTEM_LAYOUT_PASS}" == "1" ]] \
        && log_has "selftest-system-layout: pass"; then
        ! log_has "selftest-system-layout: FAIL" || die "System/Data layout selftest failed"
        COMPLETED=1
        break
    fi
    if [[ "${SMOKE_EXPECT_ROLLBACK_REJECTION}" == "1" ]] \
        && log_has "rollback rejected:"; then
        COMPLETED=1
        break
    fi

    if [[ "${SMOKE_AUTO_LOGIN}" == "1" && "${LOGIN_SENT}" == "0" ]] \
        && log_has "exec: loaded '/system/services/secure-ui.service'"; then
        if [[ "${LOGIN_READY_AT}" == "0" ]]; then
            LOGIN_READY_AT="${SECONDS}"
        elif ((SECONDS - LOGIN_READY_AT >= 2)) && [[ -S "${MONITOR_SOCKET}" ]]; then
            hmp_command "sendkey ret"
            LOGIN_SENT=1
        fi
    fi

    if log_has "filesystem.service: native System mounted at LBA " \
        && log_has "Kernel initialization complete. Entering idle loop" \
        && log_has "exec: boot-selected initial image" \
        && log_has "exec: loaded '/system/services/logger.service'" \
        && log_has "exec: loaded '/system/services/capability.service'" \
        && log_has "exec: loaded '/system/services/service-manager.service'" \
        && log_has "exec: loaded '/system/services/drivers.service'" \
        && log_has "exec: loaded '/system/services/input.service'" \
        && log_has "exec: loaded '/system/services/display.driver'" \
        && log_has "exec: loaded '/system/services/compositor.service'" \
        && log_has "exec: loaded '/system/bin/drivers/ps2/i8042.driver/entry.elf'" \
        && log_has "exec: loaded '/system/bin/drivers/network/virtio-net.driver/virtio-net.driver'" \
        && log_has "exec: loaded '/system/services/network.service'" \
        && log_has "exec: loaded '/system/services/user.service'" \
        && log_has "exec: loaded '/system/services/secure-ui.service'" \
        && log_has "exec: loaded '/system/services/workspace.service'" \
        && log_has "exec: loaded '/system/services/linux.service'" \
        && log_has "service-manager.service: Binder.app ready"; then
        COMPLETED=1
        break
    fi

    if ! kill -0 "${QEMU_PID}" 2>/dev/null; then
        die "QEMU exited before the smoke-test completion logs were observed; see ${SERIAL_LOG}"
    fi

    sleep 0.1
done

if [[ "${SMOKE_EXPECT_UEFI_REJECTION}" == "1" ]]; then
    ! log_has "kernel: start" || die "kernel started after UEFI image rejection"
    echo "[done] UEFI Secure Boot rejected the untrusted mBoot image"
    echo "[done] serial log: ${SERIAL_LOG}"
    exit 0
fi

[[ "${COMPLETED}" == "1" ]] ||
    die "QEMU smoke test timed out after ${QEMU_TIMEOUT_SECONDS}s; see ${SERIAL_LOG}"

if [[ "${SMOKE_EXPECT_SYSTEM_REJECTION}" == "1" ]]; then
    ! log_has "kernel: start" || die "kernel started after System signature rejection"
    echo "[done] unsigned or modified System was rejected before kernel load"
    echo "[done] serial log: ${SERIAL_LOG}"
    exit 0
fi
if [[ "${SMOKE_EXPECT_SYSTEM_LAYOUT_PASS}" == "1" ]]; then
    echo "[done] System is read-only and Data libraries are writable under KVM"
    echo "[done] serial log: ${SERIAL_LOG}"
    exit 0
fi
if [[ "${SMOKE_EXPECT_ROLLBACK_REJECTION}" == "1" ]]; then
    ! log_has "kernel: start" || die "kernel started after rollback rejection"
    echo "[done] signed build below the persistent rollback floor was rejected"
    echo "[done] serial log: ${SERIAL_LOG}"
    exit 0
fi

if [[ "${QEMU_NETWORK}" == "y" && "${QEMU_NETWORK_SETTLE_SECONDS}" -gt 0 ]]; then
    sleep "${QEMU_NETWORK_SETTLE_SECONDS}"
fi

if [[ "${NETWORK_CLIENT_SMOKE}" == "1" ]]; then
    run_guest_command 0 "net resolve localhost" "localhost -> 127.0.0.1"
    run_guest_command 0 \
        "net tcp-connect 10.0.2.2 ${NETWORK_SMOKE_PORT}" \
        "Connected to 10.0.2.2:${NETWORK_SMOKE_PORT}"
    run_guest_command 0 \
        "net tcp-send 10.0.2.2 ${NETWORK_SMOKE_PORT} mochios-tcp-smoke" \
        "sent=17 received=17 data=mochios-tcp-smoke"
    for _ in {1..100}; do
        [[ "$(grep -Fc 'network-smoke-server: echoed=' "${NETWORK_SERVER_LOG}")" -ge 2 ]] && break
        sleep 0.05
    done
    grep -Fq "network-smoke-server: echoed=0" "${NETWORK_SERVER_LOG}" ||
        die "network smoke server did not observe the connect-only guest FIN"
    grep -Fq "network-smoke-server: echoed=17" "${NETWORK_SERVER_LOG}" ||
        die "network smoke server did not echo the expected payload"
fi

if [[ -n "${SMOKE_GUEST_COMMAND}" ]]; then
    if [[ -n "${SMOKE_GUEST_EXPECT}" ]]; then
        run_guest_command "${SMOKE_GUEST_EXPECTED_EXIT}" \
            "${SMOKE_GUEST_COMMAND}" "${SMOKE_GUEST_EXPECT}"
    else
        run_guest_command "${SMOKE_GUEST_EXPECTED_EXIT}" "${SMOKE_GUEST_COMMAND}"
    fi
fi

if [[ "${TLS_HTTP_CLIENT_SMOKE}" == "1" ]]; then
    run_guest_command 0 \
        "net tls-connect tls.test.mochios ${TLS_HTTP_SMOKE_PORT}" \
        "TLS version: TLS 1.3" \
        "Server hostname: tls.test.mochios" \
        "Certificate issuer:"
    run_guest_command 0 \
        "net https-get https://tls.test.mochios:${TLS_HTTP_SMOKE_PORT}/content-length" \
        "Status: 200" \
        'Body:' \
        '"framing":"content-length"'
    run_guest_command 0 \
        "net https-get https://tls.test.mochios:${TLS_HTTP_SMOKE_PORT}/chunked" \
        "Status: 200" \
        "mochiOS chunked smoke"
    run_guest_command 1 \
        "net tls-connect untrusted.test.mochios $((TLS_HTTP_SMOKE_PORT + 1))" \
        "TLS failure: CertificateInvalid"
    run_guest_command 1 \
        "net tls-connect mismatch.test.mochios ${TLS_HTTP_SMOKE_PORT}" \
        "TLS failure: HostnameMismatch"
    run_guest_command 1 \
        "net tls-connect expired.test.mochios $((TLS_HTTP_SMOKE_PORT + 2))" \
        "TLS failure: CertificateInvalid"
    run_guest_command 1 \
        "net tls-connect tls.test.mochios $((TLS_HTTP_SMOKE_PORT + 4))" \
        "TLS failure: CertificateInvalid"
    run_guest_command 1 \
        "net tls-connect tls.test.mochios $((TLS_HTTP_SMOKE_PORT + 5))" \
        "TLS failure: Timeout"
    run_guest_command 1 \
        "net https-get https://tls.test.mochios:$((TLS_HTTP_SMOKE_PORT + 3))/content-length" \
        "HTTP failure: Tls"
    run_guest_command 1 \
        "net https-get https://tls.test.mochios:${TLS_HTTP_SMOKE_PORT}/header-overflow" \
        "HTTP failure: HeaderLimit"
    run_guest_command 1 \
        "net https-get https://tls.test.mochios:${TLS_HTTP_SMOKE_PORT}/bad-content-length" \
        "HTTP failure: InvalidResponse"
    run_guest_command 1 \
        "net https-get https://tls.test.mochios:${TLS_HTTP_SMOKE_PORT}/bad-chunk" \
        "HTTP failure: ChunkError"
    run_guest_command 1 \
        "net https-get https://tls.test.mochios:${TLS_HTTP_SMOKE_PORT}/redirect-http" \
        "HTTP failure: RedirectRejected"
    run_guest_command 1 \
        "net https-get https://tls.test.mochios:${TLS_HTTP_SMOKE_PORT}/body-overflow" \
        "HTTP failure: BodyLimit"
    run_guest_command 0 "net stats" \
        "tls_connections_attempted=" \
        "tls_decrypt_failures=1" \
        "http_requests="
fi

if [[ "${ACCOUNTS_HTTPS_SMOKE}" == "1" ]]; then
    run_guest_command 0 \
        "net tls-connect accounts.mochios.org 443" \
        "TLS version: TLS 1.3" \
        "Server hostname: accounts.mochios.org"
    run_guest_command 0 \
        "net https-get https://accounts.mochios.org/health" \
        "Status: 200" \
        '"service":"accounts"' \
        '"status":"ok"'
fi

if [[ "${MPKG_RUNTIME_SMOKE}" == "1" ]]; then
    run_guest_command 0 "mpk /system/samples/mpk-test.mpkg"
fi

if [[ "${DEBUG_QEMU_VIRTIO_GPU:-n}" == "y" ]]; then
    sleep 1
    for key in ${VIRTIO_GPU_TEST_KEYS}; do
        hmp_command "sendkey ${key}"
        sleep 0.15
    done
    APP_DEADLINE=$((SECONDS + 30))
    while ((SECONDS < APP_DEADLINE)); do
        if log_has "exec: loaded '${VIRTIO_GPU_TEST_APP_PATH}'"; then
            break
        fi
        sleep 0.1
    done
    log_has "exec: loaded '${VIRTIO_GPU_TEST_APP_PATH}'" ||
        die "configured ViewKit application did not launch; see ${SERIAL_LOG}"
    sleep 2
    if [[ "${VIRTIO_GPU_POINTER_STRESS}" == "y" ]]; then
        {
            printf '%s\n' "mouse_move 0 360" "mouse_move -600 0"
            for ((sweep = 0; sweep < VIRTIO_GPU_STRESS_SWEEPS; sweep++)); do
                for _ in {1..25}; do
                    printf '%s\n' "mouse_move 48 0"
                    sleep 0.01
                done
                for _ in {1..25}; do
                    printf '%s\n' "mouse_move -48 0"
                    sleep 0.01
                done
            done
        } | nc -U -q 1 "${MONITOR_SOCKET}" >/dev/null
    else
        for _ in {1..12}; do
            hmp_command "mouse_move 1 1"
            sleep 0.05
        done
    fi
    if grep -aEq "PAGE FAULT|Faulting user context:|EXCEPTION:|panic" "${SERIAL_LOG}"; then
        die "fault or panic observed after ViewKit pointer input; see ${SERIAL_LOG}"
    fi

    if [[ "${VIRTIO_GPU_PIXEL_CHECK}" == "y" ]]; then
        PIXELS_READY=0
        SCREENSHOT_RESPONSE=""
        for _ in {1..300}; do
            SCREENSHOT_RESPONSE="$(hmp_screendump 2>&1 || true)"
            if [[ -s "${GPU_SCREENSHOT}" ]] \
                && "${SCRIPT_DIR}/check-virtio-gpu-pixels.pl" \
                    "${GPU_SCREENSHOT}" >/dev/null 2>&1; then
                PIXELS_READY=1
                break
            fi
            sleep 0.1
        done
        if [[ ! -f "${GPU_SCREENSHOT}" ]]; then
            if [[ "${SCREENSHOT_RESPONSE}" == *"Error: no surface"* ]]; then
                die "virtio-gpu screendump failed: QEMU reported no DisplaySurface"
            fi
            die "virtio-gpu screendump failed; monitor returned no image"
        fi
        [[ "${PIXELS_READY}" == "1" ]] ||
            die "virtio-gpu scanout did not reach the expected test scene"
        "${SCRIPT_DIR}/check-virtio-gpu-pixels.pl" "${GPU_SCREENSHOT}"
    else
        hmp_screendump >/dev/null
    fi
fi

sleep 1
cleanup
QEMU_PID=""

if [[ "${TLS_HTTP_CLIENT_SMOKE}" == "1" ]]; then
    grep -Fq "path=/content-length close-notify=complete" "${TLS_HTTP_SERVER_LOG}" ||
        die "TLS HTTP server did not complete close_notify for Content-Length response"
    grep -Fq "path=/chunked close-notify=complete" "${TLS_HTTP_SERVER_LOG}" ||
        die "TLS HTTP server did not complete close_notify for chunked response"
    for path in /header-overflow /bad-content-length /bad-chunk /redirect-http /body-overflow; do
        grep -Fq "path=${path} request=received" "${TLS_HTTP_SERVER_LOG}" ||
            die "TLS HTTP server did not receive expected failure request ${path}"
    done
    grep -Fq "record=tampered" "${TLS_HTTP_SERVER_LOG}" ||
        die "TLS record tamper proxy did not alter an encrypted server record"
    grep -Fq "bad-certificate-verify=sent" "${TLS_BAD_CV_SERVER_LOG}" ||
        die "bad CertificateVerify server did not send the altered signature"
fi

if [[ "${SMOKE_CHECK_SERVICE_LOGS}" == "1" ]]; then
    dd if="${OS_DISK}" of="${DATA_IMAGE}" bs=512 \
        skip="${SMOKE_DATA_START_SECTOR}" count="${SMOKE_DATA_SIZE_SECTORS}" status=none
    debugfs -R 'cat /var/log/services/drivers.log' "${DATA_IMAGE}" \
        > "${DRIVERS_LOG}" 2>/dev/null || die "drivers.service log could not be read"
    debugfs -R 'cat /var/log/services/display.driver.log' "${DATA_IMAGE}" \
        > "${DISPLAY_LOG}" 2>/dev/null || die "display.driver log could not be read"
    debugfs -R 'cat /var/log/services/service-manager.log' "${DATA_IMAGE}" \
        > "${SERVICE_MANAGER_LOG}" 2>/dev/null || die "service-manager.service log could not be read"
    debugfs -R 'cat /var/log/services/network.log' "${DATA_IMAGE}" \
        > "${NETWORK_LOG}" 2>/dev/null || die "network.service log could not be read"
    debugfs -R 'cat /var/log/services/user.log' "${DATA_IMAGE}" \
        > "${USER_LOG}" 2>/dev/null || die "user.service log could not be read"

    if [[ "${DEBUG_QEMU_VIRTIO_GPU:-n}" == "y" ]]; then
        LAST_DISPLAY_BACKEND="$(grep -F "display.driver:" "${DISPLAY_LOG}" |
            grep -E "backend=|using framebuffer fallback" | tail -n 1)"
        [[ "${LAST_DISPLAY_BACKEND}" == *"backend=virtio-gpu"* ]] ||
            die "display.driver did not select the virtio-gpu backend; see ${DISPLAY_LOG}"
        if [[ "${QEMU_GPU_BACKEND}" == "virgl" ]]; then
            grep -Fq "display.driver: virgl capset=" "${DISPLAY_LOG}" ||
                die "display.driver did not negotiate a virgl capset; see ${DISPLAY_LOG}"
        fi
    fi

    "${SCRIPT_DIR}/check-smoke-logs.sh" \
        "${SERIAL_LOG}" "${SERVICE_MANAGER_LOG}" "${DRIVERS_LOG}" "${NETWORK_LOG}" \
        "${NETWORK_CLIENT_SMOKE}" "${ENABLE_XHCI}" "${TLS_HTTP_CLIENT_SMOKE}" \
        "${ACCOUNTS_HTTPS_SMOKE}" "${MPKG_RUNTIME_SMOKE}"
fi

echo "[done] serial log: ${SERIAL_LOG}"
