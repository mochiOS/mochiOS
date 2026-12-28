"""Exercise the partition updater on sparse files without mounting an image."""
import json
import shutil
import os
import runpy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


MIB = 1024 * 1024
PATCH = Path(__file__).resolve().parents[1] / "scripts/mmake/patch-disk-partition.py"


class PartitionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.source = root / "source.img"
        self.disk = root / "disk.img"
        self.state = root / "state.json"
        self.dirty = self.source.with_suffix(".img.dirty.json")
        with self.source.open("wb") as stream:
            stream.truncate(MIB)
        with self.disk.open("wb") as stream:
            stream.seek(MIB - 1)
            stream.write(b"L")
            stream.seek(2 * MIB)
            stream.write(b"R")
            stream.truncate(3 * MIB)
        self.patch()

    def patch(self):
        subprocess.run([sys.executable, PATCH, self.source, self.disk, "1", "1",
                        self.state, self.dirty], check=True)

    def edit(self, offset, data):
        previous = self.source.stat().st_mtime_ns
        with self.source.open("r+b") as stream:
            stream.seek(offset)
            stream.write(data)
        stamp = previous + 1000000000
        os.utime(self.source, ns=(stamp, stamp))
        stat = self.source.stat()
        self.dirty.write_text(json.dumps(dict(
            device=stat.st_dev, inode=stat.st_ino, size=stat.st_size, mtime_ns=stat.st_mtime_ns,
            base_mtime_ns=previous, ranges=[[offset, offset + len(data)]],
        )))

    def assert_partition(self):
        data = self.disk.read_bytes()
        self.assertEqual(data[MIB - 1], ord("L"))
        self.assertEqual(data[2 * MIB], ord("R"))
        self.assertTrue(data[MIB:2 * MIB] == self.source.read_bytes())

    def test_trace_binds_the_patch_to_the_preceding_source(self):
        sync = runpy.run_path(str(PATCH.with_name("sync-ext2.py")))
        updater = runpy.run_path(str(PATCH))
        initial = self.source.stat().st_mtime_ns
        self.edit(4100, b"xyz")
        trace = self.source.with_suffix(".trace")
        trace.write_text('42 pwrite64(3, "xyz", 3, 4100) = 3\n')
        sync["record_dirty_ranges"](self.source, trace, initial)
        current = updater["identity"](self.source)
        self.assertEqual(updater["dirty_ranges"](self.dirty, current, initial), [(4096, 8192)])
        self.assertIsNone(updater["dirty_ranges"](self.dirty, current, initial + 1))
        self.patch()
        self.assert_partition()

    def test_sparse_scan_falls_back_when_extent_queries_are_unavailable(self):
        updater = runpy.run_path(str(PATCH))
        with patch("os.lseek", side_effect=OSError("unsupported")):
            self.assertEqual(list(updater["comparison_ranges"](1, 2, MIB, MIB)), [(0, MIB)])

    def test_interruption_forces_a_complete_comparison_on_retry(self):
        updater = runpy.run_path(str(PATCH))
        self.edit(0, b"one")
        args = [str(PATCH), str(self.source), str(self.disk), "1", "1", str(self.state), str(self.dirty)]
        with patch.object(sys, "argv", args), patch("os.pwrite", return_value=1):
            with self.assertRaisesRegex(SystemExit, "short write"):
                updater["main"]()
        self.assertFalse(self.state.exists())
        self.patch()
        self.assert_partition()

    def test_two_updates_before_assembly_keep_both_changes(self):
        self.edit(4096, b"early")
        self.edit(8192, b"later")
        self.patch()
        self.assert_partition()

    def test_out_of_bounds_dirty_range_cannot_overwrite_next_partition(self):
        self.edit(4096, b"change")
        dirty = json.loads(self.dirty.read_text())
        dirty["ranges"].append([MIB, MIB + 4096])
        self.dirty.write_text(json.dumps(dirty))
        self.patch()
        self.assert_partition()

    def test_invalid_state_cannot_skip_clearing_old_data_in_a_hole(self):
        with self.disk.open("r+b") as stream:
            stream.seek(MIB + 65536)
            stream.write(b"obsolete")
        self.state.write_text("{}")
        self.edit(0, b"new")
        self.patch()
        self.assert_partition()


class GuestPartitionTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("dd") and sys.platform.startswith("linux"), "requires GNU dd")
    def test_sparse_round_trip_clears_old_bytes_and_preserves_neighbours(self):
        from scripts.testing.inbox import export_partition, import_partition

        with tempfile.TemporaryDirectory() as tmp:
            disk, data = Path(tmp) / "guest", Path(tmp) / "data"
            size = 2 * MIB + 512
            payload = b"old" + bytes(size - 3)
            disk.write_bytes(b"L" * 512 + payload + b"R" * 512)
            data.write_bytes(b"stale" * 500000)
            with patch("scripts.testing.inbox.partition_range", return_value=(512, size)):
                export_partition(disk, data)
                self.assertEqual(data.read_bytes(), payload)
                with data.open("wb") as stream:
                    stream.seek(size - 3)
                    stream.write(b"new")
                import_partition(disk, data)
                self.assertEqual(disk.read_bytes(), b"L" * 512 + data.read_bytes() + b"R" * 512)
                data.write_bytes(b"short")
                with self.assertRaises(ValueError):
                    import_partition(disk, data)
                self.assertEqual(disk.read_bytes()[-515:], b"new" + b"R" * 512)

    def test_range_uses_reported_sector_and_rejects_truncated_image(self):
        from scripts.testing.inbox import DATA_PARTITION, partition_range

        table = {"sectorsize": 4096, "partitions": [
            {"type": DATA_PARTITION, "start": 2, "size": 3}
        ]}
        with tempfile.TemporaryDirectory() as tmp, patch("scripts.testing.inbox.run") as command:
            command.return_value.stdout = json.dumps({"partitiontable": table})
            disk = Path(tmp) / "guest"
            disk.write_bytes(bytes(5 * 4096))
            self.assertEqual(partition_range(disk, DATA_PARTITION), (8192, 12288))
            disk.write_bytes(bytes(5 * 4096 - 1))
            with self.assertRaisesRegex(ValueError, "outside disk"):
                partition_range(disk, DATA_PARTITION)


if __name__ == "__main__":
    unittest.main()
