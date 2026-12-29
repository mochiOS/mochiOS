"""Verify that the guest confirms B, then cold-boot its persisted disk again."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from .inbox import partition_range
from .kvm import VM

STATE_GUID = "6d6f6368-694f-5300-8000-6d5061727403"
MIB = 1024 * 1024


def boot(root, directory, image, trial):
    directory.mkdir()
    vm = VM(root, directory, image, 180)
    try:
        # The trial guest was stopped without unmounting Data.
        vm.boot(dismiss_warning=not trial)
        expected = ("A/B trial boot: system B attempts remaining=2" if trial
                    else "A/B boot state found; booting system B")
        for marker in (expected, "A/B boot ESP identity: available",
                       "System B boot chain signature verified", "A/B boot assets: slot B"):
            if marker not in vm.serial():
                raise RuntimeError(f"missing boot evidence: {marker}")
            print(marker, flush=True)
        vm.terminal()
        if trial:
            # The service deliberately waits 30s before confirming a trial.
            # Leave time for it and check the durable record after QEMU exits.
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                vm.check()
                time.sleep(.5)
        vm.check()
    finally:
        vm.close()
    return directory / "disk.qcow2"


def verify_state(image, state, tool):
    offset, length = partition_range(image, STATE_GUID)
    if offset % MIB or length != MIB:
        raise ValueError("invalid boot-state partition")
    with image.open("rb") as disk:
        disk.seek(offset)
        state.write_bytes(disk.read(length))
    # Never let the host confirmation utility modify the reboot input.
    result = subprocess.run([tool, state], text=True, capture_output=True)
    if result.returncode == 0:
        raise RuntimeError("update.service left B pending")
    if "no pending system B trial to confirm" not in result.stderr:
        raise RuntimeError(result.stderr)


def main(root, image, tool):
    with tempfile.TemporaryDirectory(dir=image.parent) as tmp:
        work = Path(tmp)
        overlay = boot(root, work / "trial", image, True)
        persisted = work / "persisted.img"
        subprocess.run(["qemu-img", "convert", "-f", "qcow2", "-O", "raw",
                        overlay, persisted], check=True)
        verify_state(persisted, work / "state.copy", tool)
        boot(root, work / "stable", persisted, False)
        print("Guest confirmed B and booted stable B with a responsive desktop")


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
