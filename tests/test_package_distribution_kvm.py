"""Host tests for the os-test package-distribution VM driver (no VM needed)."""

import contextlib
import io
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import package_distribution_kvm as driver  # noqa: E402
from testing.model import GuestSession, Result, SerialReport  # noqa: E402

RUN_ID = "00112233445566778899aabbccddeeff"
CASE = "package.distribution"


def plan_text(**overrides):
    values = {
        "run_id": RUN_ID,
        "package_id": "org.mochios.hello",
        "payload": "/bin/hello",
        "launch_marker": "hello from mochiOS",
        "v1": "/tmp/test-inbox/hello-1.0.0.mpkg",
        "v1_version": "1.0.0",
        "v2": "/tmp/test-inbox/hello-2.0.0.mpkg",
        "v2_version": "2.0.0",
        "tampered": "/tmp/test-inbox/hello-3.0.0-tampered.mpkg",
    }
    values.update(overrides)
    return driver.build_plan(**values)


def frames(run_id=RUN_ID, status="pass", finish=True):
    records = [
        {"protocol": 1, "run_id": run_id, "event": "begin", "cases": [CASE]},
        {"protocol": 1, "run_id": run_id, "event": "start", "id": CASE},
        {"protocol": 1, "run_id": run_id, "event": "result", "id": CASE,
         "status": status, "detail": "" if status == "pass" else "expected failure",
         "elapsed_ms": 12},
        {"protocol": 1, "run_id": run_id, "event": "end",
         "passed": 1 if status == "pass" else 0, "failed": 0 if status == "pass" else 1},
    ]
    lines = [b"MOCHIOS_TEST_JSON " + json.dumps(record).encode() + b"\n" for record in records]
    if finish:
        lines.append(f"MOCHIOS_TEST_FINISH {run_id} {0 if status == 'pass' else 1}\n".encode())
    return lines


class RunIdTests(unittest.TestCase):
    def test_run_ids_are_32_lowercase_hex_characters(self):
        self.assertEqual(len(driver.new_run_id()), 32)
        self.assertEqual(driver.validate_run_id(RUN_ID), RUN_ID)
        for bad in ("", "ABC", "0" * 32 + "0", "g" * 32, None):
            with self.assertRaises(ValueError):
                driver.validate_run_id(bad)


class PlanTests(unittest.TestCase):
    def test_plan_round_trips_through_the_guest_parser_rules(self):
        parsed = driver.parse_plan(plan_text())
        self.assertEqual(parsed["run_id"], RUN_ID)
        self.assertEqual(parsed["cases"], CASE)
        self.assertEqual(parsed["v2_version"], "2.0.0")

    def test_plan_rejects_newlines_and_empty_values(self):
        with self.assertRaises(ValueError):
            plan_text(launch_marker="hello\nworld")
        with self.assertRaises(ValueError):
            plan_text(package_id="")

    def test_guest_parser_rejects_duplicates_and_malformed_lines(self):
        for text in ("key=1\nkey=2\n", "no separator\n", "Key=value\n", "key=\n"):
            with self.assertRaises(ValueError):
                driver.parse_plan(text)

    def test_inbox_paths_are_unique_and_include_the_plan(self):
        files = driver.inbox_files(["/a/hello-1.mpkg", "/b/hello-2.mpkg"], "/x/plan.conf")
        self.assertEqual(files[driver.PLAN], "/x/plan.conf")
        self.assertEqual(files[f"{driver.INBOX}/hello-1.mpkg"], "/a/hello-1.mpkg")
        with self.assertRaises(ValueError):
            driver.inbox_files(["/a/same.mpkg", "/b/same.mpkg"], "/x/plan.conf")


class WorkdirTests(unittest.TestCase):
    def test_vm_socket_paths_fit_the_unix_limit(self):
        path = driver.short_workdir()
        try:
            self.assertLess(len(str(path / "vnc.sock").encode()), 108)
        finally:
            shutil.rmtree(path, ignore_errors=True)


class PartitionTests(unittest.TestCase):
    TABLE = [
        {"node": "disk1", "start": 2048, "size": 1024,
         "type": "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"},
        {"node": "disk3", "start": 5765120, "size": 524288,
         "type": "6D6F6368-694F-5300-8000-6D5061727402"},
    ]

    def test_gpt_type_matching_ignores_case(self):
        part = driver.find_partition(self.TABLE, driver.DATA_PARTITION)
        self.assertEqual(part["node"], "disk3")
        self.assertIsNone(driver.find_partition(self.TABLE, "00000000-0000-0000-0000-000000000000"))


class SerialTests(unittest.TestCase):
    def session(self):
        return GuestSession(RUN_ID, [{"id": CASE}])

    def test_complete_stream_is_accepted(self):
        session = self.session()
        transport = SerialReport(session)
        accepted = driver.collect(transport, session, frames())
        self.assertEqual(len(accepted), 4)
        self.assertTrue(transport.finished)
        self.assertEqual([result.status for result in session.complete()], ["pass"])

    def test_truncated_stream_is_not_finished(self):
        session = self.session()
        transport = SerialReport(session)
        driver.collect(transport, session, frames()[:-1])
        self.assertFalse(transport.finished)
        self.assertNotEqual(driver.summarize(run_id=RUN_ID, results=session.results,
                                             finished=transport.finished), "pass")

    def test_failed_case_is_not_a_success(self):
        session = self.session()
        transport = SerialReport(session)
        driver.collect(transport, session, frames(status="fail"))
        self.assertTrue(transport.finished)
        self.assertEqual(driver.summarize(run_id=RUN_ID, results=session.complete(),
                                          finished=True), "fail")

    def test_wrong_run_id_is_rejected(self):
        session = self.session()
        transport = SerialReport(session)
        with self.assertRaises(ValueError):
            driver.collect(transport, session, frames(run_id="f" * 32))


class SummaryTests(unittest.TestCase):
    def test_only_complete_all_pass_reports_pass(self):
        passed = [Result(CASE, "pass")]
        self.assertEqual(driver.summarize(run_id=RUN_ID, results=passed, finished=True), "pass")
        self.assertEqual(driver.summarize(run_id=RUN_ID, results=passed, finished=False), "fail")
        self.assertEqual(driver.summarize(run_id=RUN_ID, results=[Result(CASE, "fail")],
                                          finished=True), "fail")
        self.assertEqual(driver.summarize(run_id=RUN_ID, results=[], finished=True), "fail")
        self.assertEqual(driver.summarize(run_id=RUN_ID, results=passed, finished=True,
                                          error="boom"), "error")


class DryRunTests(unittest.TestCase):
    def test_dry_run_validates_the_plan_and_frame_consumer(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(driver.main(["--dry-run", "--run-id", RUN_ID]), 0)
        self.assertIn(RUN_ID, output.getvalue())
        self.assertIn("no VM was started", output.getvalue())

    def test_invalid_run_id_is_an_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(driver.main(["--dry-run", "--run-id", "bad"]), 2)


if __name__ == "__main__":
    unittest.main()
