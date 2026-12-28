import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from subprocess import CompletedProcess

from scripts.testing.recovery import FAULTS, damage_bitmap, run_recovery


class StorageRecoveryTests(unittest.TestCase):
    def test_only_the_bitmap_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture"
            for shift in (0, 2):
                block = 1024 << shift
                data = bytearray(8 * block)
                data[1048] = shift
                data[1080:1084] = bytes.fromhex("53ef0100")
                data[max(2048, block)] = 5
                path.write_bytes(data)
                damage_bitmap(path)
                data[5 * block + 32] = 1
                self.assertEqual(path.read_bytes(), data)

    def test_combined_fault_requires_a_dirty_volume_and_preserves_dirty_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture"
            data = bytearray(8192)
            data[1080:1084] = bytes.fromhex("53ef0100")
            data[2048] = 5
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                damage_bitmap(path, unclean=True)
            self.assertEqual(path.read_bytes(), data)
            data[1082] = 0
            path.write_bytes(data)
            damage_bitmap(path, unclean=True)
            data[5 * 1024 + 32] = 1
            self.assertEqual(path.read_bytes(), data)

    def test_bad_geometry_does_not_extend_or_change_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture"
            for index in (0, 1, 2, 255):
                data = bytearray(4096)
                data[1080:1084] = bytes.fromhex("53ef0100")
                data[2048] = index
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    damage_bitmap(path)
                self.assertEqual(path.read_bytes(), data)

    def test_failed_preparation_keeps_all_reboot_checks_in_report(self):
        from scripts.testing.cli import main
        from scripts.testing.recovery import CASES

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "MOCHIOS_TEST_AUTORUN": "1", "MOCHIOS_TEST_STORAGE_RECOVERY": "1",
        }), patch("scripts.testing.cli.source_state", return_value={}), patch(
            "scripts.testing.kvm.run", return_value=[]
        ), patch("scripts.testing.recovery.prepare_guest_disk", side_effect=RuntimeError("prepare failed")):
            root = Path(tmp)
            (root / "tests").mkdir()
            shutil.copyfile(Path(__file__).with_name("catalog.toml"), root / "tests/catalog.toml")
            image = root / "disk"
            image.touch()
            self.assertEqual(main(root, ["kvm", "--image", str(image)]), 1)
            report = json.loads((root / "out/reports/tests/kvm/latest/result.json").read_text())
            checks = [row for row in report["results"] if row["id"] in CASES]
            self.assertEqual(len(checks), len(set(CASES)))
            self.assertEqual({row["id"] for row in checks}, set(CASES))
            details = {row["id"]: row["detail"] for row in checks}
            for fault in FAULTS:
                self.assertEqual(details[fault], "prepare failed")
                self.assertEqual(details[fault + ".repaired.posix.document-save"],
                                 "required test did not execute")
            self.assertIn("storage.interrupted.storage.checkpoint", details)

    def test_fixture_failure_is_reported_for_each_required_boot(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "scripts.testing.recovery.prepare_guest_disk", side_effect=RuntimeError("prepare failed")
        ):
            directory = Path(tmp)
            results = run_recovery(directory, directory, directory / "base", "a" * 32, 60)
            self.assertEqual([(r.id, r.status, r.detail) for r in results],
                             [(name, "error", "prepare failed") for name in FAULTS])

    def test_debugfs_failure_is_distinct_from_overwrite(self):
        from scripts.testing.recovery import check_interruption

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            disk = work / "disk"
            disk.write_bytes(bytes(2048))
            (work / "seed").write_bytes(b"before")
            restored = work / "restored"
            restored.write_bytes(b"before")
            # A failed debugfs request can exit with 0 and only report on stderr.
            failure = CompletedProcess([], 0, "", "File not found")
            with patch("scripts.testing.recovery.run", return_value=failure):
                with self.assertRaisesRegex(RuntimeError, "cannot read metadata"):
                    check_interruption(disk, work, work)
            self.assertFalse(restored.exists())
            self.assertIn("File not found", (work / "original.log").read_text())

            def overwrite(args, **kwargs):
                if args[2].startswith("dump "):
                    restored.write_bytes(b"after!")
                return CompletedProcess(args, 0, "Type: regular  Size: 6", "")

            with patch("scripts.testing.recovery.run", side_effect=overwrite):
                with self.assertRaisesRegex(RuntimeError, "original content differs"):
                    check_interruption(disk, work, work)

    @unittest.skipUnless(shutil.which("debugfs") and shutil.which("mke2fs"),
                         "requires ext filesystem utilities")
    def test_debugfs_extracts_complete_file_and_rejects_missing_inode(self):
        from scripts.testing.recovery import extract_file, run

        with tempfile.TemporaryDirectory(prefix="disk read ") as tmp:
            work = Path(tmp)
            root = work / "root"
            root.mkdir()
            contents = bytes(range(256)) * 37
            (root / "original").write_bytes(contents)
            disk = work / "disk"
            output = work / "retrieved"
            log = work / "read.log"
            run(["mke2fs", "-q", "-t", "ext4", "-d", root, disk, "16M"])
            extract_file(disk, "/original", output, log)
            self.assertEqual(output.read_bytes(), contents)
            with self.assertRaisesRegex(RuntimeError, "cannot read metadata"):
                extract_file(disk, "/missing", output, log)
            self.assertFalse(output.exists())

    def test_partial_debugfs_output_is_not_a_partial_guest_copy(self):
        from scripts.testing.recovery import extract_file

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            output = work / "partial"

            def short_dump(args, **kwargs):
                if args[2].startswith("dump "):
                    output.write_bytes(bytes(4096))
                return CompletedProcess(args, 0, "Type: regular  Size: 33554432", "")

            with patch("scripts.testing.recovery.run", side_effect=short_dump):
                with self.assertRaisesRegex(RuntimeError, "incomplete dump"):
                    extract_file(work / "disk", "/tmp/.cp-1-2/data", output, work / "stage.log")

    def test_previous_staging_file_does_not_prove_this_copy_started(self):
        from scripts.testing.recovery import check_interruption

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "disk").write_bytes(bytes(2048))
            (work / "seed").write_bytes(b"before")
            (work / "source").write_bytes(b"a" * 4096)

            def inspect(args, **kwargs):
                if args[2].startswith("stat "):
                    size = 6 if "recovery-original" in args[2] else 4096
                    return CompletedProcess(args, 0, f"Type: regular  Size: {size}", "")
                if args[2].startswith("dump /tmp/recovery-original "):
                    (work / "restored").write_bytes(b"before")
                if args[2].startswith("dump /tmp/.cp-1-2/data "):
                    (work / "partial").write_bytes(b"b" * 4096)
                return CompletedProcess(args, 0, "123 .cp-1-2\n")

            with patch("scripts.testing.recovery.run", side_effect=inspect):
                with self.assertRaisesRegex(RuntimeError, "no partially copied file"):
                    check_interruption(work / "disk", work, work)
                (work / "source").write_bytes(b"b" * 4096)
                check_interruption(work / "disk", work, work)

    def test_offline_repair_refuses_manual_intervention_or_data_loss(self):
        from scripts.testing.recovery import check_repaired

        for status in (0, 1, 4):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                seed = work / "seed"
                seed.write_bytes(b"original")
                def read_changed(partition, path, output, log):
                    output.write_bytes(b"changed")
                with patch("scripts.testing.recovery.subprocess.run",
                           return_value=CompletedProcess([], status, "", "")), patch(
                    "scripts.testing.recovery.run"
                ) as inspect, patch("scripts.testing.recovery.extract_file", side_effect=read_changed), patch(
                    "scripts.testing.recovery.run_guest"
                ) as boot:
                    reason = "repair failed" if status == 4 else "changed the original"
                    with self.assertRaisesRegex(RuntimeError, reason):
                        check_repaired(work, work, work / "raw", work / "data", seed, "a"*32, 60)
                    boot.assert_not_called()
                    if status == 4:
                        inspect.assert_not_called()
                    else:
                        self.assertEqual(inspect.call_args_list[0].args[0][:2], ["e2fsck", "-fn"])

    def test_protected_guest_must_leave_every_data_byte_intact(self):
        from scripts.testing.recovery import check_protection

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            data = work / "data"
            data.write_bytes(b"original")
            with patch("scripts.testing.recovery.read_back") as read_back:
                check_protection(work, work / "base.raw", data)
                read_back.side_effect = lambda _, raw, path: path.write_bytes(b"originaL")
                with self.assertRaisesRegex(RuntimeError, "protected boot changed"):
                    check_protection(work, work / "base.raw", data)

    @unittest.skipUnless(shutil.which("qemu-img") and shutil.which("qemu-io"),
                         "requires QEMU disk utilities")
    def test_read_back_includes_overlay_and_backing_only_inside_data(self):
        from scripts.testing.recovery import read_back, run

        with tempfile.TemporaryDirectory(prefix="data, overlay ") as tmp:
            work = Path(tmp)
            base, overlay, data = work / "base", work / "disk.qcow2", work / "data"
            base.write_bytes(b"x" * 65536 + b"a" * 131072 + b"y" * 65536)
            data.write_bytes(b"z" * 131072)
            run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "raw", "-b", base, overlay])
            run(["qemu-io", "-f", "qcow2", "-c", "write -P 0x62 65536 4096", overlay])
            with patch("scripts.testing.recovery.partition_range", return_value=(65536, 131072)):
                read_back(work, base, data)
            full = work / "full"
            run(["qemu-img", "convert", "-O", "raw", overlay, full])
            self.assertEqual(data.read_bytes(), full.read_bytes()[65536:196608])
            self.assertEqual(data.read_bytes(), b"b" * 4096 + b"a" * 126976)

    def test_power_cut_diagnosis_distinguishes_leaks_from_counter_damage(self):
        from scripts.testing.recovery import allocation_diagnosis

        for result, output, expected in [
            (0, "", "Unclean"),
            (0, "Free blocks count wrong (22219, counted=22220).\nFix? no", "Errors"),
            (4, "Block bitmap differences:  -10571", "Unclean"),
            (4, "Block bitmap differences:  -10571\nFree blocks count wrong (1, counted=2).", "Errors"),
            (4, "Free inodes count wrong for group #0", "Errors"),
            (4, "Group 0 block bitmap does not match checksum.", "Errors"),
        ]:
            with self.subTest(output=output):
                self.assertEqual(allocation_diagnosis(CompletedProcess([], result, output, "")), expected)
        for status in (1, 4, 8):
            with self.assertRaisesRegex(RuntimeError, "inconclusive"):
                allocation_diagnosis(CompletedProcess([], status, "unrecognized failure", ""))

    def test_diagnosis_must_match_this_boot_exactly_once(self):
        from scripts.testing.recovery import check_diagnosis

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            record = "MOCHIOS_STORAGE_REASON abc Errors\n"
            for text in ("", record * 2, record.replace("abc", "old"), record.replace("Errors", "Unclean")):
                (work / "serial.log").write_text(text)
                with self.assertRaisesRegex(RuntimeError, "expected Errors"):
                    check_diagnosis(work, "abc", "Errors")
            (work / "serial.log").write_text("kernel: start\n" + record)
            check_diagnosis(work, "abc", "Errors")

    def test_mixed_bitmap_damage_cannot_be_classified_as_an_orphan_only(self):
        from scripts.testing.recovery import allocation_diagnosis

        for delta in ("-10571 +10572", "-10571\nInode bitmap differences: +5",
                      "-10571\nBlock bitmap differences: +123", "-unrecognized"):
            with self.subTest(delta=delta), self.assertRaisesRegex(RuntimeError, "inconclusive"):
                allocation_diagnosis(CompletedProcess([], 4, "Block bitmap differences:  " + delta, ""))

    def test_interrupted_serial_records_still_require_the_matching_run(self):
        from scripts.testing.model import SerialReport
        from scripts.testing.recovery import check_diagnosis

        sample = (b"[memory] tick=5332 usable_pages=481418 free_pages=379357 "
                  b"heap_bytes=29085696 recycled=0 largest_run=371233 exhausted=0 "
                  b"contiguous_failed=0\n")
        record = (SerialReport.RECORD + b'{"protocol":1,"run_id":"abc","event":"result",'
                  b'"id":"storage.checkpoint","status":"pass"}\n')
        for cut in range(1, len(record)):
            data = (record[:cut] + sample + record[cut:]).decode()
            self.assertTrue(SerialReport.has_event(data, "abc", "result", "storage.checkpoint", status="pass"))
            self.assertFalse(SerialReport.has_event(data, "old", "result", "storage.checkpoint", status="pass"))
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            record = b"MOCHIOS_STORAGE_REASON abc Errors\n"
            for cut in range(1, len(record)):
                (work / "serial.log").write_bytes(record[:cut] + sample + record[cut:])
                check_diagnosis(work, "abc", "Errors")
