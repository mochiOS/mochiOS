"""Destructive storage fault injection on private copies of a standard image."""
from pathlib import Path
import json
import os
import re
import subprocess
import tempfile
import time

from .evidence import digest
from .inbox import (
    DATA_PARTITION, debugfs_import, export_partition, import_partition,
    partition_range, prepare_guest_disk, run,
)
from .kvm import VM, guest_plan, run as run_guest
from .model import Result, SerialReport

MIB = 1024 * 1024
FAULTS = ("storage.interrupted", "storage.unclean", "storage.bitmap", "storage.unclean-bitmap")
REPAIRED = ("storage.inventory", "storage.repaired", "posix.files", "posix.document-save")


def protected_cases(fault):
    if fault == "storage.interrupted":
        return ("storage.checkpoint", fault)
    return ("storage.bitmap" if fault == "storage.unclean-bitmap" else fault,)


def report_id(phase, primary, name):
    return phase if name == primary else f"{phase}.{name}"


def required_results():
    """Keep later checks visible even if preparation or the first boot fails."""
    for fault in FAULTS:
        protected = protected_cases(fault)
        for phase, primary, names in (
            (fault, protected[-1], protected),
            (fault + ".repaired", "storage.repaired", REPAIRED),
        ):
            for name in ("kvm.boot", "desktop.terminal", *names, "kvm.report-complete"):
                yield report_id(phase, primary, name)


CASES = tuple(required_results())


def damage_bitmap(partition, *, unclean=False):
    """Flip one bit in group zero without touching the primary superblock."""
    with partition.open("r+b") as stream:
        def read(offset, size):
            stream.seek(offset)
            data = stream.read(size)
            if len(data) != size:
                raise ValueError("truncated Data partition")
            return int.from_bytes(data, "little")

        if read(1024 + 56, 2) != 0xef53 or read(1024 + 58, 2) != (0 if unclean else 1):
            raise ValueError("unexpected ext4 Data state")
        shift = read(1024 + 24, 4)
        if shift > 6:
            raise ValueError("invalid ext4 block size")
        block_size = 1024 << shift
        descriptor = max(2048, block_size)
        block = read(descriptor, 4)
        if read(1024 + 96, 4) & 0x80:
            block |= read(descriptor + 32, 4) << 32
        offset = block * block_size + 32
        if offset < descriptor + block_size:
            raise ValueError("invalid Data bitmap location")
        byte = read(offset, 1)
        stream.seek(offset)
        stream.write(bytes([byte ^ 1]))


def stop_during_copy(root, directory, disk, timeout, run_id):
    vm = VM(root, directory, disk, timeout)
    try:

        def written():
            devices = vm.qmp.command("query-blockstats")
            for device in devices:
                if device.get("device") == "osdisk":
                    return device["stats"]["wr_bytes"]
            raise RuntimeError("OS disk statistics unavailable")

        def interrupt():
            vm.wait(lambda: SerialReport.has_event(vm.serial(), run_id, "start", "storage.interrupted"),
                    "storage.interrupted case start")
            if not SerialReport.has_event(vm.serial(), run_id, "result", "storage.checkpoint", status="pass"):
                raise RuntimeError("guest did not confirm durable publication before copy")
            before = written()
            vm.wait(lambda: written() - before >= 4 * MIB, "copy in progress", 20)
            vm.qmp.command("stop")
            vm.details["write_bytes"] = written() - before

        vm.boot(autorun=True, on_autorun=interrupt)
        amount = vm.details["write_bytes"]
        if not 4 * MIB <= amount < 32 * MIB:
            raise RuntimeError("copy not interrupted in the required window")
        vm.qmp.capture(directory / "interrupted.png")
    finally:
        vm.close()


def extract_file(partition, path, output, log):
    """debugfs can return success for a failed request or a partial dump."""
    output.unlink(missing_ok=True)
    env = {**os.environ, "LC_ALL": "C"}
    with log.open("a") as evidence:
        def request(command):
            evidence.write(command + "\n")
            result = run(["debugfs", "-R", command, partition], env=env)
            evidence.write(result.stdout + (result.stderr or ""))
            return result.stdout

        info = request(f"stat {path}")
        size = re.search(r"\bSize:\s+(\d+)\b", info)
        if not size or not re.search(r"\bType:\s+regular\b", info):
            raise RuntimeError(f"cannot read metadata for {path}; see {log.name}")
        request(f'dump {path} "{output}"')
        if not output.is_file():
            raise RuntimeError(f"cannot read {path}; see {log.name}")
        actual = output.stat().st_size
        if actual != int(size[1]):
            raise RuntimeError(f"incomplete dump of {path}: {actual}/{size[1]} bytes; see {log.name}")


