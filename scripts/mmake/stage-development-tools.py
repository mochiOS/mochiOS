#!/usr/bin/env python3
"""Install supplied native tools and SDK inputs; never build or regenerate them.

Two layouts are supported:

* the legacy System-image layout under ``system/developer`` (kept for the
  existing image staging tests), and
* the distribution layout under ``libraries/mochios-sdk`` used by the
  ``org.mochios.development-tools`` MPKG.

The package stager never includes a signing identity: test certificates and
private keys are injected by the test harness, not shipped in the package.
"""
import argparse
import base64
import binascii
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import tomllib


TOOLS = ("clang", "ld.lld", "ld", "msign")
SAMPLE_DIRECTORY = Path("samples")
IDENTITY_DIRECTORY = Path("test-identity")
PACKAGE_PREFIX = Path("libraries/mochios-sdk")
PACKAGE_SOURCE = Path("sdk")
PACKAGE_ID = "org.mochios.development-tools"
PACKAGE_NAME = "development-tools"
PACKAGE_VERSION_PATTERN = re.compile(r"[A-Za-z0-9._+-]+")
# Capabilities actually needed by each executable. The union is the set that
# was verified for the native compiler pipeline from msh; entries are split by
# role so no tool receives authority it does not use. clang and ld spawn
# child tools and need RandomFill for the child startup vector. clang,
# ld.lld and msign use randomness directly. File I/O goes through POSIX.
# ipc.server is deliberately absent: none of these tools serves an endpoint.
TOOL_CAPABILITIES = {
    "clang": (
        "fs.read.all", "fs.write.tmp", "fs.write.user", "ipc.client",
        "process.spawn", "system.random.read",
    ),
    "ld.lld": (
        "fs.read.all", "fs.write.tmp", "fs.write.user", "ipc.client",
        # LLVM uses arc4random when creating temporary output files.
        "system.random.read",
    ),
    "ld": (
        "fs.read.all", "fs.write.tmp", "fs.write.user", "ipc.client",
        "process.spawn", "system.random.read",
    ),
    "msign": (
        "fs.read.all", "fs.write.tmp", "fs.write.user", "ipc.client",
        "system.random.read",
    ),
}
TEST_IDENTITY_README = """\
# Development test identity

This is the public development signing fixture from
`tools/devkit/fixtures/development`. It provides no production identity or
security boundary. Never configure a production image to trust `root.pub`.

- `developer.cert`: canonical Developer Certificate (raw bytes)
- `developer.key`: matching Ed25519 private key
- `root.pub`: development Root public key, for local verification only
- `issuer.pub`: development DeveloperCA Issuer public key, accepted by
  `msign package verify --root-public-key` for locally signed test packages

Import the identity into a private signing store, then sign an unsigned MPKG:

    msign identity import test-dev \\
      --certificate /system/developer/test-identity/developer.cert \\
      --key /system/developer/test-identity/developer.key
    msign package sign-auto /tmp/Example.mpkg --identity test-dev

`msign identity import` verifies that the private key matches the certificate.
The fixture keys are public test material, not production trust roots.
"""
# Explicit requirements of the native compiler pipeline verified from msh.
# This package has its own identity; no trusted shell/prompt role is assigned.
CAPABILITIES = (
    "fs.read.all", "fs.write.tmp", "fs.write.user", "ipc.client",
    "ipc.server", "process.spawn", "system.random.read",
)
SDK_FILES = (
    "lib/crt0.o", "lib/linker.ld", "lib/libmochi_user_newlib_runtime.a",
    "sysroot/lib/libc.a", "sysroot/lib/libm.a",
)


def required(path: Path) -> Path:
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"required development input is missing or empty: {path}")
    return path


def executable_layout(path: Path):
    """Read the entry point and program headers of a native SDK tool."""
    required(path)
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:7] != b"\x7fELF\x02\x01\x01":
            raise ValueError(f"expected a native ELF64 executable: {path}")
        kind, machine = struct.unpack_from("<HH", header, 16)
        offset = struct.unpack_from("<Q", header, 32)[0]
        stride, count = struct.unpack_from("<HH", header, 54)
        if kind != 2 or machine != 62 or stride < 56 or not 0 < count <= 4096:
            raise ValueError(f"expected a static x86_64 executable: {path}")
        if offset + stride * count > path.stat().st_size:
            raise ValueError(f"truncated ELF program headers: {path}")
        segments = []
        for index in range(count):
            stream.seek(offset + index * stride)
            segment = struct.unpack("<IIQQQQQQ", stream.read(56))
            if segment[0] == 3:
                raise ValueError(f"native tool must not require an ELF interpreter: {path}")
            segments.append(segment)
        if not any(segment[0] == 1 for segment in segments):
            raise ValueError(f"native tool has no loadable segment: {path}")
        return struct.unpack_from("<Q", header, 24)[0], segments


