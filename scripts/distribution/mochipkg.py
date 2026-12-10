#!/usr/bin/env python3
"""mochiOS application package distribution helper.

Reads the shared ``mochios-package.toml`` project description and wires the
existing host tools (``mpack``, ``msign`` and the SDK compiler) into the
build/pack/sign/verify/release pipeline used locally and by CI.

Only the test signing material from ``tools/devkit/fixtures/development`` is
used by default. Production keys are intentionally not part of this tool.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any, Mapping, Sequence

FORMAT_VERSION = 1

DEFAULT_CERTIFICATE = "tools/devkit/fixtures/development/developer.cert.b64"
DEFAULT_SIGNING_KEY = "tools/devkit/fixtures/development/developer.key"
DEFAULT_ROOT_PUBLIC_KEY = "tools/devkit/fixtures/development/root.pub"

_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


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


def payload_capabilities(entry: Mapping[str, Any]) -> list[str]:
    requires = entry.get("requires", [])
    if requires is None:
        return []
    if not isinstance(requires, list) or not all(
        isinstance(item, str) and item for item in requires
    ):
        raise DistributionError("payload.requires must be an array of non-empty strings")
    return requires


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


def require_mpkg(path: Path, option: str) -> None:
    try:
        with path.open("rb") as handle:
            header = handle.read(12)
    except OSError as error:
        raise DistributionError(f"failed to read {option}: {path}: {error}") from error
    if len(header) < 12 or header[:4] != b"MPKG":
        raise DistributionError(f"{option} is not an MPKG archive: {path}")
    if header[4:6] != b"\x01\x00" or header[8:10] != b"\x20\x00":
        raise DistributionError(f"{option} is not an MPKG v1 archive: {path}")


def command_build(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    project_dir = args.config.resolve().parent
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
        destination_dir = Path(args.output)
        destination_dir.mkdir(parents=True, exist_ok=True)
        destination = destination_dir / built.name
        shutil.copy2(built, destination)
        print(f"built: {destination}")
    else:
        print(f"built: {built}")


def command_pack(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    project_dir = args.config.resolve().parent
    entries = payload_entries(config)

    elf = Path(args.elf)
    if not elf.is_file():
        raise DistributionError(f"--elf is not a file: {elf}")
    resolved_elf = elf.resolve()
    sources = {
        (project_dir / require_string(entry, "source", "payload")).resolve()
        for entry in entries
    }
    if resolved_elf not in sources:
        raise DistributionError(
            f"--elf is not one of the declared [[payload]].source files: {elf}"
        )

    mpack = resolve_tool(args.mpack, "MOCHIOS_MPACK", "mpack", "--mpack")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            mpack,
            "project",
            "--config",
            str(args.config),
            "--output",
            str(output),
            "--force",
        ],
        cwd=project_dir,
    )


def command_sign(args: argparse.Namespace) -> None:
    for name, value in [
        ("--input", args.input),
        ("--certificate", args.certificate),
        ("--key", args.key),
    ]:
        if not Path(value).is_file():
            raise DistributionError(f"{name} is not a file: {value}")
    msign = resolve_tool(args.msign, "MOCHIOS_MSIGN", "msign", "--msign")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        msign,
        "package",
        "sign",
        str(args.input),
        "--certificate",
        str(args.certificate),
        "--key",
        str(args.key),
        "--output",
        str(output),
    ]
    if args.unix_time is not None:
        command.extend(["--unix-time", str(args.unix_time)])
    run(command)


def command_verify(args: argparse.Namespace) -> None:
    for name, value in [
        ("--package", args.package),
        ("--root-public-key", args.root_public_key),
    ]:
        if not Path(value).is_file():
            raise DistributionError(f"{name} is not a file: {value}")
    msign = resolve_tool(args.msign, "MOCHIOS_MSIGN", "msign", "--msign")
    unix_time = args.unix_time
    if unix_time is None:
        source_date_epoch = os.environ.get("SOURCE_DATE_EPOCH")
        if source_date_epoch:
            try:
                unix_time = int(source_date_epoch)
            except ValueError as error:
                raise DistributionError(
                    f"SOURCE_DATE_EPOCH is not an integer: {source_date_epoch}"
                ) from error
        else:
            unix_time = int(time.time())
    run(
        [
            msign,
            "package",
            "verify",
            str(args.package),
            "--root-public-key",
            str(args.root_public_key),
            "--unix-time",
            str(unix_time),
        ]
    )


def command_release(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    package = Path(args.package)
    if not package.is_file():
        raise DistributionError(f"--package is not a file: {package}")
    require_mpkg(package, "--package")

    package_table = require_table(config, "package")
    package_id = require_string(package_table, "id", "package")
    name = require_string(package_table, "name", "package")
    version = require_string(package_table, "version", "package")
    architecture = require_string(package_table, "architecture", "package")
    abi = require_string(package_table, "abi", "package")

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
    asset = expand(asset_template, values, "release.asset")
    tag = expand(tag_template, values, "release.tag")
    if (
        not asset
        or "/" in asset
        or "\\" in asset
        or asset in {".", ".."}
        or not tag
        or "/" in tag
        or "\\" in tag
    ):
        raise DistributionError(f"invalid release asset or tag: {asset!r}, {tag!r}")

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    target = output / asset
    if package.resolve() != target.resolve():
        shutil.copyfile(package, target)

    digest = sha256_file(target)
    size = target.stat().st_size
    checksum_path = output / f"{asset}.sha256"
    checksum_path.write_text(
        f"{digest}  {asset}\n", encoding="utf-8", newline="\n"
    )

    requires = sorted(
        {
            capability
            for entry in payload_entries(config)
            if entry.get("binary") is True
            for capability in payload_capabilities(entry)
        }
    )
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
        "min_os_version": os.environ.get("MOCHIOS_MIN_OS_VERSION", "0.0.0"),
    }
    if isinstance(release.get("repository"), str) and release["repository"]:
        metadata["repository"] = release["repository"]
    if args.base_url:
        base_url = args.base_url.rstrip("/")
        metadata["download_url"] = f"{base_url}/{tag}/{asset}"
        metadata["checksum_url"] = f"{base_url}/{tag}/{asset}.sha256"

    release_json = output / "release.json"
    release_json.write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"release asset: {target}")
    print(f"release checksum: {checksum_path}")
    print(f"release metadata: {release_json}")


def _materialize(
    value: str | None,
    destination: Path,
    fixture: Path,
    *,
    decode_base64: bool,
) -> Path:
    if value:
        source = Path(value)
        data = source.read_bytes() if source.is_file() else value.encode("utf-8")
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
    return certificate, signing_key, root_public_key


def command_all(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    project_dir = args.config.resolve().parent
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    build_args = argparse.Namespace(config=args.config, sdk=args.sdk, output=None)
    command_build(build_args)
    build = require_table(config, "build")
    elf = project_dir / require_string(build, "output", "build")

    unsigned = output / "unsigned.mpkg"
    signed = output / "signed.mpkg"
    command_pack(
        argparse.Namespace(
            config=args.config,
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
            config=args.config,
            package=signed,
            output=output,
            base_url=args.base_url,
        )
    )
    unsigned.unlink(missing_ok=True)
    signed.unlink(missing_ok=True)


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
    release.set_defaults(handler=command_release)

    all_command = subcommands.add_parser("all", help="build, pack, sign, verify and release")
    all_command.add_argument("--config", type=Path, required=True)
    all_command.add_argument("--output", type=Path, required=True)
    all_command.add_argument("--sdk", type=Path)
    all_command.add_argument("--mpack")
    all_command.add_argument("--msign")
    all_command.add_argument("--unix-time", type=int)
    all_command.add_argument("--base-url")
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
