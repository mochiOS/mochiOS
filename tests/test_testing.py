import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.testing.evidence import save
from scripts.testing.model import GuestSession, Result, SerialReport, catalog, decode_frame
from scripts.testing.process import command
from scripts.testing.qmp import Frame


class TrialBootTests(unittest.TestCase):
    def test_host_confirmation_never_changes_the_reboot_image(self):
        from scripts.testing.trial import MIB, verify_state
        from subprocess import CompletedProcess

        def confirm(args, **kwargs):
            self.assertEqual(args[1].read_bytes(), b"B" * MIB)
            args[1].write_bytes(b"confirmed by host")
            return CompletedProcess(args, 0)

        with tempfile.TemporaryDirectory() as tmp:
            disk = Path(tmp) / "disk.img"
            disk.write_bytes(b"A" * MIB + b"B" * MIB)
            copy = Path(tmp) / "state"
            with patch("scripts.testing.trial.partition_range", return_value=(MIB, MIB)), \
                 patch("scripts.testing.trial.subprocess.run", side_effect=confirm):
                with self.assertRaisesRegex(RuntimeError, "left B pending"):
                    verify_state(disk, copy, "confirm")
            self.assertEqual(disk.read_bytes(), b"A" * MIB + b"B" * MIB)

    def test_corrupt_state_is_not_a_successful_confirmation(self):
        from scripts.testing.trial import MIB, verify_state
        from subprocess import CompletedProcess

        with tempfile.TemporaryDirectory() as tmp:
            disk = Path(tmp) / "disk.img"
            disk.write_bytes(bytes(MIB))
            failure = CompletedProcess([], 1, stderr="boot-state load failed")
            with patch("scripts.testing.trial.partition_range", return_value=(0, MIB)), \
                 patch("scripts.testing.trial.subprocess.run", return_value=failure):
                with self.assertRaisesRegex(RuntimeError, "boot-state load failed"):
                    verify_state(disk, Path(tmp) / "copy", "confirm")


class ProtocolTests(unittest.TestCase):
    def test_autorun_plan_preserves_inventory_and_rejects_extra_fields(self):
        from scripts.testing.kvm import guest_plan
        nonce = "a" * 32
        cases = [{"id": "native.identity"}, {"id": "posix.fd-sharing"}]
        self.assertEqual(guest_plan(nonce, cases),
                         f"run_id={nonce}\ncases=native.identity,posix.fd-sharing\n")
        for invalid in ([], cases * 2, [{"id": "one,two"}], [{"id": "a\nb=c"}]):
            with self.assertRaises(ValueError):
                guest_plan(nonce, invalid)
        with self.assertRaises(ValueError):
            guest_plan(nonce + "\n", cases)

    def session(self):
        return GuestSession("run", [{"id": "first"}, {"id": "second"}])

    def event(self, name, **fields):
        return dict(protocol=1, run_id="run", event=name, **fields)

    def finish_case(self, session, name, status="pass"):
        session.accept(self.event("start", id=name))
        session.accept(self.event("result", id=name, status=status, elapsed_ms=1, detail=""))

    def test_requires_complete_exact_inventory_and_preserves_failure(self):
        session = self.session()
        session.accept(self.event("begin", cases=["first", "second"]))
        self.finish_case(session, "first")
        self.finish_case(session, "second", "fail")
        session.accept(self.event("end", passed=1, failed=1))
        self.assertEqual([r.status for r in session.complete()], ["pass", "fail"])

    def test_missing_summary_or_case_is_not_success(self):
        session = self.session()
        session.accept(self.event("begin", cases=["first", "second"]))
        self.finish_case(session, "first")
        with self.assertRaises(ValueError): session.complete()
        with self.assertRaises(ValueError): session.accept(self.event("end", passed=1, failed=0))

    def test_rejects_wrong_nonce_version_order_skip_and_duplicate(self):
        for frame in [self.event("begin", cases=[]), dict(protocol=1,run_id="old",event="begin"),
                      dict(protocol=True,run_id="run",event="begin")]:
            with self.assertRaises(ValueError): self.session().accept(frame)
        session = self.session()
        session.accept(self.event("begin", cases=["first", "second"]))
        with self.assertRaises(ValueError): session.accept(self.event("start", id="second"))
        session.accept(self.event("start", id="first"))
        with self.assertRaises(ValueError): session.accept(self.event("result", id="first", status="skip", elapsed_ms=0, detail=""))
        with self.assertRaises(ValueError): session.accept(self.event("result", id="first", status="pass", elapsed_ms=10**400, detail=""))
        with self.assertRaises(ValueError): session.accept(self.event("start", id="first"))

    def test_rejects_forged_summary_and_trailing_results(self):
        session = self.session()
        session.accept(self.event("begin", cases=["first", "second"]))
        self.finish_case(session, "first")
        self.finish_case(session, "second", "fail")
        with self.assertRaises(ValueError): session.accept(self.event("end", passed=2, failed=0))
        session.accept(self.event("end", passed=1, failed=1))
        with self.assertRaises(ValueError): session.accept(self.event("start", id="first"))

    def test_rejects_duplicate_json_truncation_and_size_overflow(self):
        for raw in [b'{"a":1,"a":2}\n',b'{}',b'x'*65537+b'\n',b'[]\n']:
            with self.assertRaises(ValueError): decode_frame(raw)

    def test_serial_memory_sample_during_frame(self):
        sample = (b"[memory] tick=5332 usable_pages=481418 free_pages=379357 "
                  b"heap_bytes=29085696 recycled=0 largest_run=371233 exhausted=0 "
                  b"contiguous_failed=0\n")
        record = SerialReport.RECORD + b'{"elapsed_ms":338}\n'
        for cut in range(1, len(record)):
            report = SerialReport(self.session())
            self.assertEqual(list(report.lines(record[:cut] + sample[:30])), [])
            self.assertEqual(list(report.lines(sample[30:] + record[cut:])), [record])
        report = SerialReport(self.session())
        broken = record[:-3] + b"[memory] invalid\n"
        with self.assertRaises(ValueError):
            report.accept_line(next(report.lines(broken)))
        with self.assertRaises(ValueError):
            list(report.lines(b"x" * 65569))

    def test_serial_completion_requires_the_exact_run_and_result(self):
        session = self.session()
        transport = SerialReport(session)
        self.assertIsNone(transport.accept_line(b"service: ready\n"))
        def send(event):
            return transport.accept_line(transport.RECORD + json.dumps(event).encode() + b"\n")
        send(self.event("begin", cases=["first", "second"]))
        for name, status in [("first", "pass"), ("second", "fail")]:
            send(self.event("start", id=name))
            send(self.event("result", id=name, status=status, elapsed_ms=1, detail=""))
        with self.assertRaises(ValueError): transport.accept_line(b"MOCHIOS_TEST_FINISH run 1\n")
        send(self.event("end", passed=1, failed=1))
        self.assertFalse(transport.finished)
        for invalid in [b"run 0\n", b"other 1\n", b"run 1", b"run 1 extra\n"]:
            with self.assertRaises(ValueError): transport.accept_line(transport.FINISH + invalid)
        transport.accept_line(transport.FINISH + b"run 1\n")
        self.assertTrue(transport.finished)
        with self.assertRaises(ValueError): send(self.event("start", id="first"))
        with self.assertRaises(ValueError): transport.accept_line(transport.FINISH + b"run 1\n")