def executable(path: Path) -> Path:
    executable_layout(path)
    return path


def headers(source: Path, destination: Path) -> dict[Path, Path]:
    if not source.is_dir():
        raise ValueError(f"required development header directory is missing: {source}")
    result = {}
    base = source.resolve()
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            if path.is_dir() or not path.resolve().is_relative_to(base):
                raise ValueError(f"header link escapes its input tree or names a directory: {path}")
        if path.is_file():
            result[destination / path.relative_to(source)] = path
        elif not path.is_dir():
            raise ValueError(f"unsupported development header: {path}")
    if not result:
        raise ValueError(f"development header directory is empty: {source}")
    return result


def tree_files(source: Path, destination: Path, kind: str) -> dict[Path, Path]:
    """Collect a checked-in sample tree without following links."""
    if not source.is_dir():
        raise ValueError(f"required {kind} directory is missing: {source}")
    result = {}
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"{kind} input must not be a symbolic link: {path}")
        if path.is_file():
            result[destination / path.relative_to(source)] = path
        elif not path.is_dir():
            raise ValueError(f"unsupported {kind} input: {path}")
    if not result:
        raise ValueError(f"{kind} directory is empty: {source}")
    return result


def decoded_base64(path: Path, description: str) -> bytes:
    encoded = "".join(required(path).read_text(encoding="ascii").split())
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError(f"{description} is not valid base64: {error}") from error


def test_identity_files(source: Path) -> dict[Path, Path | bytes]:
    """Stage the public development identity for in-guest signing tests."""
    if not source.is_dir():
        raise ValueError(f"required test identity directory is missing: {source}")
    certificate = decoded_base64(source / "developer.cert.b64", "test identity certificate")
    key = decoded_base64(source / "developer.key", "test identity key")
    if len(key) != 32:
        raise ValueError("test identity key must contain 32 bytes")
    if len(certificate) < 144 + 64 or certificate[:4] != b"MCER":
        raise ValueError("test identity certificate is not a Developer Certificate v1")
    version, header_length, total_length = struct.unpack_from("<HHI", certificate, 4)
    if version != 1 or header_length != 144 or total_length != len(certificate):
        raise ValueError("test identity certificate has an inconsistent header")
    return {
        IDENTITY_DIRECTORY / "developer.cert": certificate,
        IDENTITY_DIRECTORY / "developer.key": required(source / "developer.key"),
        IDENTITY_DIRECTORY / "root.pub": required(source / "root.pub"),
        IDENTITY_DIRECTORY / "issuer.pub": required(source / "issuer.pub"),
        IDENTITY_DIRECTORY / "readme.md": TEST_IDENTITY_README.encode(),
    }


def staged_mode(relative: Path) -> int:
    """Private keys stay owner-only; command and script entry points stay executable."""
    if relative.suffix == ".key":
        return 0o600
    if relative.parent == Path("bin") or relative.suffix == ".sh":
        return 0o755
    return 0o644


def sdk_inputs(sdk: Path, llvm: Path, rust_tools: Path) -> dict[Path, Path]:
    """Collect the supplied SDK and tool files, relative to the SDK root."""
    manifest = sdk / "manifest.toml"
    metadata = tomllib.loads(manifest.read_text()) if manifest.exists() else {}
    if metadata.get("architecture", "x86_64") != "x86_64":
        raise ValueError("native development SDK architecture must be x86_64")
    runtime = metadata.get("compiler_runtime", "libgcc")
    runtimes = {
        "libgcc": "lib/libgcc.a",
        "compiler-rt": "lib/libclang_rt.builtins-x86_64.a",
    }
    if not isinstance(runtime, str) or runtime not in runtimes:
        raise ValueError(f"unsupported SDK compiler_runtime: {runtime}")
    inputs = {Path(name): required(sdk / name) for name in (*SDK_FILES, runtimes[runtime])}
    if manifest.exists():
        inputs[Path("manifest.toml")] = required(manifest)
    inputs.update(headers(sdk / "sysroot/include", Path("sysroot/include")))
    inputs.update(headers(llvm / "lib/clang/18/include", Path("lib/clang/18/include")))
    for name, source in {
        "clang": llvm / "bin/clang-18", "ld.lld": llvm / "bin/lld",
        "ld": rust_tools / "ld", "msign": rust_tools / "msign",
    }.items():
        inputs[Path("bin") / name] = executable(source)
    return inputs