def check_interruption(partition, scratch, directory):
    with partition.open("rb") as stream:
        stream.seek(1024 + 58)
        if stream.read(2) != bytes(2):
            raise RuntimeError("interrupted Data was not marked dirty")
    original = scratch / "restored"
    listing = run(["debugfs", "-R", "ls -l /tmp", partition])
    (directory / "tmp.log").write_text(listing.stdout + (listing.stderr or ""))
    extract_file(partition, "/tmp/recovery-original", original, directory / "original.log")
    if original.read_bytes() != (scratch / "seed").read_bytes():
        raise RuntimeError(f"original content differs after interruption ({original.stat().st_size} bytes)")
    # Disk counters include metadata. Require a partially written staging
    # file with actual source bytes before accepting a power cut.
    for line in listing.stdout.splitlines():
        fields = line.split()
        if not fields or not re.fullmatch(r"\.cp-[a-zA-Z0-9-]+", fields[-1]):
            continue
        stage = scratch / "partial"
        extract_file(partition, f"/tmp/{fields[-1]}/data", stage, directory / "stage.log")
        if 4096 <= stage.stat().st_size < 32 * MIB:
            with stage.open("rb") as partial, (scratch / "source").open("rb") as original:
                if partial.read(4096) == original.read(4096):
                    return
    raise RuntimeError("no partially copied file on the interrupted disk")


def allocation_diagnosis(check):
    """Distinguish inconsistent allocation metadata from an unreferenced block.

    The boot scan verifies bitmap checksums and free counters. Only e2fsck
    walks every inode to find blocks allocated but not yet linked at power loss.
    """
    # e2fsck -fn can exit 0 even after reporting a global free count
    # mismatch. The mount compares these counters against the bitmaps.
    report = check.stdout + check.stderr
    if check.returncode in (0, 4) and re.search(
        r"Free (blocks|inodes) count wrong|bitmap does not match checksum", report
    ):
        return "Errors"
    if check.returncode == 0:
        return "Unclean"
    if check.returncode == 4:
        differences = re.findall(r"^Block bitmap differences:(.*)$", report, re.MULTILINE)
        if (len(differences) == 1 and re.fullmatch(r"(?: +-(?:[0-9]+|\([0-9]+--[0-9]+\)))+ *", differences[0])
                and "Inode bitmap differences:" not in report):
            return "Unclean"
    raise RuntimeError("inconclusive offline diagnosis; see e2fsck.log")


def check_diagnosis(work, run_id, expected):
    transport = SerialReport(None)
    records = [line.rstrip(b"\r\n") for line in transport.lines((work / "serial.log").read_bytes())
               if line.startswith(SerialReport.STORAGE_REASON)]
    if records != [SerialReport.STORAGE_REASON + f"{run_id} {expected}".encode("ascii")]:
        raise RuntimeError(f"expected {expected} from offline check, got {records!r}")


def read_back(work, raw, partition):
    """Read only the original Data extent, including writes in the guest overlay."""
    start, size = partition_range(raw, DATA_PARTITION)
    if size != partition.stat().st_size:
        raise ValueError("unexpected Data partition size before read-back")
    # QEMU's raw slice sits above qcow2 so unchanged sectors come from the
    # backing image. JSON also keeps paths with commas out of option syntax.
    view = {
        "driver": "raw", "offset": start, "size": size,
        "file": {
            "driver": "qcow2",
            "file": {"driver": "file", "filename": str(work / "disk.qcow2")},
        },
    }
    run(["qemu-img", "convert", "-O", "raw", "json:" + json.dumps(view), partition])
    if partition.stat().st_size != size:
        raise RuntimeError("incomplete Data partition read-back")


def check_protection(work, raw, partition):
    before = digest(partition)
    read_back(work, raw, partition)
    after = digest(partition)
    (work / "data.sha256").write_text(f"{before}  before\n{after}  after\n")
    if after != before:
        raise RuntimeError("protected boot changed the Data partition")


def check_repaired(root, work, raw, partition, seed, run_id, timeout):
    """Check recovery using host e2fsck on the private, unmounted copy only."""
    repaired = work / "fixed"
    repaired.mkdir()
    repair = subprocess.run(["e2fsck", "-fp", partition], text=True, capture_output=True)
    (repaired / "repair.log").write_text(repair.stdout + repair.stderr)
    if repair.returncode not in (0, 1):
        raise RuntimeError(f"offline repair failed ({repair.returncode}); see fixed/repair.log")
    run(["e2fsck", "-fn", partition])
    original = partition.with_name("repaired-original")
    extract_file(partition, "/tmp/recovery-original", original, repaired / "original.log")
    if original.read_bytes() != seed.read_bytes():
        raise RuntimeError("offline repair changed the original file")
    plan = [
        {"id": name, "timeout": 30}
        for name in REPAIRED
    ]
    inbox = repaired / "plan.conf"
    inbox.write_text(guest_plan(run_id, plan), encoding="ascii")
    run(["debugfs", "-w", "-R", "rm /tmp/test-inbox/plan.conf", partition])
    debugfs_import(partition, {"/tmp/test-inbox/plan.conf": inbox})
    run(["e2fsck", "-fn", partition])
    import_partition(raw, partition)
    try:
        observed = run_guest(root, repaired, raw, plan, run_id, timeout, prepared=True)
        if observed and all(item.status == "pass" for item in observed):
            read_back(repaired, raw, partition)
            extract_file(partition, "/tmp/recovery-original", original, repaired / "original.log")
            if original.read_bytes() != seed.read_bytes():
                raise RuntimeError("original file changed during repaired boot")
        return observed
    finally:
        (repaired / "disk.qcow2").unlink(missing_ok=True)


