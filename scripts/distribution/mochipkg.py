#!/usr/bin/env python3
"""mochiOS application package distribution helper.

Reads the shared ``mochios-package.toml`` project description and wires the
existing host tools (``mpack``, ``msign`` and the SDK compiler) into the
build/pack/sign/verify/release pipeline used locally and by CI.

Only the test signing material from ``tools/devkit/fixtures/development`` is
used by default. Production keys are intentionally not part of this tool.

Requires Python 3.11 or newer (``tomllib``).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any, Mapping, Sequence

FORMAT_VERSION = 1
DEFAULT_MIN_OS_VERSION = "0.0.0"
MAX_METADATA_LEN = 1024 * 1024
MAX_PACKAGE_LEN = 256 * 1024 * 1024
MPKG_HEADER_LEN = 32

DEFAULT_CERTIFICATE = "tools/devkit/fixtures/development/developer.cert.b64"
DEFAULT_SIGNING_KEY = "tools/devkit/fixtures/development/developer.key"
DEFAULT_ROOT_PUBLIC_KEY = "tools/devkit/fixtures/development/root.pub"

_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
_RELEASE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_VERSION = re.compile(r"^[A-Za-z0-9._+-]+$")
_PATH_SUFFIXES = (".cert", ".key", ".pub", ".pem", ".b64", ".txt", ".der", ".json")


class DistributionError(RuntimeError):
    """A user-facing failure."""


def repository_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise DistributionError(f"configuration not found: {path}")
    try:
        with path.open("rb") as handle:
            config = tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise DistributionError(f"invalid TOML in {path}: {error}") from error
    if config.get("format") != FORMAT_VERSION:
        raise DistributionError(
            f"{path}: unsupported format {config.get('format')!r} (expected {FORMAT_VERSION})"
        )
    return config


def require_table(config: Mapping[str, Any], name: str) -> dict[str, Any]:
    value = config.get(name)
    if not isinstance(value, dict):
        raise DistributionError(f"configuration is missing [{name}]")
    return value


def require_string(table: Mapping[str, Any], key: str, context: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value:
        raise DistributionError(f"{context}.{key} must be a non-empty string")
    return value


def payload_entries(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    payload = config.get("payload")
    if not isinstance(payload, list) or not payload:
        raise DistributionError("configuration must declare at least one [[payload]]")
    for entry in payload:
        if not isinstance(entry, dict):
            raise DistributionError("each [[payload]] entry must be a table")
    return payload


def declared_requires(entry: Mapping[str, Any], context: str) -> list[str]:
    requires = entry.get("requires", [])
    if requires is None:
        return []
    if not isinstance(requires, list) or not all(
        isinstance(item, str) and item for item in requires
    ):
        raise DistributionError(
            f"{context}.requires must be an array of non-empty strings"
        )
    return requires


def release_repository(config: Mapping[str, Any]) -> str | None:
    release = config.get("release")
    if isinstance(release, dict):
        repository = release.get("repository")
        if isinstance(repository, str) and repository:
            return repository
    return None


def validate_repository(repository: str) -> str:
    if not _REPOSITORY.fullmatch(repository):
        raise DistributionError(
            f"repository must be owner/repository with safe characters: {repository!r}"
        )
    return repository


def validate_release_name(label: str, value: str) -> str:
    if not _RELEASE_NAME.fullmatch(value) or ".." in value:
        raise DistributionError(f"{label} contains unsupported characters: {value!r}")
    return value


def expand(template: str, values: Mapping[str, str], context: str) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise DistributionError(f"{context}: unknown placeholder {{{key}}}")
        return values[key]

    return _PLACEHOLDER.sub(replace, template)


def resolve_tool(
    explicit: str | None, environment: str, default: str, option: str
) -> str:
    candidate = explicit or os.environ.get(environment) or default
    resolved = shutil.which(candidate)
    if resolved is None:
        raise DistributionError(
            f"required command not found: {candidate}; pass {option} or set {environment}"
        )
    return resolved


def run(
    command: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> None:
    printable = " ".join(shlex.quote(str(part)) for part in command)
    try:
        completed = subprocess.run(
            [str(part) for part in command],
            cwd=None if cwd is None else str(cwd),
            env=None if env is None else dict(env),
            check=False,
        )
    except FileNotFoundError as error:
        raise DistributionError(f"command not found: {command[0]}") from error
    if completed.returncode != 0:
        raise DistributionError(
            f"command failed with exit code {completed.returncode}: {printable}"
        )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def atomic_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", dir=target.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def validate_mpkg_entry_path(path: str) -> None:
    if (
        not path
        or path.startswith("/")
        or path.endswith("/")
        or "\\" in path
        or "\x00" in path
        or "//" in path
        or any(segment in {"", ".", ".."} for segment in path.split("/"))
    ):
        raise DistributionError(f"invalid MPKG entry path: {path!r}")
    if path != "manifest.toml" and not path.startswith(("signatures/", "payload/")):
        raise DistributionError(f"MPKG entry is outside the allowed roots: {path}")


def read_mpkg_entries(path: Path) -> dict[str, bytes]:
    try:
        length = path.stat().st_size
    except OSError as error:
        raise DistributionError(f"failed to stat {path}: {error}") from error
    if length > MAX_PACKAGE_LEN:
        raise DistributionError(f"MPKG exceeds the supported size limit: {path}")
    try:
        data = path.read_bytes()
    except OSError as error:
        raise DistributionError(f"failed to read {path}: {error}") from error
    if len(data) < MPKG_HEADER_LEN or data[:4] != b"MPKG":
        raise DistributionError(f"not an MPKG archive: {path}")
    if int.from_bytes(data[4:6], "little") != 1:
        raise DistributionError(f"unsupported MPKG major version: {path}")
    if int.from_bytes(data[6:8], "little") != 0:
        raise DistributionError(f"unsupported MPKG minor version: {path}")
    if int.from_bytes(data[8:10], "little") != MPKG_HEADER_LEN:
        raise DistributionError(f"invalid MPKG header length: {path}")
    if data[10] != 0:
        raise DistributionError(f"compressed MPKG is not supported: {path}")
    if data[11] != 0 or any(data[20:MPKG_HEADER_LEN]):
        raise DistributionError(f"unknown MPKG flags or reserved field: {path}")
    tar_bytes = data[MPKG_HEADER_LEN:]
    if int.from_bytes(data[12:20], "little") != len(tar_bytes):
        raise DistributionError(f"MPKG expanded size does not match its payload: {path}")

    entries: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as archive:
            for member in archive:
                if member.isdir():
                    continue
                if not member.isfile():
                    raise DistributionError(
                        f"MPKG contains an unsupported tar entry type: {member.name}"
                    )
                validate_mpkg_entry_path(member.name)
                if member.name in entries:
                    raise DistributionError(
                        f"MPKG contains a duplicate entry: {member.name}"
                    )
                if member.size > MAX_PACKAGE_LEN:
                    raise DistributionError(
                        f"MPKG entry is too large: {member.name}"
                    )
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise DistributionError(
                        f"failed to read MPKG entry: {member.name}"
                    )
                entries[member.name] = extracted.read()
    except (tarfile.TarError, EOFError) as error:
        raise DistributionError(f"invalid MPKG tar stream in {path}: {error}") from error
    return entries


def read_mpkg_manifest(entries: Mapping[str, bytes]) -> dict[str, Any]:
    data = entries.get("manifest.toml")
    if data is None:
        raise DistributionError("MPKG is missing manifest.toml")
    if len(data) > MAX_METADATA_LEN:
        raise DistributionError("MPKG manifest.toml is too large")
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise DistributionError(f"MPKG manifest.toml is invalid: {error}") from error


def mpkg_certificate(entries: Mapping[str, bytes]) -> bytes | None:
    return entries.get("signatures/developer.cert")


def fixture_certificate() -> bytes:
    path = repository_root() / DEFAULT_CERTIFICATE
    if not path.is_file():
        raise DistributionError(f"test signing fixture not found: {path}")
    try:
        certificate = base64.b64decode(path.read_bytes(), validate=False)
    except ValueError as error:
        raise DistributionError(
            f"test certificate fixture is not valid base64: {path}: {error}"
        ) from error
    if not certificate.startswith(b"MCER"):
        raise DistributionError(f"test certificate fixture is not an MCER certificate: {path}")
    return certificate


def is_test_certificate(certificate: bytes | None) -> bool:
    if certificate is None:
        return False
    if not (repository_root() / DEFAULT_CERTIFICATE).is_file():
        return False
    return certificate == fixture_certificate()


def require_test_identity_allowed(repository: str | None, allow: bool) -> None:
    if allow:
        return
    if repository is not None and repository.endswith("-test"):
        return
    raise DistributionError(
        "the public development test identity may only be used with a "
        f"[release].repository ending in '-test' (got {repository!r}); "
        "pass --allow-test-identity to override"
    )


def default_unix_time() -> int:
    source_date_epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if not source_date_epoch:
        return int(time.time())
    try:
        return int(source_date_epoch)
    except ValueError as error:
        raise DistributionError(
            f"SOURCE_DATE_EPOCH is not an integer: {source_date_epoch}"
        ) from error


def verify_package(
    package: Path,
    root_public_key: Path,
    msign: str | None,
    unix_time: int | None,
) -> None:
    for name, value in [
        ("--package", package),
        ("--root-public-key", root_public_key),
    ]:
        if not value.is_file():
            raise DistributionError(f"{name} is not a file: {value}")
    tool = resolve_tool(msign, "MOCHIOS_MSIGN", "msign", "--msign")
    run(
        [
            tool,
            "package",
            "verify",
            str(package),
            "--root-public-key",
            str(root_public_key),
            "--unix-time",
            str(unix_time if unix_time is not None else default_unix_time()),
        ]
    )


def command_build(args: argparse.Namespace) -> None:
    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    project_dir = config_path.parent
    build = require_table(config, "build")
    source = require_string(build, "source", "build")
    output = require_string(build, "output", "build")
    command = build.get("command")
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) and part for part in command)
    ):
        raise DistributionError("build.command must be a non-empty array of strings")

    sdk_value = args.sdk or os.environ.get("MOCHIOS_SDK")
    if not sdk_value:
        raise DistributionError(
            "build requires --sdk DIR or MOCHIOS_SDK pointing at a mochiOS SDK"
        )
    sdk = Path(sdk_value).resolve()
    if not sdk.is_dir():
        raise DistributionError(f"SDK directory does not exist: {sdk}")

    values = {"source": source, "output": output}
    expanded = [expand(part, values, "build.command") for part in command]

    environment = dict(os.environ)
    environment["MOCHIOS_SDK"] = str(sdk)
    environment["PATH"] = os.pathsep.join(
        [str(sdk / "bin"), str(sdk / "usr/bin"), environment.get("PATH", "")]
    )
    if shutil.which(expanded[0], path=environment["PATH"]) is None:
        raise DistributionError(f"build command not found: {expanded[0]}")

    run(expanded, cwd=project_dir, env=environment)

    built = project_dir / output
    if not built.is_file():
        raise DistributionError(f"build command did not produce {built}")
    if args.output:
        destination_dir = Path(args.output).resolve()
        destination_dir.mkdir(parents=True, exist_ok=True)
        destination = destination_dir / built.name
        shutil.copy2(built, destination)
        print(f"built: {destination}")
    else:
        print(f"built: {built}")


def command_pack(args: argparse.Namespace) -> None:
    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    project_dir = config_path.parent
    entries = payload_entries(config)

    elf = Path(args.elf).resolve()
    if not elf.is_file():
        raise DistributionError(f"--elf is not a file: {elf}")
    sources = {
        (project_dir / require_string(entry, "source", "payload")).resolve()
        for entry in entries
    }
    if elf not in sources:
        raise DistributionError(
            f"--elf is not one of the declared [[payload]].source files: {elf}"
        )

    mpack = resolve_tool(args.mpack, "MOCHIOS_MPACK", "mpack", "--mpack")
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            mpack,
            "project",
            "--config",
            str(config_path),
            "--output",
            str(output),
            "--force",
        ],
        cwd=project_dir,
    )


def command_sign(args: argparse.Namespace) -> None:
    input_path = Path(args.input).resolve()
    certificate = Path(args.certificate).resolve()
    key = Path(args.key).resolve()
    output = Path(args.output).resolve()
    for name, value in [
        ("--input", input_path),
        ("--certificate", certificate),
        ("--key", key),
    ]:
        if not value.is_file():
            raise DistributionError(f"{name} is not a file: {value}")

    try:
        certificate_bytes = certificate.read_bytes()
    except OSError as error:
        raise DistributionError(f"failed to read {certificate}: {error}") from error
    if is_test_certificate(certificate_bytes):
        repository = None
        if args.config:
            repository = release_repository(load_config(Path(args.config).resolve()))
        require_test_identity_allowed(repository, args.allow_test_identity)

    msign = resolve_tool(args.msign, "MOCHIOS_MSIGN", "msign", "--msign")
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        msign,
        "package",
        "sign",
        str(input_path),
        "--certificate",
        str(certificate),
        "--key",
        str(key),
        "--output",
        str(output),
    ]
    if args.unix_time is not None:
        command.extend(["--unix-time", str(args.unix_time)])
    run(command)


def command_verify(args: argparse.Namespace) -> None:
    verify_package(
        Path(args.package).resolve(),
        Path(args.root_public_key).resolve(),
        args.msign,
        args.unix_time,
    )


def command_release(args: argparse.Namespace) -> None:
    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    package = Path(args.package).resolve()
    if not package.is_file():
        raise DistributionError(f"--package is not a file: {package}")

    entries = read_mpkg_entries(package)
    manifest = read_mpkg_manifest(entries)
    manifest_package = require_table(manifest, "package")

    package_table = require_table(config, "package")
    package_id = require_string(package_table, "id", "package")
    name = require_string(package_table, "name", "package")
    version = require_string(package_table, "version", "package")
    architecture = require_string(package_table, "architecture", "package")
    abi = require_string(package_table, "abi", "package")

    expected = {
        "id": package_id,
        "name": name,
        "version": version,
        "architecture": architecture,
        "abi": abi,
    }
    for key, expected_value in expected.items():
        actual_value = manifest_package.get(key)
        if actual_value != expected_value:
            raise DistributionError(
                f"MPKG manifest package.{key} does not match the configuration: "
                f"{actual_value!r} != {expected_value!r}"
            )

    release = config.get("release", {})
    if not isinstance(release, dict):
        raise DistributionError("[release] must be a table")
    values = {
        "id": package_id,
        "name": name,
        "version": version,
        "architecture": architecture,
        "abi": abi,
    }
    asset_template = release.get("asset", "{id}-{version}-{architecture}.mpkg")
    tag_template = release.get("tag", "v{version}")
    if not isinstance(asset_template, str) or not isinstance(tag_template, str):
        raise DistributionError("release.asset and release.tag must be strings")
    asset = validate_release_name("release.asset", expand(asset_template, values, "release.asset"))
    tag = validate_release_name("release.tag", expand(tag_template, values, "release.tag"))
    expected_tag = f"v{version}"
    if tag != expected_tag and not args.allow_custom_tag:
        raise DistributionError(
            f"release.tag {tag!r} is not the default v<version> ({expected_tag!r}); "
            "pkg constructs asset URLs for v<version>, pass --allow-custom-tag to opt in"
        )

    repository = args.repository or release_repository(config)
    if repository is not None:
        validate_repository(repository)

    certificate = mpkg_certificate(entries)
    test_identity = is_test_certificate(certificate)
    if test_identity:
        require_test_identity_allowed(repository, args.allow_test_identity)

    if args.root_public_key:
        verify_package(package, Path(args.root_public_key).resolve(), args.msign, args.unix_time)

    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / asset
    checksum_path = output / f"{asset}.sha256"
    release_json = output / "release.json"

    outputs = (target, checksum_path, release_json)
    backups = {
        path: (path.read_bytes() if path.is_file() else None) for path in outputs
    }
    try:
        if not (target.is_file() and package.samefile(target)):
            atomic_copy(package, target)

        digest = sha256_file(target)
        size = target.stat().st_size
        atomic_write(checksum_path, f"{digest}  {asset}\n".encode("utf-8"))

        required = set()
        binaries = manifest.get("binary", [])
        if binaries is None:
            binaries = []
        if not isinstance(binaries, list):
            raise DistributionError("MPKG manifest [[binary]] must be an array")
        for index, binary in enumerate(binaries, start=1):
            if not isinstance(binary, dict):
                raise DistributionError(
                    f"MPKG manifest [[binary]] #{index} must be a table"
                )
            required.update(
                declared_requires(binary, f"MPKG manifest [[binary]] #{index}")
            )
        requires = sorted(required)

        min_os_version = resolve_min_os_version(args.min_os_version, release)
        metadata: dict[str, Any] = {
            "format": FORMAT_VERSION,
            "package_id": package_id,
            "name": name,
            "version": version,
            "architecture": architecture,
            "abi": abi,
            "sha256": digest,
            "size": size,
            "tag": tag,
            "asset": asset,
            "requires": requires,
            "min_os_version": min_os_version,
            "test_identity": test_identity,
        }
        if repository is not None:
            metadata["repository"] = repository
        base_url = args.base_url or (
            f"https://github.com/{repository}/releases/download"
            if repository is not None
            else None
        )
        if base_url:
            base = base_url.rstrip("/")
            metadata["download_url"] = f"{base}/{tag}/{asset}"
            metadata["checksum_url"] = f"{base}/{tag}/{asset}.sha256"

        atomic_write(
            release_json,
            (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        )
    except BaseException:
        for path, previous in backups.items():
            try:
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write(path, previous)
            except OSError as restore_error:
                print(
                    f"mochipkg: warning: failed to restore {path}: {restore_error}",
                    file=sys.stderr,
                )
        raise
    print(f"release asset: {target}")
    print(f"release checksum: {checksum_path}")
    print(f"release metadata: {release_json}")


def resolve_min_os_version(explicit: str | None, release: Mapping[str, Any]) -> str:
    if explicit:
        value = explicit
    elif isinstance(release.get("min_os_version"), str):
        value = release["min_os_version"]
    else:
        value = DEFAULT_MIN_OS_VERSION
    if not value or not _VERSION.fullmatch(value) or ".." in value:
        raise DistributionError(f"min_os_version is invalid: {value!r}")
    return value


def _looks_like_path(value: str) -> bool:
    if "\n" in value or "\r" in value:
        return False
    if value.startswith(("/", "./", "../", "~")) or re.match(
        r"^[A-Za-z]:[\\/]", value
    ):
        return True
    if value.lower().endswith(_PATH_SUFFIXES):
        return True
    return "=" not in value and ("/" in value or "\\" in value)


def _materialize(
    value: str | None,
    destination: Path,
    fixture: Path,
    *,
    decode_base64: bool,
) -> Path:
    if value:
        source = Path(value)
        if source.is_file():
            data = source.read_bytes()
        elif _looks_like_path(value):
            raise DistributionError(f"test material file does not exist: {value}")
        else:
            data = value.encode("utf-8")
    else:
        if not fixture.is_file():
            raise DistributionError(f"test signing fixture not found: {fixture}")
        data = fixture.read_bytes()
    if decode_base64:
        if not data.startswith(b"MCER"):
            try:
                decoded = base64.b64decode(data, validate=False)
            except ValueError as error:
                raise DistributionError(
                    f"test certificate is not valid base64: {error}"
                ) from error
            if not decoded.startswith(b"MCER"):
                raise DistributionError(
                    "test certificate is neither MCER nor base64-encoded MCER"
                )
            data = decoded
    destination.write_bytes(data)
    return destination


def resolve_test_material(directory: Path) -> tuple[Path, Path, Path]:
    """Materialize the test certificate, signing key and Root public key.

    ``MOCHIOS_TEST_*`` values may be an existing file path or the literal
    file contents; the committed development fixture is used otherwise.
    """

    directory.mkdir(parents=True, exist_ok=True)
    root = repository_root()
    certificate = _materialize(
        os.environ.get("MOCHIOS_TEST_CERTIFICATE"),
        directory / "developer.cert",
        root / DEFAULT_CERTIFICATE,
        decode_base64=True,
    )
    signing_key = _materialize(
        os.environ.get("MOCHIOS_TEST_SIGNING_KEY"),
        directory / "developer.key",
        root / DEFAULT_SIGNING_KEY,
        decode_base64=False,
    )
    root_public_key = _materialize(
        os.environ.get("MOCHIOS_TEST_ROOT_PUBLIC_KEY"),
        directory / "root.pub",
        root / DEFAULT_ROOT_PUBLIC_KEY,
        decode_base64=False,
    )
    signing_key.chmod(0o600)
    return certificate, signing_key, root_public_key


def command_materialize_test_identity(args: argparse.Namespace) -> None:
    directory = Path(args.output).resolve()
    certificate, signing_key, root_public_key = resolve_test_material(directory)
    assignments = [
        f"MOCHIOS_TEST_CERTIFICATE={certificate}",
        f"MOCHIOS_TEST_SIGNING_KEY={signing_key}",
        f"MOCHIOS_TEST_ROOT_PUBLIC_KEY={root_public_key}",
    ]
    for assignment in assignments:
        print(assignment)
    if args.github_env:
        with Path(args.github_env).open(
            "a", encoding="utf-8", newline="\n"
        ) as handle:
            for assignment in assignments:
                handle.write(assignment + "\n")


def command_all(args: argparse.Namespace) -> None:
    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    project_dir = config_path.parent
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)

    work_dir = output / ".mochipkg-work"
    work_dir.mkdir(parents=True, exist_ok=True)
    unsigned = work_dir / "unsigned.mpkg"
    signed = work_dir / "signed.mpkg"
    try:
        command_build(
            argparse.Namespace(config=config_path, sdk=args.sdk, output=None)
        )
        build = require_table(config, "build")
        elf = project_dir / require_string(build, "output", "build")

        command_pack(
            argparse.Namespace(
                config=config_path,
                elf=str(elf),
                output=str(unsigned),
                mpack=args.mpack,
            )
        )

        with tempfile.TemporaryDirectory(prefix="mochipkg-signing-") as material_dir:
            certificate, signing_key, root_public_key = resolve_test_material(
                Path(material_dir)
            )
            command_sign(
                argparse.Namespace(
                    input=unsigned,
                    certificate=certificate,
                    key=signing_key,
                    output=signed,
                    msign=args.msign,
                    unix_time=args.unix_time,
                    config=config_path,
                    allow_test_identity=False,
                )
            )
            command_verify(
                argparse.Namespace(
                    package=signed,
                    root_public_key=root_public_key,
                    msign=args.msign,
                    unix_time=args.unix_time,
                )
            )

        command_release(
            argparse.Namespace(
                config=config_path,
                package=signed,
                output=output,
                base_url=args.base_url,
                repository=args.repository,
                allow_test_identity=False,
                min_os_version=args.min_os_version,
                root_public_key=None,
                unix_time=None,
                msign=None,
                allow_custom_tag=args.allow_custom_tag,
            )
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mochipkg.py",
        description="Build, package, sign, verify and release mochiOS applications.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    build = subcommands.add_parser("build", help="run [build].command in an SDK environment")
    build.add_argument("--config", type=Path, required=True)
    build.add_argument("--sdk", type=Path)
    build.add_argument("--output", type=Path)
    build.set_defaults(handler=command_build)

    pack = subcommands.add_parser("pack", help="create an unsigned MPKG with mpack")
    pack.add_argument("--config", type=Path, required=True)
    pack.add_argument("--elf", type=Path, required=True)
    pack.add_argument("--output", type=Path, required=True)
    pack.add_argument("--mpack")
    pack.set_defaults(handler=command_pack)

    sign = subcommands.add_parser("sign", help="sign an MPKG with msign")
    sign.add_argument("--input", type=Path, required=True)
    sign.add_argument("--certificate", type=Path, required=True)
    sign.add_argument("--key", type=Path, required=True)
    sign.add_argument("--output", type=Path, required=True)
    sign.add_argument("--msign")
    sign.add_argument("--config", type=Path, help="project configuration for test-identity checks")
    sign.add_argument("--allow-test-identity", action="store_true")
    sign.add_argument("--unix-time", type=int)
    sign.set_defaults(handler=command_sign)

    verify = subcommands.add_parser("verify", help="verify a signed MPKG with msign")
    verify.add_argument("--package", type=Path, required=True)
    verify.add_argument("--root-public-key", type=Path, required=True)
    verify.add_argument("--msign")
    verify.add_argument("--unix-time", type=int)
    verify.set_defaults(handler=command_verify)

    release = subcommands.add_parser("release", help="write the release asset set")
    release.add_argument("--config", type=Path, required=True)
    release.add_argument("--package", type=Path, required=True)
    release.add_argument("--output", type=Path, required=True)
    release.add_argument("--base-url")
    release.add_argument("--repository", help="distribution repository (owner/repository)")
    release.add_argument("--allow-test-identity", action="store_true")
    release.add_argument("--min-os-version")
    release.add_argument("--allow-custom-tag", action="store_true")
    release.add_argument("--root-public-key")
    release.add_argument("--unix-time", type=int)
    release.add_argument("--msign")
    release.set_defaults(handler=command_release)

    materialize = subcommands.add_parser(
        "materialize-test-identity",
        help="write the test certificate, key and Root public key to files",
    )
    materialize.add_argument("--output", type=Path, required=True)
    materialize.add_argument("--github-env", type=Path)
    materialize.set_defaults(handler=command_materialize_test_identity)

    all_command = subcommands.add_parser("all", help="build, pack, sign, verify and release")
    all_command.add_argument("--config", type=Path, required=True)
    all_command.add_argument("--output", type=Path, required=True)
    all_command.add_argument("--sdk", type=Path)
    all_command.add_argument("--mpack")
    all_command.add_argument("--msign")
    all_command.add_argument("--unix-time", type=int)
    all_command.add_argument("--base-url")
    all_command.add_argument("--repository")
    all_command.add_argument("--min-os-version")
    all_command.add_argument("--allow-custom-tag", action="store_true")
    all_command.set_defaults(handler=command_all)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except DistributionError as error:
        print(f"mochipkg: error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