def verify_stripped_tool(source: Path, target: Path) -> None:
    entry, original = executable_layout(source)
    new_entry, stripped = executable_layout(target)
    if new_entry != entry or len(original) != len(stripped):
        raise ValueError(f"strip changed executable layout: {target}")

    with source.open("rb") as before, target.open("rb") as after:
        for old, new in zip(original, stripped):
            kind, flags, offset, address, physical, size, memory, align = old
            if (kind, flags, address, physical, memory, align) != (
                    new[0], new[1], new[3], new[4], new[6], new[7]):
                raise ValueError(f"strip changed segment layout: {target}")
            if kind not in (1, 7):  # PT_LOAD and PT_TLS
                continue
            # objcopy may replace trailing file zeros with implicit BSS.
            # Compare initialized bytes in bounded chunks, never allocating BSS.
            if max(size, new[5]) > memory:
                raise ValueError(f"invalid segment size: {target}")
            before.seek(offset)
            after.seek(new[2])
            chunk = 256 * 1024
            for pos in range(0, max(size, new[5]), chunk):
                left = min(chunk, max(0, size - pos))
                right = min(chunk, max(0, new[5] - pos))
                a, b = before.read(left), after.read(right)
                if len(a) != left or len(b) != right:
                    raise ValueError(f"truncated segment: {target}")
                if a.ljust(right, bytes(1)) != b.ljust(left, bytes(1)):
                    raise ValueError(f"strip changed segment contents: {target}")


def copy_payload(source: Path, target: Path, relative: Path) -> None:
    # Only distribution executables need compacting. The host retains its
    # symbols for diagnostics, and SDK archives need theirs for linking.
    if relative.parent == Path("bin") and relative.name in TOOLS:
        with source.open("rb") as stream:
            section_offset = struct.unpack_from("<Q", stream.read(64), 40)[0]
        if section_offset:
            subprocess.run(["objcopy", "--strip-all", source, target], check=True)
            verify_stripped_tool(source, target)
            return
    shutil.copyfile(source, target)


def package_manifest(prefix: Path) -> str:
    """Bind the actual staged tools, without changing the supplied SDK metadata."""
    lines = [
        "format = 1", "", "[package]", 'id = "org.mochios.development-tools"',
        'name = "Development Tools"', 'version = "1"', 'kind = "binary"',
        'provenance = "built-in"', 'vendor = "mochiOS Project"',
        'architecture = "x86_64"', 'abi = "mochios-1"',
    ]
    for name in TOOLS:
        path = executable(prefix / "bin" / name)
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        lines.extend([
            "", "[[binary]]", f'path = "/system/developer/bin/{name}"',
            'kind = "application"', f'file = "{name}"', "requires = [",
            *(f'    "{capability}",' for capability in CAPABILITIES), "]",
            "", "[[file]]", f'id = "{name}"', f'path = "/system/developer/bin/{name}"',
            f'digest = "sha256:{digest.hexdigest()}"', f"size = {size}", 'mode = "0755"',
        ])
    return "\n".join(lines) + "\n"


def package_config(version: str, inputs: dict[Path, Path]) -> str:
    """Describe the staged SDK tree for ``mpack project`` deterministically."""
    lines = [
        "format = 1", "", "[package]",
        f'id = "{PACKAGE_ID}"', f'name = "{PACKAGE_NAME}"',
        f'version = "{version}"', 'vendor = "mochiOS Project"',
        'kind = "binary"', 'architecture = "x86_64"', 'abi = "mochios-1"',
    ]
    for relative in sorted(inputs):
        install = "/" + (PACKAGE_PREFIX / relative).as_posix()
        lines.extend([
            "", "[[payload]]",
            f'source = "{(PACKAGE_SOURCE / relative).as_posix()}"',
            f'path = "{install}"', f'mode = "{staged_mode(relative):04o}"',
        ])
        if relative.parent == Path("bin"):
            lines.extend([
                "binary = true", 'kind = "application"', "requires = [",
                *(f'    "{capability}",' for capability in TOOL_CAPABILITIES[relative.name]),
                "]",
            ])
    return "\n".join(lines) + "\n"