def run_recovery(root, directory, image, run_id, timeout):
    """Preserve logs and frames only. Each reboot uses a fresh private overlay."""
    results = []
    for case in FAULTS:
        work = directory / case
        work.mkdir()
        start = time.monotonic()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                scratch = Path(tmp)
                raw, partition = scratch / "base.raw", scratch / "data.ext4"
                seed = scratch / "seed"
                seed.write_bytes(b"original contents\n")
                # Both bitmap fixtures require the same strict guest diagnosis.
                combined = case == "storage.unclean-bitmap"
                names = protected_cases(case)
                plan = [{"id": name, "timeout": 30} for name in names]
                inbox = work / "plan.conf"
                inbox.write_text(guest_plan(run_id, plan), encoding="ascii")
                files = {"/tmp/test-inbox/plan.conf": inbox}
                if case == "storage.interrupted":
                    source = scratch / "source"
                    # Identify the staged bytes from this run, not an old partial copy.
                    with source.open("wb") as payload:
                        payload.write(run_id.encode("ascii"))
                        payload.write(b"mochiOS!" * ((32 * MIB - 32) // 8))
                    files["/tmp/test-inbox/source"] = source
                    prepare_guest_disk(image, raw, files)
                    first = work / "writer"
                    first.mkdir()
                    try:
                        stop_during_copy(root, first, raw, timeout, run_id)
                        interrupted = scratch / "interrupted.raw"
                        run(["qemu-img", "convert", "-O", "raw", first / "disk.qcow2", interrupted])
                        interrupted.replace(raw)
                    finally:
                        (first / "disk.qcow2").unlink(missing_ok=True)
                    export_partition(raw, partition)
                    check = subprocess.run(["e2fsck", "-fn", partition], text=True,
                                           capture_output=True, env={**os.environ, "LC_ALL": "C"})
                    (work / "e2fsck.log").write_text(check.stdout + check.stderr)
                    check_interruption(partition, scratch, work)
                    expected = allocation_diagnosis(check)
                    (work / "expected-reason").write_text(expected + "\n")
                else:
                    files["/tmp/recovery-original"] = seed
                    prepare_guest_disk(image, raw, files)
                    export_partition(raw, partition)
                    run(["e2fsck", "-fn", partition])
                    if combined or case == "storage.unclean":
                        # Update the superblock checksum before damaging the bitmap.
                        run(["debugfs", "-w", "-R", "set_super_value state 0", partition])
                    if case == "storage.unclean":
                        # No allocation damage. Keep the strict Unclean assertion
                        # independent of where the real copy happened to stop.
                        run(["e2fsck", "-fn", partition])
                    else:
                        damage_bitmap(partition, unclean=combined)
                        check = subprocess.run(["e2fsck", "-fn", partition], text=True, capture_output=True)
                        (work / "e2fsck.log").write_text(check.stdout + check.stderr)
                        if check.returncode != 4:
                            raise RuntimeError("offline check failed to confirm bitmap damage")
                    import_partition(raw, partition)
                observed = run_guest(root, work, raw, plan, run_id, timeout,
                                     prepared=True, dismiss_warning=True)
                for result in observed:
                    result.id = report_id(case, names[-1], result.id)
                if observed and all(item.status == "pass" for item in observed):
                    check_protection(work, raw, partition)
                    if case == "storage.interrupted":
                        check_diagnosis(work, run_id, expected)
                results.extend(observed)
                if not observed or any(item.status != "pass" for item in observed):
                    continue
                case += ".repaired"
                start = time.monotonic()
                fixed = check_repaired(root, work, raw, partition, seed, run_id, timeout)
                for result in fixed:
                    result.id = report_id(case, "storage.repaired", result.id)
                results.extend(fixed)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            results.append(Result(case, "error", time.monotonic() - start, str(exc)))
        finally:
            (work / "disk.qcow2").unlink(missing_ok=True)
    return results
