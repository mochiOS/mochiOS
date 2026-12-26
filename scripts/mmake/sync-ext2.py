#!/usr/bin/env python3
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

OWNERSHIP_MANIFEST = ".mochios-ownership"


def ownership(root: Path) -> dict[str, tuple[int, int]]:
    result: dict[str, tuple[int, int]] = {}
    manifest = root / OWNERSHIP_MANIFEST
    if not manifest.exists():
        return result
    for line_number, line in enumerate(manifest.read_text().splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        if len(fields) != 3:
            raise SystemExit(f"{manifest}:{line_number}: expected <path> <uid> <gid>")
        path, uid, gid = fields
        parts = Path(path).parts
        if Path(path).is_absolute() or ".." in parts:
            raise SystemExit(f"{manifest}:{line_number}: invalid relative path: {path}")
        result[Path(path).as_posix()] = (int(uid), int(gid))
    return result


def snapshot(root: Path) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    owners = ownership(root)
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if relative in {".ready", OWNERSHIP_MANIFEST}:
            continue
        if any(character.isspace() for character in relative):
            raise SystemExit(f"unsupported whitespace in filesystem path: {relative}")
        metadata = path.lstat()
        if stat.S_ISLNK(metadata.st_mode):
            target = os.readlink(path)
            word(target)
            result[relative] = {
                "type": "symlink",
                "mode": stat.S_IMODE(metadata.st_mode),
                "target": target,
            }
        elif stat.S_ISDIR(metadata.st_mode):
            result[relative] = {"type": "dir", "mode": stat.S_IMODE(metadata.st_mode)}
        elif stat.S_ISREG(metadata.st_mode):
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            result[relative] = {
                "type": "file",
                "mode": stat.S_IMODE(metadata.st_mode),
                "sha256": digest.hexdigest(),
            }
        else:
            raise SystemExit(f"unsupported filesystem entry: {relative}")
        if relative in owners:
            result[relative]["uid"], result[relative]["gid"] = owners[relative]
    missing = sorted(set(owners) - set(result))
    if missing:
        raise SystemExit(f"ownership path does not exist in filesystem stage: {missing[0]}")
    return result


def save(path: Path, value: dict[str, dict[str, object]]) -> None:
    temporary = path.with_suffix(path.suffix + ".new")
    temporary.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")
    os.replace(temporary, path)


def inode_mode(entry: dict[str, object]) -> str:
    kind = {"dir": stat.S_IFDIR, "file": stat.S_IFREG, "symlink": stat.S_IFLNK}[entry["type"]]
    return f"0{kind | int(entry['mode']):o}"


def record_dirty_ranges(image: Path, trace_path: Path, base_mtime_ns: int) -> None:
    writes: list[tuple[int, int]] = []
    positions: dict[tuple[str, str], int] = {}
    lines = trace_path.read_text(errors="replace").splitlines()
    pwrite = re.compile(r"^(\d+)\s+pwrite64\((\d+), .*, (\d+), (\d+)\)\s+=\s+(\d+)$")
    seek = re.compile(r"^(\d+)\s+lseek\((\d+), (\d+), SEEK_SET\)\s+=\s+(\d+)$")
    write = re.compile(r"^(\d+)\s+write\((\d+), .*, (\d+)\)\s+=\s+(\d+)$")
    for line in lines:
        if match := pwrite.match(line):
            length = int(match.group(5))
            if length > 0:
                offset = int(match.group(4))
                writes.append((offset, offset + length))
    for line in lines:
        if match := seek.match(line):
            key = (match.group(1), match.group(2))
            positions[key] = int(match.group(4))
        elif match := write.match(line):
            key = (match.group(1), match.group(2))
            if key in positions:
                length = int(match.group(4))
                if length > 0:
                    offset = positions[key]
                    writes.append((offset, offset + length))
                    positions[key] += length

    aligned = sorted(
        (start // 4096 * 4096, (end + 4095) // 4096 * 4096) for start, end in writes
    )
    merged: list[list[int]] = []
    for start, end in aligned:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    metadata = image.stat()
    dirty = {
        "device": metadata.st_dev,
        "inode": metadata.st_ino,
        "size": metadata.st_size,
        "mtime_ns": metadata.st_mtime_ns,
        "base_mtime_ns": base_mtime_ns,
        "ranges": merged,
    }
    dirty_path = image.with_suffix(image.suffix + ".dirty.json")
    temporary = dirty_path.with_suffix(dirty_path.suffix + ".new")
    temporary.write_text(json.dumps(dirty, sort_keys=True, separators=(",", ":")) + "\n")
    os.replace(temporary, dirty_path)


def word(value: str) -> str:
    if "\n" in value or "\r" in value or "\0" in value:
        raise SystemExit("filesystem image command argument contains a line break or NUL")
    # libss uses doubled quotes; backslashes are literal, unlike a shell.
    return '"' + value.replace('"', '""') + '"'


def quote(path: str) -> str:
    return word("/" + path)


def check_debugfs(process: subprocess.CompletedProcess[str]) -> None:
    # debugfs may report a failed command while exiting successfully. Never
    # acknowledge that partial update by advancing the snapshot state.
    diagnostics = [
        line for line in process.stderr.splitlines()
        if line and not re.match(r"^debugfs [0-9]", line)
    ]
    if process.returncode != 0 or diagnostics:
        sys.stderr.write(process.stderr)
        raise SystemExit(process.returncode or 1)


def sync(root: Path, image: Path, state_path: Path) -> None:
    old = json.loads(state_path.read_text())
    new = snapshot(root)
    commands: list[str] = []
    removed = {path for path in old if path not in new or old[path]["type"] != new[path]["type"]}
    ordered_removals = sorted(removed, key=lambda item: (item.count("/"), item), reverse=True)
    for path in ordered_removals:
        commands.append(("rmdir " if old[path]["type"] == "dir" else "rm ") + quote(path))
    for path, entry in sorted(new.items(), key=lambda item: (item[0].count("/"), item[0])):
        previous = None if path in removed else old.get(path)
        if entry["type"] == "dir" and previous is None:
            commands.append("mkdir " + quote(path))
        elif entry["type"] == "file" and previous != entry:
            if previous is not None:
                commands.append("rm " + quote(path))
            commands.append(f"write {word(str(root / path))} {quote(path)}")
        elif entry["type"] == "symlink" and previous != entry:
            if previous is not None:
                commands.append("rm " + quote(path))
            commands.append(f"symlink {quote(path)} {word(str(entry['target']))}")
        if previous != entry:
            commands.append(f"set_inode_field {quote(path)} mode {inode_mode(entry)}")
            commands.append(f'set_inode_field {quote(path)} uid {entry.get("uid", 0)}')
            commands.append(f'set_inode_field {quote(path)} gid {entry.get("gid", 0)}')
    if commands:
        trace_path = image.with_suffix(image.suffix + ".debugfs.trace")
        debugfs = ["debugfs", "-w", "-f", "-", str(image)]
        traced = shutil.which("strace") is not None
        if traced:
            probe = subprocess.run(
                ["strace", "-qq", "-o", os.devnull, "true"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            traced = probe.returncode == 0
        command = (
            ["strace", "-qq", "-f", "-e", "trace=pwrite64,write,lseek", "-o", str(trace_path)]
            + debugfs
            if traced
            else debugfs
        )
        # An interrupted or partially failed update cannot be replayed from
        # the old metadata. A missing cache makes the next build regenerate
        # the image from the complete stage instead.
        base_mtime_ns = image.stat().st_mtime_ns
        state_path.unlink()
        process = subprocess.run(
            command,
            input="\n".join(commands) + "\n",
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        check_debugfs(process)
        if traced:
            record_dirty_ranges(image, trace_path, base_mtime_ns)
            trace_path.unlink(missing_ok=True)
        else:
            image.with_suffix(image.suffix + ".dirty.json").unlink(missing_ok=True)
    save(state_path, new)


def apply_initial_ownership(root: Path, image: Path) -> None:
    commands = []
    for path, (uid, gid) in sorted(ownership(root).items()):
        commands.append(f"set_inode_field {quote(path)} uid {uid}")
        commands.append(f"set_inode_field {quote(path)} gid {gid}")
    if commands:
        process = subprocess.run(
            ["debugfs", "-w", "-f", "-", str(image)],
            input="\n".join(commands) + "\n",
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        check_debugfs(process)


def main() -> None:
    if len(sys.argv) != 5 or sys.argv[1] not in {"record", "sync"}:
        raise SystemExit("usage: sync-ext2.py <record|sync> <stage> <image> <state>")
    mode, root, image, state_path = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    if mode == "record":
        state_path.unlink(missing_ok=True)
        initial = snapshot(root)
        apply_initial_ownership(root, image)
        save(state_path, initial)
    else:
        sync(root, image, state_path)


if __name__ == "__main__":
    main()
