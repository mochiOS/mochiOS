#!/usr/bin/env python3
"""Build and sign the development-tools MPKG from already-built inputs.

The System image no longer contains the native development tools. This script
stages the supplied SDK/tool files under ``/libraries/mochios-sdk``, generates
``mochios-package.toml``, and runs the host ``mpack`` and ``msign`` tools.

Signing material is never embedded in the package. The certificate and key
must be supplied explicitly or through ``MOCHIOS_TEST_CERTIFICATE`` /
``MOCHIOS_TEST_SIGNING_KEY``; the test harness injects the test-only identity.
"""
import argparse
import base64
import binascii
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


PACKAGE_ID = "org.mochios.development-tools"
ARCHITECTURE = "x86_64"
STAGER = Path(__file__).resolve().with_name("stage-development-tools.py")


def load_stager():
    spec = importlib.util.spec_from_file_location("development_stager", STAGER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(command: list) -> None:
    print("+ " + " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True)


def certificate_bytes(path: Path) -> bytes:
    """Accept a raw MCER certificate or the committed base64 fixture."""
    data = path.read_bytes()
    if data.startswith(b"MCER"):
        return data
    try:
        decoded = base64.b64decode(b"".join(data.split()), validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError(f"certificate is neither MCER nor base64: {path}: {error}") from error
    if not decoded.startswith(b"MCER"):
        raise ValueError(f"certificate is not a Developer Certificate: {path}")
    return decoded


def signing_inputs(certificate: str | None, key: str | None) -> tuple[Path, Path]:
    certificate = certificate or os.environ.get("MOCHIOS_TEST_CERTIFICATE")
    key = key or os.environ.get("MOCHIOS_TEST_SIGNING_KEY")
    if not certificate or not key:
        raise ValueError(
            "signing identity is required: pass --certificate/--key or set "
            "MOCHIOS_TEST_CERTIFICATE/MOCHIOS_TEST_SIGNING_KEY (test-only)"
        )
    certificate_path = Path(certificate)
    key_path = Path(key)
    if not certificate_path.is_file():
        raise ValueError(f"certificate is not a file: {certificate_path}")
    if not key_path.is_file():
        raise ValueError(f"signing key is not a file: {key_path}")
    return certificate_path, key_path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--sdk", type=Path, help="Override the native MDP SDK binding")
    parser.add_argument("--llvm", required=True, type=Path)
    parser.add_argument("--rust-tools", required=True, type=Path)
    parser.add_argument("--samples", required=True, type=Path)
    parser.add_argument("--mpack", required=True, type=Path)
    parser.add_argument("--msign", required=True, type=Path)
    parser.add_argument("--certificate")
    parser.add_argument("--key")
    parser.add_argument("--root-public-key", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--unix-time", type=int)
    parser.add_argument("--force", action="store_true")
    options = parser.parse_args()

    if options.sdk is None:
        bindings = options.root / "out/cache/mdp/native-bindings.json"
        sdk = json.loads(bindings.read_text(encoding="utf-8")).get("RUST_SDK")
        if not isinstance(sdk, str) or not Path(sdk).is_absolute():
            raise ValueError(f"invalid RUST_SDK in {bindings}")
        options.sdk = Path(sdk)

    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    asset_name = f"{PACKAGE_ID}-{options.version}-{ARCHITECTURE}.mpkg"
    target = output / asset_name
    if target.exists() and not options.force:
        raise ValueError(f"output already exists (use --force): {target}")

    mpack = options.mpack.resolve()
    msign = options.msign.resolve()
    for name, path in (("mpack", mpack), ("msign", msign)):
        if not path.is_file():
            raise ValueError(f"{name} is not a file: {path}")

    certificate_source, key = signing_inputs(options.certificate, options.key)
    stager = load_stager()

    with tempfile.TemporaryDirectory(
        prefix=".development-tools-package-", dir=output
    ) as temporary:
        work = Path(temporary)
        project = work / "project"
        stager.stage_package(
            project, options.sdk, options.llvm, options.rust_tools,
            options.samples, version=options.version,
        )
        certificate = work / "developer.cert"
        certificate.write_bytes(certificate_bytes(certificate_source))
        certificate.chmod(0o644)

        unsigned = work / "unsigned.mpkg"
        run([
            mpack, "project", "--config", project / "mochios-package.toml",
            "--output", unsigned, "--force",
        ])
        signed = work / asset_name
        sign = [
            msign, "package", "sign", unsigned,
            "--certificate", certificate, "--key", key, "--output", signed,
        ]
        timestamp = int(time.time()) if options.unix_time is None else options.unix_time
        sign.extend(["--unix-time", str(timestamp)])
        run(sign)
        if options.root_public_key is not None:
            verify = [
                msign, "package", "verify", signed,
                "--root-public-key", options.root_public_key.resolve(),
            ]
            verify.extend(["--unix-time", str(timestamp)])
            run(verify)

        digest = sha256_file(signed)
        os.replace(signed, target)
        checksum = output / (asset_name + ".sha256")
        checksum.write_bytes(f"{digest}  {asset_name}\n".encode("utf-8"))
        checksum.chmod(0o644)

    print(f"package: {target}")
    print(f"sha256: {checksum}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"development tools package: {error}")
