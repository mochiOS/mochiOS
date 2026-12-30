"""Regression tests for the two-guest distribution driver's msh protocol."""
import importlib.util
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/tests/package-distribution-kvm.py"
spec = importlib.util.spec_from_file_location("distribution_builder", SCRIPT)
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


class BuilderTests(unittest.TestCase):
    def test_default_update_requires_new_code_and_observable_change(self):
        options = driver.parse_options([])
        self.assertIn("/tmp/hello-update.c", options.update_command)
        plan = driver.default_plan(update_marker=options.update_marker)
        checks = {check.name: check for check in plan["build-v2"]}
        for name in ("binary.changed", "binary.reproducible"):
            self.assertFalse(checks[name].evaluate(False)[0])
        for stage in ("update-v2", "reject-tampered"):
            check = next(c for c in plan[stage] if c.name == "updated.output")
            self.assertFalse(check.evaluate("hello from mochiOS")[0])
            self.assertTrue(check.evaluate("updated hello from mochiOS")[0])

    def test_installed_digest_must_follow_the_accepted_version(self):
        first, second, other = "1" * 64, "2" * 64, "3" * 64
        plan = driver.default_plan(initial_payload_sha256=first, payload_sha256=second)
        for stage, expected in (("install-v1", first), ("update-v2", second),
                                ("reject-tampered", second)):
            check, = [c for c in plan[stage] if c.name == "installed.sha256"]
            for actual in (first, second, other, None):
                with self.subTest(stage=stage, actual=actual):
                    self.assertEqual(check.evaluate(actual)[0], actual == expected)

    def test_missing_payload_never_reuses_previous_capture(self):
        def dump(data, commands):
            _, path, target = commands[0].split()
            if path == "/bin/installed":
                Path(target).write_bytes(b"current")
            elif path == "/bin/empty":
                Path(target).touch()
            return SimpleNamespace(stdout="", stderr="")

        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(driver, "snapshot_partition"),
            patch.object(driver, "debugfs", side_effect=dump),
        ):
            driver.installed_digest(None, work, "disk", "/bin/installed")
            for path in ("/bin/missing", "/bin/empty"):
                with self.subTest(path=path), self.assertRaisesRegex(RuntimeError, "could not dump"):
                    driver.installed_digest(None, work, "disk", path)
            self.assertEqual(list(Path(work).iterdir()), [])

    def setup_stage(self, stage, options):
        run = driver.DistributionRun("prerequisites")
        driver.attach_run_values(run, options, options.launch_marker)
        run.payload_sha256 = "2" * 64
        for prior in driver.STAGES[:driver.STAGES.index(stage)]:
            run.begin(prior, [driver.Check("ready", "equals", True)])
            run.observe("ready", True)
            self.assertEqual(run.finish(), "pass")
        return run

    def test_failed_update_prerequisites_prevent_launch(self):
        options = driver.parse_options([])
        for stage, exit_code, reason, digest, failure in (
            ("update-v2", 1, "", "2", "update.exit"),
            ("update-v2", 0, "", "1", "installed.sha256"),
            ("reject-tampered", 0, "", "2", "update.exit"),
            ("reject-tampered", 5, "wrong reason", "2", "update.output"),
            ("reject-tampered", 5, "package contents do not match the signed manifest",
             "3", "installed.sha256"),
        ):
            with self.subTest(stage=stage, failure=failure), patch.object(driver.sys, "stderr"):
                run = self.setup_stage(stage, options)
                console = Mock()
                output = SimpleNamespace(exit_code=exit_code, text=reason)

                def verify():
                    run.require("installed.sha256", digest * 64)

                with self.assertRaisesRegex(RuntimeError, failure):
                    driver.execute_stage(run, stage, lambda: driver.verify_update(
                        run, output, verify, console, options))
                console.run.assert_not_called()
                report = run.report()
                current = report["stages"][driver.STAGES.index(stage)]
                checks = {c["name"]: c for c in current["checks"]}
                self.assertFalse(checks[failure]["ok"])
                self.assertEqual(checks["update.exit"]["ok"], failure != "update.exit")
                self.assertEqual(checks["launch.exit"]["detail"], "missing observation")
                self.assertEqual(report["stages"][-1]["status"], "skipped")
                self.assertEqual(report["status"], "fail")

    def test_verifier_exception_keeps_successful_prerequisites(self):
        options = driver.parse_options([])
        run = self.setup_stage("update-v2", options)
        console = Mock()

        def verify():
            run.require("list.exit", 0)
            driver.installed_entry("[", options.package_id)

        with patch.object(driver.sys, "stderr"), self.assertRaises(ValueError):
            driver.execute_stage(run, "update-v2", lambda: driver.verify_update(
                run, SimpleNamespace(exit_code=0), verify, console, options))
        console.run.assert_not_called()
        current = run.report()["stages"][driver.STAGES.index("update-v2")]
        self.assertEqual(current["status"], "fail")
        checks = {c["name"]: c for c in current["checks"]}
        self.assertTrue(checks["update.exit"]["ok"])
        self.assertTrue(checks["list.exit"]["ok"])
        self.assertEqual(checks["launch.exit"]["detail"], "missing observation")

    def test_failed_stage_stops_before_followup_work(self):
        options = driver.parse_options([])
        run = driver.DistributionRun("missing")
        driver.attach_run_values(run, options, options.launch_marker)
        with patch.object(driver.sys, "stderr"), self.assertRaisesRegex(RuntimeError, "build-v1"):
            driver.execute_stage(run, "build-v1", lambda: None)
        self.assertEqual(run.stages[0].status, "fail")
        self.assertTrue(all(stage.status == "skipped" for stage in run.stages[1:]))

    def test_custom_build_is_not_replaced_by_sample(self):
        options = driver.parse_options(["--build-command", "/bin/cc -o /tmp/hello app.c"])
        self.assertIsNone(options.update_command)
        self.assertIsNone(options.update_marker)

    def test_repack_checks_do_not_shadow_package_digest(self):
        digest = "b" * 64
        plan = driver.default_plan(previous_sha256="a" * 64, payload_sha256="c" * 64)
        checks = [*plan["build-v2"], *driver.repack_checks(digest)]
        names = [check.name for check in checks]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("mpkg.sha256", names)
        for name in ("injected.sha256", "repacked.sha256"):
            check = checks[names.index(name)]
            self.assertTrue(check.evaluate(digest)[0])
            self.assertFalse(check.evaluate("d" * 64)[0])

    def test_custom_output_used_by_compiler_and_sync(self):
        options = driver.parse_options(["--binary-path", "/tmp/app"])
        self.assertIn(" -o /tmp/app ", options.build_command)
        self.assertEqual(options.sync_command, "/system/bin/sync /tmp/app")

    def test_flush_error_resumes_guest_without_reading_disk(self):
        vm = Mock()
        vm.qmp.command.side_effect = [None, "no such drive", None]
        with patch.object(driver, "export_partition") as export:
            with self.assertRaisesRegex(RuntimeError, "disk flush failed"):
                driver.snapshot_partition(vm, driver.DATA_PARTITION, "copy", "image")
            export.assert_not_called()
        vm.qmp.command.assert_called_with("cont")

    def run_steps(self, statuses, output="hello from mochiOS, Test"):
        def export(data, path, destination):
            destination.write_text(output)
            return destination

        self.console = Mock()
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(driver, "snapshot_partition"),
            patch.object(driver, "wait_for_build_output"),
            patch.object(driver, "debugfs_export", side_effect=export),
            patch.object(driver.secrets, "token_hex", return_value="current"),
            patch.object(driver.time, "sleep"),
            patch.object(driver, "run", side_effect=[SimpleNamespace(stdout=s) for s in statuses])
        ):
            return driver.build_in_terminal(self.console, work, driver.parse_options([]), "image")

    def test_nonzero_compiler_cannot_run_stale_binary(self):
        with self.assertRaisesRegex(RuntimeError, "exited 127"):
            self.run_steps(["current-0-end\n", "current-127-end\n"])
        self.assertEqual(self.console.type_text.call_count, 4)

    def test_stale_or_partial_markers_are_not_success(self):
        with self.assertRaisesRegex(RuntimeError, "exited 2"):
            self.run_steps(["old-0-end\n", "current-0", "current-2-end\n"])
        self.assertEqual(self.console.type_text.call_count, 2)

    def test_sync_and_program_output_are_required(self):
        with self.assertRaisesRegex(RuntimeError, "sync .* exited 1"):
            self.run_steps(["current-0-end\n"] * 3 + ["current-1-end\n"])
        with self.assertRaisesRegex(RuntimeError, "output did not match"):
            self.run_steps(["current-0-end\n"] * 3, "wrong program")
        build, program, sync = self.run_steps(["current-0-end\n"] * 4)
        self.assertEqual((build.exit_code, sync.exit_code), (0, 0))
        self.assertIn("hello from mochiOS", program.text)

    def test_success_without_output_never_reuses_previous_program(self):
        with self.assertRaisesRegex(RuntimeError, "/tmp/hello-current .*exited 127"):
            self.run_steps(["current-0-end\n"] * 2 + ["current-127-end\n"])
        commands = [c.args[0] for c in self.console.type_text.call_args_list]
        self.assertIn("-o /tmp/hello-current ", commands[2])
        self.assertTrue(commands[4].startswith("/tmp/hello-current > "))

    def test_wait_for_nonempty_output_at_this_build_path(self):
        vm = Mock()
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(driver, "snapshot_partition") as snapshot,
            patch.object(driver.time, "sleep"),
            patch.object(driver, "run", side_effect=[
                SimpleNamespace(stdout=""), SimpleNamespace(stdout="Size: 0"),
                SimpleNamespace(stdout="Size: 1492"),
            ]) as stat,
        ):
            driver.wait_for_build_output(vm, work, "disk", "/tmp/app-current", 5)
        self.assertEqual(snapshot.call_count, 3)
        for call in stat.call_args_list:
            self.assertIn("stat /tmp/app-current", call.args[0])

