#!/usr/bin/env python3
"""Check a stopped headless guest's persistent logs without mounting its disk."""
import argparse
import json
import re
from pathlib import Path
import subprocess
import tempfile


def partition(table, name):
    matches = [p for p in table["partitions"] if p.get("name") == name]
    if len(matches) != 1:
        raise SystemExit(f"expected one {name} partition")
    return matches[0]


def log(image, name):
    path = f"/var/log/services/{name}.log"
    return subprocess.check_output(
        ["debugfs", "-R", f"cat {path}", image], stderr=subprocess.DEVNULL,
        text=True, errors="replace",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("disk", type=Path)
    parser.add_argument("--slot", choices=["A", "B"])
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--sdk", action="store_true", help="require the readonly PlugKit v2 example")
    args = parser.parse_args()
    table = json.loads(subprocess.check_output(["sfdisk", "-J", args.disk]))["partitiontable"]
    name = "mochiOS System" + (f" {args.slot}" if args.slot else "")
    first = partition(table, name)["start"]
    data = partition(table, "mochiOS Data")
    with tempfile.TemporaryDirectory() as work:
        volume = Path(work) / "data.img"
        subprocess.run([
            "dd", f"if={args.disk}", f"of={volume}", "bs=1M",
            "iflag=skip_bytes,count_bytes", f"skip={data['start'] * table['sectorsize']}",
            f"count={data['size'] * table['sectorsize']}", "status=none",
        ], check=True)
        filesystem = log(volume, "filesystem")
        manager = log(volume, "service-manager")
        if args.sdk:
            drivers = log(volume, "drivers")
    starts = list(re.finditer(
        r"^service-manager\.service: start(?: \[boot_ms=\d+\])?$", manager, re.MULTILINE,
    ))
    if not starts:
        raise SystemExit("no service-manager start recorded in Data")
    if len(starts) != 1:
        raise SystemExit("use a fresh Data image with one service-manager start")
    manager = manager[starts[0].end():]
    mounts = [line for line in filesystem.splitlines() if "native System mounted" in line]
    if len(mounts) != 1 or f"mounted at LBA {first} (ready)" not in mounts[-1]:
        raise SystemExit(f"no matching mount for {name} at LBA {first}")
    markers = [
        "filesystem.service ready endpoint=",
        "posix.service ready endpoint=",
        "drivers.service native HELLO received",
    ]
    if args.desktop:
        markers.append("desktop session publication finished success=true")
    previous = -1
    for marker in markers:
        position = manager.find(marker)
        if manager.count(marker) != 1 or position <= previous:
            raise SystemExit(f"missing, repeated or out of order: {marker}")
        previous = position
    if args.sdk:
        ready = re.findall(
            r"^drivers\.service: domain ready package=org\.mochios\.storage\.block "
            r"instance=2 generation=[1-9][0-9]*$", drivers, re.MULTILINE,
        )
        if len(ready) != 1:
            raise SystemExit("expected one READY from the readonly PlugKit driver")
        print(ready[0])
    print(f"PASS {name} at LBA {first}, Data log persistence and service order")


if __name__ == "__main__":
    main()