class ExecutionTests(unittest.TestCase):
    def test_host_exit_status_timeout_and_output_limit(self):
        import os
        import sys
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            for source, expected in [("raise SystemExit(3)", "fail"), ("import time;time.sleep(10)", "error"), ("print('ok')", "pass")]:
                timeout = .1 if expected == "error" else 5
                result = command({"id":"probe", "timeout":timeout, "command":[sys.executable,"-c",source]}, path, path, os.environ.copy())
                self.assertEqual(result.status, expected)
            result = command({"id":"overflow", "timeout":10,"command":[sys.executable,"-c","import os;os.write(1,b'x'*(17*1024*1024))"]},path,path,os.environ.copy())
            self.assertEqual(result.status,"error")
            self.assertIn("log limit",result.detail)

    def test_missing_program_is_error(self):
        import os
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)
            result=command({"id":"missing","timeout":1,"command":["/nonexistent/mochios-test"]},path,path,os.environ.copy())
            self.assertEqual(result.status,"error")

    def test_report_empty_and_incomplete_runs_do_not_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"run";path.mkdir()
            report={"mode":"kvm"}
            save(path,report,[])
            self.assertEqual(json.loads((path/"result.json").read_text())["status"],"fail")
            save(path,report,[Result("required","error",detail="missing")])
            self.assertIn('errors="1"',(path/"junit.xml").read_text())
            save(path,report,[Result("binary-stderr","fail",detail="oops\0\x1b")])
            from xml.etree import ElementTree
            self.assertEqual(ElementTree.parse(path/"junit.xml").find("testcase/failure").text,"oops\ufffd\ufffd")

    def test_catalog_requires_both_plans_and_valid_timeouts(self):
        root=Path(__file__).resolve().parents[1]
        plan=catalog(root/"tests/catalog.toml")
        self.assertTrue(plan["guest"])
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bad.toml"
            for invalid in [
                "version=1\nhost=[]\nguest=[]\n",
                "version=true\n",
                "version=1\nhost=[1]\n",
                'version=1\n[[host]]\nid=2\ntimeout=1\ncommand=["true"]\n',
                'version=1\n[[host]]\nid="probe"\ntimeout=true\ncommand=["true"]\n',
            ]:
                path.write_text(invalid)
                with self.assertRaises(ValueError):
                    catalog(path)

    def test_launcher_waits_for_a_populated_dock(self):
        def frame(icons, launcher=False):
            data = bytearray([150] * (200 * 100 * 3))
            for x in icons:
                i = (96 * 200 + x) * 3
                data[i:i+3] = bytes(3)
            if launcher:
                for y in range(10, 60):
                    i = (y * 200 + 44) * 3
                    data[i:i+112*3] = bytes([255]*112*3)
                for y in (11, 15):
                    i = (y * 200 + 47) * 3
                    data[i:i+106*3] = bytes([80]*106*3)
            return Frame(b"P6\n200 100\n255\n" + data)

        self.assertFalse(frame([]).desktop())
        self.assertFalse(frame([100]).desktop())
        self.assertTrue(frame([92, 100, 108]).desktop())
        self.assertFalse(frame([92, 100, 108], launcher=True).desktop())

    def test_launcher_requires_a_new_centered_panel_and_dimmed_desktop(self):
        def scene(background, panel=None, right=156, field=True):
            pixels = bytearray([background] * (200 * 100 * 3))
            if panel is not None:
                for y in range(10, 60):
                    i = (y * 200 + 44) * 3
                    pixels[i:i+(right-44)*3] = bytes([panel] * (right-44)*3)
                if field:
                    for y in (11, 15):
                        i = (y * 200 + 47) * 3
                        pixels[i:i+106*3] = bytes([140]*106*3)
            # A bright spot at the legacy probe must not determine the result.
            i = (13 * 200 + 50) * 3
            pixels[i:i+3] = bytes([255]*3)
            return Frame(b"P6\n200 100\n255\n" + pixels)

        desktop = scene(160)
        for panel in (34, 250):
            self.assertTrue(scene(90, panel).launcher(desktop))
            self.assertFalse(scene(90, panel, field=False).launcher(desktop))
            self.assertFalse(scene(90, panel, 130).launcher(desktop))
            self.assertFalse(scene(160, panel).launcher(desktop))
        self.assertFalse(scene(90).launcher(desktop))
        self.assertFalse(scene(0).launcher(desktop))

    def test_malformed_frames_cannot_be_used_as_gui_evidence(self):
        for data in [b"",b"P6\n1 1\n255\n",b"P6\n99999 1\n255\nabc"]:
            with self.assertRaises(ValueError): Frame(data)

    def test_bad_catalog_creates_a_failed_report_instead_of_leaving_latest_pass(self):
        from scripts.testing.cli import main
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary);(path/"tests").mkdir()
            (path/"tests/catalog.toml").write_text("version=1\nhost=[]\nguest=[]\n")
            self.assertEqual(main(path,["host"]),1)
            self.assertEqual(json.loads((path/"out/reports/tests/host/latest/result.json").read_text())["status"],"fail")

    def test_image_build_failure_records_unexecuted_guest_cases(self):
        from scripts.testing.cli import main
        with tempfile.TemporaryDirectory() as temporary, patch("scripts.testing.cli.source_state",return_value={}), patch("scripts.testing.cli.command",return_value=Result("build.image","fail",detail="compiler error")):
            path=Path(temporary);(path/"tests").mkdir()
            (path/"tests/catalog.toml").write_text('version=1\n[[host]]\nid="host"\ntimeout=1\ncommand=["true"]\n[[guest]]\nid="required"\ntimeout=1\n')
            self.assertEqual(main(path,["kvm","--build"]),1)
            result=json.loads((path/"out/reports/tests/kvm/latest/result.json").read_text())
            self.assertEqual(result["status"],"fail")
            self.assertEqual({r["id"]:r["status"] for r in result["results"]},{"build.image":"fail","runner.infrastructure":"error","required":"error"})

    def test_kvm_preflight_failure_keeps_all_required_cases_failed(self):
        from scripts.testing.kvm import run
        with tempfile.TemporaryDirectory() as temporary, patch("scripts.testing.kvm.VM",side_effect=OSError("KVM unavailable")) as create_vm:
            path=Path(temporary)
            results=run(path,path,path/"disk",[{"id":"required","timeout":1}],"run",1)
            self.assertEqual({r.id:r.status for r in results},{"kvm.infrastructure":"error","required":"error"})
            create_vm.assert_called_once()
            self.assertEqual(results[0].detail,"KVM unavailable")

    def test_interrupted_kvm_run_still_closes_the_owned_vm(self):
        from scripts.testing.kvm import run
        from unittest.mock import Mock
        vm=Mock();vm.boot.side_effect=KeyboardInterrupt()
        with tempfile.TemporaryDirectory() as temporary, patch("scripts.testing.kvm.VM",return_value=vm):
            path=Path(temporary)
            with self.assertRaises(KeyboardInterrupt):run(path,path,path/"disk",[{"id":"required","timeout":1}],"run",1)
            vm.close.assert_called_once()

    def test_case_failure_detail_is_not_a_kernel_panic(self):
        import time
        from unittest.mock import Mock
        from scripts.testing.kvm import VM
        vm = VM.__new__(VM)
        vm.process = Mock()
        vm.process.poll.return_value = None
        vm.started = time.monotonic()
        vm.deadline = vm.started + 10
        vm.details = {"stages": {}}
        vm.serial = Mock(return_value='MOCHIOS_TEST_JSON {"detail":"panicked at assertion"}\n')
        vm.check()
        vm.serial.return_value = 'kernel panic: assertion\n'
        with self.assertRaises(RuntimeError):
            vm.check()



if __name__ == "__main__":
    unittest.main()
