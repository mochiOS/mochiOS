#!/usr/bin/env python3
"""Build the bounded, dependency-ordered CEXT v1 boot index."""
import hashlib
import pathlib
import struct
import sys
import tomllib

MAX_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 64
MAX_INTERFACES = 16
HEADER = struct.Struct("<8sIIQ")
ENTRY = struct.Struct("<QQII")
PACKAGE = struct.Struct("<4sHHHHHHQ8s")
ABI = 1


def interfaces(values):
    if not isinstance(values, list) or len(values) > MAX_INTERFACES:
        raise ValueError("invalid interface count")
    ids = []
    for value in values:
        if not isinstance(value, str) or not value.isascii() or not value.isprintable():
            raise ValueError("invalid interface name")
        if not 1 <= len(value) <= 127 or any(c.isspace() for c in value):
            raise ValueError("invalid interface name")
        # An ID identifies a versioned contract. It never confers authority.
        identity = hashlib.sha256(value.encode("ascii")).digest()[:8]
        if identity == bytes(8) or identity in ids:
            raise ValueError("duplicate or reserved interface")
        ids.append(identity)
    return tuple(ids)


def package(metadata, provides, requires, elf):
    version = metadata["version"]
    name = metadata["name"].encode("utf-8")
    if type(metadata["abi"]) is not int or metadata["abi"] != ABI:
        raise ValueError("unsupported CEXT ABI")
    if type(version) is not int or not 1 <= version <= 65535:
        raise ValueError("invalid version")
    if not 1 <= len(name) <= 127 or not metadata["name"].isprintable():
        raise ValueError("invalid name")
    if not provides or set(provides).intersection(requires):
        raise ValueError("missing or self-referencing interface")
    if not elf.startswith(b"\x7fELF\x02\x01\x01"):
        raise ValueError("expected little-endian ELF64")
    declaration = name + b"".join(provides + requires)
    if PACKAGE.size + len(declaration) + len(elf) > MAX_BYTES:
        raise ValueError("package too large")
    header = PACKAGE.pack(b"MCX1", ABI, version, len(name), len(provides), len(requires),
                          0, len(elf), bytes(8))
    return header + declaration + elf


def package_bytes(root, bundle, metadata, provides, requires):
    if type(metadata["abi"]) is not int or metadata["abi"] != ABI:
        raise ValueError(f"{bundle}: unsupported native module ABI")
    entry = metadata["entry"]
    if not isinstance(entry, str) or not entry:
        raise ValueError(f"{bundle}: missing entry")
    path = (root / entry.lstrip("/") if entry.startswith("/") else bundle / entry).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"{bundle}: entry escapes the selected resources")
    if not PACKAGE.size <= path.stat().st_size <= MAX_BYTES:
        raise ValueError(f"{path}: invalid package size")
    data = path.read_bytes()
    start = PACKAGE.size + len(metadata["name"].encode("utf-8")) + 8 * (len(provides) + len(requires))
    if package(metadata, provides, requires, data[start:]) != data:
        raise ValueError(f"{path}: package differs from manifest")
    return data


def build(stage):
    root = pathlib.Path(stage).resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"{root}: not a directory")
    pending = {}
    providers = set()
    total = HEADER.size
    for bundle in sorted(root.glob("*.cext")):
        path = (bundle / "manifest.toml").resolve(strict=True)
        if not bundle.resolve().is_relative_to(root) or not path.is_relative_to(root):
            raise ValueError(f"{bundle}: invalid bundle path")
        with path.open("rb") as source:
            manifest = tomllib.load(source)
        load = manifest["load"]
        if not isinstance(load["stage"], str) or not load["stage"]:
            raise ValueError(f"{bundle}: invalid stage")
        if load["stage"] != "boot":
            continue
        if type(load["required"]) is not bool:
            raise ValueError(f"{bundle}: required must be a boolean")
        provides = interfaces(manifest["provides"]["interfaces"])
        requires = interfaces(manifest["requires"]["interfaces"])
        metadata = manifest["cext"]
        name = metadata["name"]
        if not provides or name in pending or providers.intersection(provides):
            raise ValueError(f"{bundle}: missing or ambiguous provider")
        data = package_bytes(root, bundle, metadata, provides, requires)
        total += ENTRY.size + len(data)
        if len(pending) >= MAX_ENTRIES or total > MAX_BYTES:
            raise ValueError("native boot module index exceeds its published bound")
        pending[name] = (provides, requires, data, load["required"])
        providers.update(provides)

    if not pending:
        return b""
    selected = []
    available = set()
    while pending:
        ready = [name for name, (_, deps, _, _) in pending.items() if available.issuperset(deps)]
        if not ready:
            raise ValueError("missing or circular interface dependency")
        for name in ready:
            provides, _, data, required = pending.pop(name)
            selected.append((data, required))
            available.update(provides)

    header = HEADER.pack(b"MNUXMOD\0", 2, ENTRY.size, len(selected))
    records = []
    offset = HEADER.size + ENTRY.size * len(selected)
    for data, required in selected:
        records.append(ENTRY.pack(offset, len(data), ABI, required))
        offset += len(data)
    return b"".join([header, *records, *(data for data, _ in selected)])


def main(args):
    if len(args) == 1:
        sys.stdout.buffer.write(build(args[0]))
    elif len(args) == 4 and args[0] == "package":
        source, image, output = map(pathlib.Path, args[1:])
        with source.open("rb") as f:
            manifest = tomllib.load(f)
        if image.stat().st_size > MAX_BYTES:
            raise ValueError("ELF too large")
        output.write_bytes(package(manifest["cext"], interfaces(manifest["provides"]["interfaces"]),
                                  interfaces(manifest["requires"]["interfaces"]), image.read_bytes()))
    else:
        raise ValueError("expected <stage> or package <manifest> <elf> <entry>")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error) as error:
        raise SystemExit(f"boot extensions: {error}") from error
