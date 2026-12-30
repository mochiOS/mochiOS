"""Prepare a disposable copy with the test plan on the Data partition."""
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile

DATA_PARTITION = "6d6f6368-694F-5300-8000-6d5061727402"


def run(argv, **kwargs):
    result = subprocess.run([str(part) for part in argv], text=True,
                            capture_output=True, **kwargs)
    if result.returncode != 0:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(map(str, argv))}\n"
            f"{result.stdout}{result.stderr}"
        )
    return result


def find_partition(partitions, partition_type):
    """GPT type GUIDs are case-insensitive; the catalog constants are mixed case."""
    for part in partitions:
        if str(part.get("type", "")).lower() == partition_type.lower():
            return part
    return None


def partition_range(image, partition_type):
    table = json.loads(run(["sfdisk", "--json", image]).stdout)
    part = find_partition(table["partitiontable"]["partitions"], partition_type)
    if part is None:
        raise RuntimeError(f"partition {partition_type} not found in {image}")
    sector = table["partitiontable"]["sectorsize"]
    start, size = part["start"] * sector, part["size"] * sector
    if start <= 0 or size <= 0 or start + size > Path(image).stat().st_size:
        raise ValueError("partition outside disk image")
    return start, size


def export_partition(image, output):
    start, size = partition_range(image, DATA_PARTITION)
    run(["dd", f"if={image}", f"of={output}", "bs=64K", "conv=sparse",
         "iflag=skip_bytes,count_bytes", f"skip={start}", f"count={size}",
         "status=none"])
    if output.stat().st_size != size:
        raise RuntimeError("incomplete partition export")


def import_partition(image, source):
    start, size = partition_range(image, DATA_PARTITION)
    if source.stat().st_size != size:
        raise ValueError("partition image size does not match the disk")
    # Unlike a sparse export, importing must clear old data even when the
    # source block is a hole. Compare before writing to keep the disk sparse.
    with source.open("rb") as data, image.open("r+b", buffering=0) as disk:
        disk.seek(start)
        remaining = size
        while remaining:
            length = min(64 * 1024, remaining)
            chunk = data.read(length)
            current = disk.read(length)
            if len(chunk) != length or len(current) != length:
                raise OSError("short read during partition import")
            if current != chunk:
                disk.seek(-length, 1)
                if disk.write(chunk) != length:
                    raise OSError("short write during partition import")
            remaining -= length


def debugfs_import(partition, files):
    """Write ``{guest_path: host_path}`` into an unmounted ext image."""
    commands = []
    for directory in sorted({str(Path(guest).parent) for guest in files}):
        parts = Path(directory).parts
        for index in range(2, len(parts) + 1):
            commands.append("mkdir " + str(Path(*parts[:index])))
    for guest, host in sorted(files.items()):
        commands.append(f"write {host} {guest}")
        commands.append(f"set_inode_field {guest} mode 0100644")
    result = subprocess.run(
        ["debugfs", "-w", "-f", "-", str(partition)],
        input="\n".join(commands) + "\n", text=True, capture_output=True,
    )
    output = result.stdout + result.stderr
    if result.returncode:
        raise RuntimeError(f"debugfs failed ({result.returncode})\n{output}")
    for problem in ("File not found", "Could not allocate", "No space left"):
        if problem in output:
            raise RuntimeError(f"debugfs import failed: {problem}\n{output}")


def prepare_guest_disk(base_image, destination, files):
    """Sparse raw copy of the image with the test inbox written to Data."""
    run(["cp", "--sparse=always", str(base_image), str(destination)])
    data = destination.with_name(destination.name + ".data")
    try:
        export_partition(destination, data)
        debugfs_import(data, files)
        import_partition(destination, data)
    finally:
        data.unlink(missing_ok=True)


def stage_package(disk, package):
    """Copy a package to a fresh development disk, without installing it."""
    disk = disk.resolve()
    env = dict(os.environ, LC_ALL="C")
    guest = "/tmp/install.mpkg"
    if not package.is_file() or package.stat().st_size == 0:
        raise ValueError("expected a nonempty package file")
    with tempfile.TemporaryDirectory(dir=disk.parent) as tmp:
        partition = Path(tmp) / "data.img"
        export_partition(disk, partition)
        # debugfs can allocate an inode and return success after a short write.
        # Diagnose an undersized Data volume separately from a digest mismatch.
        stats = run(["debugfs", "-R", "stats", partition], env=env).stdout
        blocks = re.search(r"^Free blocks:\s+(\d+)", stats, re.MULTILINE)
        size = re.search(r"^Block size:\s+(\d+)", stats, re.MULTILINE)
        if blocks and size:
            available = int(blocks[1]) * int(size[1])
            needed = package.stat().st_size
            if needed > available:
                raise RuntimeError(
                    f"guest Data has {available} bytes free, package needs {needed} bytes "
                    "before installation. Increase IMAGE_DATA_SIZE_MB and IMAGE_DISK_SIZE_MB "
                    "and rebuild with mmake image."
                )
        # Only constant names enter debugfs commands, even for unusual host paths.
        with package.open("rb") as source:
            expected = hashlib.file_digest(source, "sha256").digest()
            source.seek(0)
            result = run(["debugfs", "-w", "-R", f"write /proc/self/fd/0 {guest}",
                          partition], stdin=source, env=env)
        if "Allocated inode:" not in result.stdout:
            raise RuntimeError(f"cannot stage {guest}: {result.stderr.strip()}")
        run(["debugfs", "-w", "-R", f"set_inode_field {guest} mode 0100644", partition])
        info = run(["debugfs", "-R", f"stat {guest}", partition], env=env)
        if not re.search(r"Type:\s+regular\s+Mode:\s+0644\b", info.stdout):
            raise RuntimeError("guest package is not a readable regular file")
        run(["debugfs", "-R", f"dump {guest} check.mpkg", partition], cwd=tmp)
        with (Path(tmp) / "check.mpkg").open("rb") as check:
            if hashlib.file_digest(check, "sha256").digest() != expected:
                raise RuntimeError("guest package failed read-back verification")
        import_partition(disk, partition)


if __name__ == "__main__":
    import sys

    if os.environ.get("MDEV_DISK_MODE") != "fresh" or not os.environ.get("MDEV_RUNTIME_DIR"):
        sys.exit("MDEV_PACKAGE requires a fresh mdev disk")
    disk = Path(os.environ["MDEV_RUNTIME_DIR"]) / "disk.img"
    if str(disk) != os.environ.get("MDEV_IMAGE") or disk.is_symlink() or disk.stat().st_nlink != 1:
        sys.exit("expected a private mdev disk")
    try:
        stage_package(disk, Path(os.environ["MDEV_PACKAGE"]))
    except (ValueError, RuntimeError, OSError) as error:
        sys.exit(f"package staging failed: {error}")
    print("[run] copied /tmp/install.mpkg to the guest (not installed)")