def stage_tools(
    stage: Path,
    sdk: Path,
    llvm: Path,
    rust_tools: Path,
    samples: Path | None = None,
    test_identity: Path | None = None,
) -> None:
    inputs = sdk_inputs(sdk, llvm, rust_tools)
    if samples is not None:
        inputs.update(tree_files(samples, SAMPLE_DIRECTORY, "sample"))
    if test_identity is not None:
        inputs.update(test_identity_files(test_identity))

    destination = stage / "system/developer"
    package = stage / "system/packages/development-tools"
    aliases = {stage / "system/bin" / name: "../developer/bin/" + name for name in TOOLS}
    for path in (destination, package, *aliases):
        if os.path.lexists(path):
            raise ValueError(f"refusing to replace existing development path: {path}")
    for directory in (destination.parent, package.parent, stage / "system/bin"):
        existed = directory.exists()
        directory.mkdir(parents=True, exist_ok=True)
        if not existed:
            directory.chmod(0o755)
    installed = []
    published = []
    try:
        with tempfile.TemporaryDirectory(prefix=".developer-", dir=destination.parent) as temporary:
            pending = Path(temporary) / "sdk"
            pending.mkdir()
            for relative, source in inputs.items():
                target = pending / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(source, bytes):
                    target.write_bytes(source)
                else:
                    shutil.copyfile(source, target)
                target.chmod(staged_mode(relative))
            for directory in (pending, *(p for p in pending.rglob("*") if p.is_dir())):
                directory.chmod(0o755)
            pending_package = Path(temporary) / "package"
            pending_package.mkdir(mode=0o755)
            pending_package.chmod(0o755)
            declaration = pending_package / "manifest.toml"
            declaration.write_text(package_manifest(pending), encoding="utf-8")
            declaration.chmod(0o644)
            pending.rename(destination)
            published.append(destination)
            pending_package.rename(package)
            published.append(package)
        for path, target in aliases.items():
            path.symlink_to(target)
            installed.append(path)
    except BaseException:
        for path in installed:
            path.unlink()
        for path in reversed(published):
            shutil.rmtree(path)
        raise
    print(f"Installed {len(inputs)} supplied development files and {len(aliases)} command links")


def stage_package(
    output: Path,
    sdk: Path,
    llvm: Path,
    rust_tools: Path,
    samples: Path | None,
    version: str = "1.0.0",
) -> None:
    """Create an MPKG project root for the development tools.

    The project contains ``sdk/`` with the files staged under
    ``/libraries/mochios-sdk`` and ``mochios-package.toml`` consumed by
    ``mpack project``. No certificate, key or test identity is included.
    """
    if (
        not isinstance(version, str)
        or not PACKAGE_VERSION_PATTERN.fullmatch(version)
        or version == "."
        or ".." in version
    ):
        raise ValueError(f"invalid development tools package version: {version!r}")
    if samples is None:
        raise ValueError("the development tools package requires --samples")
    inputs = sdk_inputs(sdk, llvm, rust_tools)
    inputs.update(tree_files(samples, SAMPLE_DIRECTORY, "sample"))
    for source in inputs.values():
        if source.suffix in (".key", ".cert", ".pem", ".p12"):
            raise ValueError(f"refusing to package signing material: {source}")
    if os.path.lexists(output):
        raise ValueError(f"refusing to replace existing package root: {output}")
    parent_existed = output.parent.exists()
    output.parent.mkdir(parents=True, exist_ok=True)
    if not parent_existed:
        output.parent.chmod(0o755)
    with tempfile.TemporaryDirectory(
        prefix=".development-tools-", dir=output.parent
    ) as temporary:
        pending = Path(temporary) / "root"
        tree = pending / PACKAGE_SOURCE
        tree.mkdir(parents=True)
        for relative in sorted(inputs):
            target = tree / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            copy_payload(inputs[relative], target, relative)
            target.chmod(staged_mode(relative))
        for directory in (tree, *(p for p in tree.rglob("*") if p.is_dir())):
            directory.chmod(0o755)
        pending.chmod(0o755)
        declaration = pending / "mochios-package.toml"
        declaration.write_text(
            package_config(version, inputs), encoding="utf-8", newline="\n"
        )
        declaration.chmod(0o644)
        pending.rename(output)
    print(f"Staged {len(inputs)} development files for {PACKAGE_ID} {version}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--sdk", required=True, type=Path)
    parser.add_argument("--llvm", required=True, type=Path)
    parser.add_argument("--rust-tools", required=True, type=Path)
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--test-identity", type=Path)
    parser.add_argument(
        "--package", action="store_true",
        help="create an MPKG project root instead of the System-image layout",
    )
    parser.add_argument("--version", default="1.0.0")
    options = parser.parse_args()
    try:
        if options.package:
            if options.test_identity is not None:
                raise ValueError("a package must not include a test signing identity")
            stage_package(
                options.stage, options.sdk, options.llvm, options.rust_tools,
                options.samples, version=options.version,
            )
        else:
            stage_tools(
                options.stage, options.sdk, options.llvm, options.rust_tools,
                samples=options.samples, test_identity=options.test_identity,
            )
    except (OSError, ValueError) as error:
        parser.exit(1, f"development tools: {error}\n")


if __name__ == "__main__":
    main()
