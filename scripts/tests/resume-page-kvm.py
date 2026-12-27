"""Inspect the two early x86 entry pages after a normal q35 desktop boot.

This checks relocation, AP startup and the dormant wake page, not an S3 cycle.
"""
from pathlib import Path
import re
import struct
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from testing.kvm import VM


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def address(serial, label):
    matches = re.findall(re.escape(label) + r" reserved at (0x[0-9a-f]+)", serial)
    require(len(matches) == 1, f"missing or ambiguous {label}")
    page = int(matches[0], 16)
    require(0 < page < 1 << 20 and page % 4096 == 0, f"invalid {label} address")
    return page


def inspect(vm, page, wake):
    path = vm.directory / "entry.bin"
    try:
        vm.qmp.command("pmemsave", {"val": page, "size": 4096, "filename": str(path)})
        data = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)
    require(data[:2] == b"\xfa\xea", "missing CLI and real-mode far jump")
    offset, segment = struct.unpack_from("<HH", data, 2)
    require(offset == 6 and segment * 16 == page and data[offset] == 0xfc, "wrong CS base or missing CLD")
    # Locate the GDTR by its limit and self-relative GDT pointer, independent
    # of instruction sizes. GDT contains null, code32, data32 and code64.
    tables = [pos - 32 for pos in range(32, 4096 - 24 - 5)
              if struct.unpack_from("<HI", data, pos) == (31, page + pos - 32)]
    require(len(tables) == 1, "missing or ambiguous relocated GDT")
    gdt = tables[0]
    for start in (gdt + 8, gdt + 16):
        base = int.from_bytes(data[start + 2:start + 5] + data[start + 7:start + 8], "little")
        require(base == page, "descriptor points outside its own page")
    cr3, info, entry, stack = struct.unpack_from("<QQQQ", data, gdt - 32)
    if wake:
        require(not any((cr3, info, entry, stack)), "wake page armed at boot")
        magic, facs, owner, kind = struct.unpack_from("<8sQIB", data, 4096 - 24)
        require(magic == b"MNUS3V1\0" and facs and owner == page and kind <= 7 and not any(data[-3:]),
                "wake descriptor was overwritten")
    else:
        require(info and entry, "missing AP boot information or entry")
        require(not cr3 and not stack, "AP handoff still armed after startup")


def main(image):
    with tempfile.TemporaryDirectory() as tmp:
        vm = VM(ROOT, Path(tmp), image.resolve(), 120)
        try:
            vm.boot()
            log = vm.serial()
            ap = address(log, "AP trampoline")
            wake = address(log, "S3 resume page")
            require(ap != wake, "overlapping entry pages")
            inspect(vm, wake, True)
            inspect(vm, ap, False)
            require("all secondary CPUs online" in log, "AP startup did not complete")
            print("KVM: independent AP and dormant S3 entry pages, secondary CPUs online, launcher responsive")
        finally:
            vm.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
