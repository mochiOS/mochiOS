"""Exercise interrupted trial boots and check Data after fallback to A."""
from pathlib import Path
import os
import sys
import tempfile
import time

from .inbox import export_partition, run
from .kvm import VM


def interrupt(root, directory, disk, remaining):
    directory.mkdir()
    vm = VM(root, directory, disk, 180)
    try:
        vm.boot(dismiss_warning=remaining != 2)
        slot = "A" if remaining is None else "B"
        expected = ("A/B boot state found; booting system A" if remaining is None
                    else f"A/B trial boot: system B attempts remaining={remaining}")
        for marker in (expected, "A/B boot ESP identity: available",
                       f"System {slot} boot chain signature verified",
                       f"A/B boot assets: slot {slot}"):
            if marker not in vm.serial():
                raise RuntimeError(f"missing boot evidence: {marker}")
        print(expected, flush=True)
        vm.terminal()
        keyboard = vm.qmp
        if remaining == 2:
            # An unclean shutdown deliberately puts Data in read-only mode.
            # Exercise creation and append before the first interruption.
            for count, word in enumerate(("first", "revised"), 1):
                keyboard.text(f"echo {word} ")
                keyboard.key("shift", True)
                for _ in range(count):
                    keyboard.tap("dot")
                keyboard.key("shift", False)
                keyboard.text(" trial.txt")
                keyboard.tap("ret")
                time.sleep(1)
        elif remaining is None:
            keyboard.text("cat trial.txt")
            keyboard.tap("ret")
            time.sleep(2)
            if os.environ.get("MOCHIOS_TEST_EVIDENCE"):
                keyboard.capture(Path(os.environ["MOCHIOS_TEST_EVIDENCE"]).resolve() / "rollback.png")
        vm.check()
    finally:
        # No orderly guest shutdown or host-side confirmation.
        vm.close()
    run(["qemu-img", "commit", "-f", "qcow2", directory / "disk.qcow2"])


def main(root, image):
    with tempfile.TemporaryDirectory(dir=image.parent) as tmp:
        work = Path(tmp)
        disk = work / "trial.img"
        # Only merge QEMU writes into this private disposable backing file.
        run(["cp", "--reflink=auto", "--sparse=always", image, disk])
        for index, remaining in enumerate((2, 1, 0, None)):
            interrupt(root, work / str(index), disk, remaining)
            data = work / "data.img"
            export_partition(disk, data)
            actual = run(["debugfs", "-R", "cat /home/testuser/trial.txt", data])
            if actual.stdout != "first\nrevised\n":
                raise RuntimeError(f"unexpected contents of trial.txt: {actual}")
            print("Data preserved both lines of trial.txt", flush=True)


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
