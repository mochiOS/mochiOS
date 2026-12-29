#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
cargo test --offline --manifest-path core/Cargo.toml -p mnu-abi -p plugkit -p plugkit-sys
cargo test --offline --manifest-path cexts/Cargo.toml -p cext -p cext-cli --features cext/host-test
cargo test --offline --manifest-path user/Cargo.toml -p mochios-package-manifest
cargo test --offline --manifest-path services/Cargo.toml --no-fail-fast \
    -p drivers --test driver_policy -p filesystem-service --test boot_data \
    -p posix-service --test domain_transfer --test bootstrap_launch_kind \
    --test bootstrap_read --test bootstrap_transport_native --test capability_native_bootstrap \
    --test core_native_bootstrap --test driver_posix_bootstrap --test handle_storage_native \
    --test handle_inheritance --test inherited_export_native --test boot_logger_native \
    --test boot_platform_data --test boot_query_native_errors --test boot_extensions \
    --test manifest_schema --test spawn_preparation_native --test boot_module_selection \
    --test kernel_boot_selection --test driver_manifest_policy --test storage_native_errors \
    --test capability_storage_native --test native_system_read_abi --test initfs_native_providers \
    --test provider_ipc_admission_native --test boot_storage --test driver_native_launch \
    --test partition_transfer --test ipc_message_resource_release --test ipc_reply_admission_native \
    --test kernel_ipc_call_native --test ipc_endpoint_resolution_native --test ipc_endpoint_queue \
    --test ipc_receive_admission_native --test ipc_page_transfer_retirement --test ipc_send_admission_native \
    --test ipc_send_retry_native --test provider_shared_native --test capability_transfer_native \
    --test process_create_admission_native --test process_inspection_native_errors \
    --test kernel_filesystem_cext_retirement
cargo test --offline --manifest-path services/Cargo.toml --lib \
    -p mochios-boot-storage -p drivers -p update -p filesystem-service -p service-manager
cargo test --offline --manifest-path user/Cargo.toml -p mochi-user-platform --no-default-features --features std --lib
cargo test --offline --manifest-path boot/crates/boot-selection/Cargo.toml --lib
MOCHIOS_TEST_MANIFEST_ROOT="${MOCHIOS_TEST_MANIFEST_ROOT:-$PWD/out/build/os/image/rootfs/system/packages}" \
    cargo test --offline --manifest-path services/Cargo.toml -p posix-service \
    --test manifest_schema --test bootstrap_read -- --ignored --nocapture