class GuestSetupTests(unittest.TestCase):
    def test_setup_precedes_terminal_and_does_not_supply_credentials(self):
        vm = Mock()
        vm.boot.side_effect = lambda on_setup: on_setup()
        with patch.object(driver, "wait_for_operator") as wait, patch.object(driver.sys, "stderr"):
            wait.side_effect = lambda *args: vm.terminal.assert_not_called()
            driver.terminal_console(vm, "A", interactive=True)
        wait.assert_called_once_with(vm, vm.deadline)
        vm.terminal.assert_called_once_with()
        vm.qmp.key.assert_not_called()

    def test_preconfigured_guest_does_not_pause_for_setup(self):
        vm = Mock()
        driver.terminal_console(vm, "B")
        vm.boot.assert_called_once_with(on_setup=None)
        vm.terminal.assert_called_once_with()

    def test_inbox_hash_is_read_from_guest_data(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(driver, "export_partition"):
            disk = Path(tmp) / "disk.img"
            package = Path(tmp) / "source.mpkg"
            package.write_bytes(b"published package")
            files = {"/tmp/sample.mpkg": package}
            def dump(data, guest, target):
                target.write_bytes(b"stale package")
                return target
            with patch.object(driver, "debugfs_export", side_effect=dump):
                with self.assertRaisesRegex(RuntimeError, "read-back mismatch"):
                    driver.verify_inbox(disk, files)


class GuestListingTests(unittest.TestCase):
    def test_default_console_does_not_answer_serial_messages(self):
        vm = Mock()
        driver.GuestConsole(vm, "B")
        vm.serial.assert_not_called()
        with patch.object(driver.sys, "stderr"), self.assertRaises(SystemExit):
            driver.parse_options(["--consent-pattern", "approve"])

    def test_capture_requires_exact_fresh_marker_and_successful_writer(self):
        for marker in ("old-0 0-end\n", "new-0-end\n", "new-0 0-end", "new-0 0-end\nextra"):
            self.assertIsNone(driver.pipeline_status(marker, "new"))
        for marker in ("new-0 1-end\n", "new-256 0-end\n"):
            with self.assertRaises(RuntimeError):
                driver.pipeline_status(marker, "new")
        self.assertEqual(driver.pipeline_status("new-5 0-end\n", "new"), 5)
        self.assertEqual(driver.pipeline_status("new-0 0-end\n", "new"), 0)

    def test_wait_for_capture_before_status_and_preserve_silent_exit(self):
        terminal = Mock()
        events = []
        terminal.type_text.side_effect = events.append

        def read(argv, **kwargs):
            events.append(argv[2])
            if argv[2].startswith("stat "):
                return SimpleNamespace(stdout="" if len(events) == 2 else "Size: 0")
            return SimpleNamespace(stdout="fresh-0 0-end\n")

        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(driver.secrets, "token_hex", return_value="fresh"),
            patch.object(driver, "snapshot_partition"),
            patch.object(driver.time, "sleep"),
            patch.object(driver, "run", side_effect=read),
            patch.object(driver, "debugfs", side_effect=lambda data, cmds: Path(cmds[0].split()[-1]).touch()),
        ):
            result = driver.Consumer(terminal, work, "layout").run("/bin/silent", 10)
        self.assertEqual(events[1:3], ["stat /tmp/result-fresh.out"] * 2)
        self.assertTrue(events[3].startswith("echo fresh-"))
        self.assertEqual((result.exit_code, result.text), (0, ""))

    def test_missing_capture_never_queues_status_command(self):
        terminal = Mock()
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(driver.time, "monotonic", side_effect=[0, 0, 11]),
            patch.object(driver.time, "sleep"),
            patch.object(driver, "snapshot_partition"),
            patch.object(driver, "capture_size", return_value=None),
            self.assertRaisesRegex(TimeoutError, "never opened"),
        ):
            driver.Consumer(terminal, work, "layout").run("/bin/slow", 10)
        terminal.type_text.assert_called_once()

    def test_partial_marker_timeout_reports_sizes_without_contents(self):
        terminal = Mock()
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(driver.time, "monotonic", side_effect=[0, 0, 1, 2, 11]),
            patch.object(driver.time, "sleep"),
            patch.object(driver, "snapshot_partition"),
            patch.object(driver, "capture_size", side_effect=[0, 76, 4]),
            patch.object(driver, "run", return_value=SimpleNamespace(stdout="oops")),
            self.assertRaisesRegex(TimeoutError, "output bytes=76, status bytes=4") as error,
        ):
            driver.Consumer(terminal, work, "layout").run("/bin/slow", 10)
        self.assertNotIn("oops", str(error.exception))
        self.assertEqual(terminal.type_text.call_count, 2)

    def test_invalid_consumer_arguments(self):
        for option, value in (("--ls", "/bin/ls;exit"), ("--inbox", "/tmp/../bin"),
                              ("--payload-path", "/bin/app|cat"), ("--package-id", "app;exit")):
            with self.subTest(option=option), patch.object(driver.sys, "stderr"), self.assertRaises(SystemExit):
                driver.parse_options([option, value])

    def test_no_input_queued_without_operator(self):
        terminal = Mock()
        with patch.object(driver.sys, "stdin") as stdin, self.assertRaises(RuntimeError):
            stdin.isatty.return_value = False
            driver.Consumer(terminal, None, None).run("sudo pkg list", 1, authenticate=True)
        terminal.type_text.assert_not_called()

    def test_only_complete_listing_can_prove_removal(self):
        row = '{"package_id":"app","version":"2","installed":true}'
        for text in ("{}", "[log] status", "[" + row, "[{}]", "[]\n[]",
                     "[false]", "[" + row + "," + row + "]", "[]broken"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                driver.installed_entry(text, "app")
        self.assertIsNone(driver.installed_entry("[log] status\r\n[]\r\n", "app"))
        listing = "pkg list --json\r\n[\r\n  " + row + "\r\n]\r\n"
        self.assertEqual(driver.installed_entry(listing, "app")["version"], "2")
