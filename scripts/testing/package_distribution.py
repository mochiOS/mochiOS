"""State machine and evidence format for the package-distribution E2E test.

This module is deliberately independent of QEMU, QMP and the guest.  The KVM
driver in ``scripts/tests/package-distribution-kvm.py`` feeds observations
into a :class:`DistributionRun`; ``--dry-run`` only validates the plan.

A stage is successful only when every declared check was observed *and*
matched.  Missing observations, skipped stages and stages that never ran are
never counted as success.
"""

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import struct
import time
import tomllib
import unittest
import xml.etree.ElementTree as ET

SHA256 = r"^[0-9a-f]{64}$"

STAGES = (
    "build-v1",
    "package-v1",
    "install-v1",
    "launch-v1",
    "build-v2",
    "update-v2",
    "reject-tampered",
    "remove",
)

STAGE_DESCRIPTIONS = {
    "build-v1": "Guest A builds the hello sample and the produced binary runs.",
    "package-v1": "The host packs and signs hello 1.0.0 and verifies the MPKG.",
    "install-v1": "A fresh guest B installs hello 1.0.0 from a local MPKG.",
    "launch-v1": "Guest B launches the installed hello 1.0.0.",
    "build-v2": "Guest A builds hello again; the host packs and signs 2.0.0.",
    "update-v2": "Guest B updates to hello 2.0.0 and launches it.",
    "reject-tampered": "Guest B rejects a modified MPKG and keeps 2.0.0 installed.",
    "remove": "Guest B removes hello and the payload is gone.",
}

STATUSES = ("not-run", "running", "pass", "fail", "skipped")
KINDS = ("equals", "not-equals", "one-of", "matches", "contains", "at-least")

RESERVED_REPORT_KEYS = frozenset(
    ("format", "test", "mode", "run_id", "status", "stages", "seconds")
)


def _strict_equal(expected, actual):
    # ``True == 1`` in Python; a boolean observation must stay a boolean.
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(expected) is type(actual) and expected == actual
    return expected == actual


@dataclass(frozen=True)
class Check:
    """One explicit success condition for a stage."""

    name: str
    kind: str
    expected: object

    def __post_init__(self):
        if not isinstance(self.name, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9._-]{0,63}", self.name
        ):
            raise ValueError(f"invalid check name: {self.name!r}")
        if self.kind not in KINDS:
            raise ValueError(f"unsupported check kind: {self.kind!r}")
        if self.kind == "matches":
            if not isinstance(self.expected, str):
                raise ValueError("matches expects a regular expression string")
            re.compile(self.expected)
        if self.kind == "one-of" and not isinstance(self.expected, (list, tuple)):
            raise ValueError("one-of expects a list or tuple")
        if self.kind == "at-least" and not isinstance(self.expected, (int, float)):
            raise ValueError("at-least expects a number")

    def evaluate(self, actual):
        """Return ``(ok, detail)`` for one observed value."""
        expected = self.expected
        try:
            if self.kind == "equals":
                ok = _strict_equal(expected, actual)
            elif self.kind == "not-equals":
                ok = not _strict_equal(expected, actual)
            elif self.kind == "one-of":
                ok = any(_strict_equal(candidate, actual) for candidate in expected)
            elif self.kind == "matches":
                ok = isinstance(actual, str) and re.fullmatch(expected, actual) is not None
            elif self.kind == "contains":
                ok = isinstance(actual, str) and isinstance(expected, str) and expected in actual
            elif self.kind == "at-least":
                ok = (
                    isinstance(actual, (int, float))
                    and not isinstance(actual, bool)
                    and actual >= expected
                )
            else:  # pragma: no cover - guarded by __post_init__
                raise ValueError(f"unsupported check kind: {self.kind!r}")
        except (TypeError, ValueError):
            ok = False
        detail = "" if ok else f"expected {self.kind} {expected!r}, got {actual!r}"
        return ok, detail


@dataclass
class Stage:
    id: str
    status: str = "not-run"
    checks: list = field(default_factory=list)
    observed: dict = field(default_factory=dict)
    evaluations: list = field(default_factory=list)
    measurements: dict = field(default_factory=dict)
    logs: list = field(default_factory=list)
    detail: str = ""
    skip_reason: str = ""
    started: float = None
    seconds: float = 0.0

    def record(self):
        return {
            "id": self.id,
            "status": self.status,
            "seconds": round(self.seconds, 3),
            "checks": self.evaluations,
            "measurements": self.measurements,
            "logs": self.logs,
            "detail": self.detail,
            "skip_reason": self.skip_reason,
        }


class DistributionRun:
    """Ordered stages with explicit, evidence-backed success conditions."""

    def __init__(self, run_id, mode="kvm", clock=time.monotonic):
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", run_id):
            raise ValueError("invalid run ID")
        if mode not in ("kvm", "dry-run"):
            raise ValueError("mode must be 'kvm' or 'dry-run'")
        self.run_id = run_id
        self.mode = mode
        self._clock = clock
        self.started = clock()
        self.stages = [Stage(stage_id) for stage_id in STAGES]
        self.active = None

    def _stage(self, stage_id):
        for stage in self.stages:
            if stage.id == stage_id:
                return stage
        raise ValueError(f"unknown stage: {stage_id!r}")

    def begin(self, stage_id, checks):
        """Start a stage after every earlier stage has passed."""
        stage = self._stage(stage_id)
        if self.active is not None:
            raise ValueError(f"stage {self.active.id} is still running")
        if stage.status != "not-run":
            raise ValueError(f"stage {stage_id} already started")
        index = self.stages.index(stage)
        for previous in self.stages[:index]:
            if previous.status != "pass":
                raise ValueError(
                    f"cannot start {stage_id} before {previous.id} passes "
                    f"(it is {previous.status})"
                )
        checks = list(checks)
        if not checks or any(not isinstance(check, Check) for check in checks):
            raise ValueError("a stage needs at least one Check")
        names = [check.name for check in checks]
        if len(names) != len(set(names)):
            raise ValueError("duplicate check name")
        stage.checks = checks
        stage.status = "running"
        stage.started = self._clock()
        self.active = stage
        return stage

    def observe(self, name, actual):
        """Record the actual value for one declared check."""
        if self.active is None:
            raise ValueError("no stage is running")
        if name not in {check.name for check in self.active.checks}:
            raise ValueError(f"undeclared check: {name!r}")
        if name in self.active.observed:
            raise ValueError(f"check already observed: {name!r}")
        self.active.observed[name] = actual

    def require(self, name, actual):
        """Record a prerequisite and stop before dependent guest operations."""
        self.observe(name, actual)
        check = next(c for c in self.active.checks if c.name == name)
        if not check.evaluate(actual)[0]:
            detail = f"{self.active.id}: prerequisite failed: {name}"
            self.finish(detail)
            raise RuntimeError(detail)

    def measure(self, name, value):
        """Record an informational measurement (not a success condition)."""
        if self.active is None:
            raise ValueError("no stage is running")
        if name in self.active.measurements:
            raise ValueError(f"measurement already recorded: {name!r}")
        self.active.measurements[name] = value

    def add_log(self, path):
        if self.active is None:
            raise ValueError("no stage is running")
        self.active.logs.append(str(path))

    def finish(self, detail=""):
        """Evaluate the stage; return ``pass`` or ``fail``."""
        return self._complete(detail, interrupted=False).status

    def fail(self, detail):
        """Keep completed checks, but never pass an interrupted stage."""
        return self._complete(str(detail), interrupted=True)

    def _complete(self, detail, *, interrupted):
        stage = self.active
        if stage is None:
            raise ValueError("no stage is running")
        evaluations = []
        problems = []
        for check in stage.checks:
            if check.name not in stage.observed:
                evaluations.append(
                    {
                        "name": check.name,
                        "kind": check.kind,
                        "expected": check.expected,
                        "actual": None,
                        "ok": False,
                        "detail": "missing observation",
                    }
                )
                problems.append(f"{check.name}: missing observation")
                continue
            actual = stage.observed[check.name]
            ok, why = check.evaluate(actual)
            evaluations.append(
                {
                    "name": check.name,
                    "kind": check.kind,
                    "expected": check.expected,
                    "actual": actual,
                    "ok": ok,
                    "detail": why,
                }
            )
            if not ok:
                problems.append(f"{check.name}: {why}")
        stage.evaluations = evaluations
        stage.seconds = self._clock() - stage.started
        stage.status = "fail" if interrupted or problems else "pass"
        stage.detail = "; ".join(part for part in (detail, *problems) if part)
        self.active = None
        return stage

    def skip_remaining(self, reason):
        """Mark every stage that has not started as skipped (never success)."""
        if self.active is not None:
            raise ValueError("finish or fail the running stage first")
        for stage in self.stages:
            if stage.status == "not-run":
                stage.status = "skipped"
                stage.skip_reason = str(reason)

    def report(self, context=None):
        """Build the machine-readable result.  Reserved keys cannot be overridden."""
        context = dict(context or {})
        overlap = RESERVED_REPORT_KEYS.intersection(context)
        if overlap:
            raise ValueError(f"reserved report keys: {sorted(overlap)}")
        if self.active is not None:
            self.fail("stage did not finish")
        statuses = [stage.status for stage in self.stages]
        if self.mode == "dry-run":
            status = "not-run"
        elif all(status == "pass" for status in statuses):
            status = "pass"
        elif "fail" in statuses or context.get("error"):
            # An error outside a stage (for example while preparing guest B)
            # still means the run failed; skipped stages are never success.
            status = "fail"
        else:
            status = "not-run"
        report = {
            "format": 1,
            "test": "package-distribution",
            "mode": self.mode,
            "run_id": self.run_id,
            "status": status,
            "seconds": round(self._clock() - self.started, 3),
            "stages": [stage.record() for stage in self.stages],
        }
        report.update(context)
        return report


def write_report(directory, report):
    """Write ``result.json`` and ``junit.xml`` without platform-specific links."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "result.json"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    run_error = report.get("error")
    suite = ET.Element(
        "testsuite",
        name="mochios.package-distribution",
        tests=str(len(report["stages"]) + (1 if run_error else 0)),
        failures=str(sum(stage["status"] == "fail" for stage in report["stages"])),
        errors="1" if run_error else "0",
        skipped=str(
            sum(stage["status"] in ("skipped", "not-run") for stage in report["stages"])
        ),
    )
    for stage in report["stages"]:
        case = ET.SubElement(
            suite, "testcase", name=stage["id"], time=f"{stage['seconds']:.3f}"
        )
        if stage["status"] == "fail":
            ET.SubElement(case, "failure").text = stage["detail"] or "failed"
        elif stage["status"] in ("skipped", "not-run"):
            ET.SubElement(case, "skipped", message=stage["skip_reason"] or stage["status"])
        if stage["logs"]:
            ET.SubElement(case, "system-out").text = "\n".join(stage["logs"])
    if run_error:
        case = ET.SubElement(suite, "testcase", name="run.error", time="0")
        ET.SubElement(case, "error").text = str(run_error)
    ET.ElementTree(suite).write(
        directory / "junit.xml", encoding="utf-8", xml_declaration=True
    )
    return json_path


# --------------------------------------------------------------------------
# MPKG inspection (host-side, no VM): the same container the guest installs
# --------------------------------------------------------------------------


def mpkg_entries(path):
    """Yield ``(name, typeflag, data_offset, size)`` for a deterministic MPKG."""
    data = Path(path).read_bytes()
    if len(data) < 32:
        raise ValueError("truncated MPKG header")
    magic, major, minor, header_size, compression, flags, tar_size = struct.unpack_from(
        "<4sHHHBBQ", data, 0
    )
    if (
        magic != b"MPKG" or major != 1 or minor != 0 or header_size != 32
        or compression != 0 or flags != 0 or 32 + tar_size != len(data)
    ):
        raise ValueError("unsupported or inconsistent MPKG header")
    stream = data[32:]
    offset = 0
    while offset + 512 <= len(stream):
        header = stream[offset:offset + 512]
        if header == b"\0" * 512:
            return
        name = header[:100].split(b"\0", 1)[0].decode("utf-8", "strict")
        prefix = header[345:500].split(b"\0", 1)[0].decode("utf-8", "strict")
        if prefix:
            name = prefix + "/" + name
        raw_size = header[124:136].split(b"\0", 1)[0].strip() or b"0"
        size = int(raw_size, 8)
        typeflag = header[156:157]
        data_offset = offset + 512
        yield name, typeflag, data_offset, size
        offset = data_offset + ((size + 511) // 512) * 512


def mpkg_manifest(path):
    data = Path(path).read_bytes()
    for name, _typeflag, offset, size in mpkg_entries(path):
        if name == "manifest.toml":
            return tomllib.loads(data[32 + offset:32 + offset + size].decode("utf-8"))
    raise ValueError("MPKG has no manifest.toml")


def tamper_mpkg(source, destination):
    """Flip one payload byte while keeping the container structure valid."""
    data = bytearray(Path(source).read_bytes())
    for name, typeflag, offset, size in mpkg_entries(source):
        if name.startswith("payload/") and size > 0 and typeflag in (b"0", b"\0"):
            index = 32 + offset + size // 2
            data[index] ^= 0xFF
            Path(destination).write_bytes(bytes(data))
            return {"entry": name, "offset": index}
    raise ValueError("no payload entry to tamper with")


def elf_summary(path):
    """Validate an extracted native binary before it is packaged."""
    data = Path(path).read_bytes()
    if len(data) < 64:
        raise ValueError(f"truncated ELF file: {len(data)} bytes")
    if data[:4] != b"\x7fELF":
        raise ValueError("not an ELF file")
    if data[4] != 2:
        raise ValueError("not a 64-bit ELF")
    if data[5] != 1:
        raise ValueError("not a little-endian ELF")
    machine = struct.unpack_from("<H", data, 18)[0]
    if machine != 62:
        raise ValueError(f"unexpected ELF machine: {machine}")
    header_size = struct.unpack_from("<H", data, 52)[0]
    if header_size < 64 or header_size > len(data):
        raise ValueError(f"invalid ELF header size: {header_size}")
    program_offset = struct.unpack_from("<Q", data, 32)[0]
    program_entry = struct.unpack_from("<H", data, 54)[0]
    program_count = struct.unpack_from("<H", data, 56)[0]
    if program_count:
        if program_entry < 56:
            raise ValueError(f"invalid ELF program header size: {program_entry}")
        if (
            program_offset < header_size
            or program_offset + program_entry * program_count > len(data)
        ):
            raise ValueError("ELF program header table is outside the file")
    section_offset = struct.unpack_from("<Q", data, 40)[0]
    section_entry = struct.unpack_from("<H", data, 58)[0]
    section_count = struct.unpack_from("<H", data, 60)[0]
    if section_count:
        if section_entry < 64:
            raise ValueError(f"invalid ELF section header size: {section_entry}")
        if (
            section_offset < header_size
            or section_offset + section_entry * section_count > len(data)
        ):
            raise ValueError("ELF section header table is outside the file")
    entry = struct.unpack_from("<Q", data, 24)[0]
    return {
        "class": "ELF64",
        "machine": "x86-64",
        "entry": entry,
        "size": len(data),
        "program_headers": program_count,
        "section_headers": section_count,
    }


def default_plan(
    version_v1="1.0.0",
    version_v2="2.0.0",
    launch_marker="hello from mochiOS",
    previous_sha256=None,
    payload_sha256=None,
    not_found_marker="No such file or directory",
    update_marker=None,
    initial_payload_sha256=None,
):
    """The success conditions shared by the real run and ``--dry-run``."""
    plan = {
        "build-v1": [
            Check("guest", "equals", "A"),
            Check("build.exit", "equals", 0),
            Check("program.output", "contains", launch_marker),
            Check("sync.exit", "equals", 0),
            Check("binary.exists", "equals", True),
        ],
        "package-v1": [
            Check("mpack.exit", "equals", 0),
            Check("sign.exit", "equals", 0),
            Check("verify.exit", "equals", 0),
            Check("release.exit", "equals", 0),
            Check("mpkg.sha256", "matches", SHA256),
            Check("manifest.version", "equals", version_v1),
        ],
        "install-v1": [
            Check("guest", "equals", "B"),
            Check("install.exit", "equals", 0),
            Check("list.exit", "equals", 0),
            Check("list.version", "equals", version_v1),
            Check("list.installed", "equals", True),
            Check("payload.exists", "equals", True),
        ],
        "launch-v1": [
            Check("launch.exit", "equals", 0),
            Check("launch.output", "contains", launch_marker),
        ],
        # The guest build for v2 runs in guest A's single session before guest
        # B starts (one VM at a time); this stage re-verifies its artifacts.
        "build-v2": [
            Check("sync.exit", "equals", 0),
            Check("verify.exit", "equals", 0),
            Check("manifest.version", "equals", version_v2),
            Check("binary.reproducible", "equals", True),
        ],
        "update-v2": [
            Check("update.exit", "equals", 0),
            Check("list.exit", "equals", 0),
            Check("list.version", "equals", version_v2),
            Check("list.installed", "equals", True),
            Check("launch.exit", "equals", 0),
            Check("launch.output", "contains", launch_marker),
        ],
        "reject-tampered": [
            Check("update.exit", "equals", 5),
            Check("update.output", "contains", "package contents do not match the signed manifest"),
            Check("list.exit", "equals", 0),
            Check("list.version", "equals", version_v2),
            Check("list.installed", "equals", True),
            Check("launch.exit", "equals", 0),
            Check("launch.output", "contains", launch_marker),
        ],
        "remove": [
            Check("remove.exit", "equals", 0),
            Check("list.exit", "equals", 0),
            Check("list.absent", "equals", True),
            Check("payload.absent", "equals", True),
            Check("payload.absent.output", "contains", not_found_marker),
        ],
    }
    if update_marker:
        plan["build-v2"].append(Check("binary.changed", "equals", True))
        for stage in ("update-v2", "reject-tampered"):
            plan[stage].append(Check("updated.output", "contains", update_marker))
    if previous_sha256 is not None:
        plan["build-v2"].append(
            Check("mpkg.sha256", "not-equals", previous_sha256)
        )
    if initial_payload_sha256 is not None:
        plan["install-v1"].append(Check("installed.sha256", "equals", initial_payload_sha256))
    if payload_sha256 is not None:
        for stage in ("update-v2", "reject-tampered"):
            plan[stage].append(Check("installed.sha256", "equals", payload_sha256))
        plan["build-v2"].append(
            Check("payload.sha256", "equals", payload_sha256)
        )
    return plan


class CheckTests(unittest.TestCase):
    def test_equals_is_type_strict_for_booleans(self):
        self.assertTrue(Check("value", "equals", True).evaluate(True)[0])
        self.assertFalse(Check("value", "equals", True).evaluate(1)[0])
        self.assertFalse(Check("value", "equals", 0).evaluate(False)[0])

    def test_all_kinds(self):
        cases = [
            (Check("a", "equals", 0), 0, True),
            (Check("a", "not-equals", "x"), "y", True),
            (Check("a", "not-equals", "x"), "x", False),
            (Check("a", "one-of", [4, 5]), 5, True),
            (Check("a", "one-of", [4, 5]), 0, False),
            (Check("a", "matches", SHA256), "0" * 64, True),
            (Check("a", "matches", SHA256), "0" * 63, False),
            (Check("a", "contains", "hello"), "hello from mochiOS", True),
            (Check("a", "contains", "hello"), "bye", False),
            (Check("a", "at-least", 2), 3, True),
            (Check("a", "at-least", 2), 1, False),
            (Check("a", "at-least", 2), "3", False),
        ]
        for check, actual, expected in cases:
            with self.subTest(check=check, actual=actual):
                self.assertEqual(check.evaluate(actual)[0], expected)

    def test_invalid_definitions_are_rejected(self):
        for name, kind, expected in [
            ("", "equals", 0),
            ("Upper", "equals", 0),
            ("name", "unknown", 0),
            ("name", "matches", 1),
            ("name", "one-of", 1),
            ("name", "at-least", "2"),
        ]:
            with self.subTest(name=name, kind=kind), self.assertRaises(ValueError):
                Check(name, kind, expected)


class StateMachineTests(unittest.TestCase):
    def passing_stage(self, run, stage, value="ok"):
        run.begin(stage, [Check("probe", "equals", value)])
        run.observe("probe", value)
        return run.finish()

    def test_every_stage_must_pass_with_every_observation(self):
        run = DistributionRun("20260101T000000Z-abcdef12")
        for stage in STAGES:
            self.assertEqual(self.passing_stage(run, stage), "pass")
        report = run.report(
            {
                "image": {"path": "disk.img", "sha256": "0" * 64},
                "commit": "1" * 40,
            }
        )
        self.assertEqual(report["status"], "pass")
        self.assertEqual([stage["status"] for stage in report["stages"]], ["pass"] * 8)
        self.assertEqual(report["commit"], "1" * 40)

    def test_missing_observation_fails(self):
        run = DistributionRun("run")
        run.begin("build-v1", [Check("exit", "equals", 0)])
        self.assertEqual(run.finish(), "fail")
        stage = run.report()["stages"][0]
        self.assertEqual(stage["status"], "fail")
        self.assertEqual(stage["checks"][0]["detail"], "missing observation")
        self.assertIn("missing observation", stage["detail"])

    def test_mismatched_observation_fails(self):
        run = DistributionRun("run")
        run.begin("build-v1", [Check("exit", "equals", 0)])
        run.observe("exit", 1)
        self.assertEqual(run.finish(), "fail")
        self.assertIn("expected equals 0", run.report()["stages"][0]["detail"])

    def test_skipped_and_not_run_never_count_as_success(self):
        run = DistributionRun("run")
        run.begin("build-v1", [Check("exit", "equals", 1)])
        run.observe("exit", 0)
        run.finish()
        run.skip_remaining("build failed")
        report = run.report()
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["stages"][1]["status"], "skipped")
        self.assertNotIn("pass", [stage["status"] for stage in report["stages"][1:]])
        self.assertEqual(report["stages"][1]["skip_reason"], "build failed")

    def test_aborted_run_is_not_run_not_pass(self):
        run = DistributionRun("run")
        run.skip_remaining("environment unavailable")
        report = run.report()
        self.assertEqual(report["status"], "not-run")
        self.assertTrue(all(stage["status"] == "skipped" for stage in report["stages"]))

    def test_driver_error_outside_a_stage_makes_the_run_fail(self):
        run = DistributionRun("run")
        run.begin("build-v1", [Check("probe", "equals", 0)])
        run.observe("probe", 0)
        run.finish()
        run.skip_remaining("preparation failed")
        self.assertEqual(run.report()["status"], "not-run")
        report = run.report({"error": "RuntimeError: mpack failed"})
        self.assertEqual(report["status"], "fail")

    def test_cannot_start_later_stage_before_earlier_one_passes(self):
        run = DistributionRun("run")
        with self.assertRaises(ValueError):
            run.begin("package-v1", [Check("probe", "equals", 0)])
        run.begin("build-v1", [Check("probe", "equals", 0)])
        run.observe("probe", 0)
        run.finish()
        run.begin("package-v1", [Check("probe", "equals", 0)])
        with self.assertRaises(ValueError):
            run.begin("install-v1", [Check("probe", "equals", 0)])

    def test_duplicate_and_undeclared_observations_are_rejected(self):
        run = DistributionRun("run")
        run.begin("build-v1", [Check("probe", "equals", 0)])
        run.observe("probe", 0)
        with self.assertRaises(ValueError):
            run.observe("probe", 0)
        with self.assertRaises(ValueError):
            run.observe("other", 0)
        run.finish()
        with self.assertRaises(ValueError):
            run.observe("probe", 0)

    def test_duplicate_check_names_and_empty_stages_are_rejected(self):
        run = DistributionRun("run")
        with self.assertRaises(ValueError):
            run.begin("build-v1", [])
        with self.assertRaises(ValueError):
            run.begin(
                "build-v1",
                [Check("probe", "equals", 0), Check("probe", "equals", 1)],
            )

    def test_fail_records_unexecuted_checks(self):
        run = DistributionRun("run")
        run.begin(
            "build-v1",
            [Check("exit", "equals", 0), Check("output", "contains", "ok")],
        )
        run.observe("exit", 0)
        run.fail("timed out waiting for output")
        stage = run.report()["stages"][0]
        self.assertEqual(stage["status"], "fail")
        self.assertEqual(
            {check["name"]: check["ok"] for check in stage["checks"]},
            {"exit": True, "output": False},
        )
        self.assertIn("timed out", stage["detail"])

    def test_interruption_after_all_checks_still_fails_stage(self):
        run = DistributionRun("interrupted")
        run.begin("build-v1", [Check("exit", "equals", 0)])
        run.observe("exit", 0)
        stage = run.fail("unable to save evidence")
        self.assertEqual(stage.status, "fail")
        self.assertTrue(stage.evaluations[0]["ok"])
        self.assertEqual(run.report()["status"], "fail")

    def test_running_stage_is_failed_by_report(self):
        run = DistributionRun("run")
        run.begin("build-v1", [Check("probe", "equals", 0)])
        report = run.report()
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["stages"][0]["status"], "fail")

    def test_dry_run_report_is_not_success(self):
        run = DistributionRun("dry", mode="dry-run")
        report = run.report({"notes": ["QEMU was not started"]})
        self.assertEqual(report["status"], "not-run")
        self.assertTrue(all(stage["status"] == "not-run" for stage in report["stages"]))
        self.assertEqual(report["notes"], ["QEMU was not started"])

    def test_reserved_report_keys_cannot_be_overridden(self):
        run = DistributionRun("run")
        with self.assertRaises(ValueError):
            run.report({"status": "pass"})

    def test_invalid_run_ids_and_modes_are_rejected(self):
        for run_id in ("", "has space", "-leading", "x" * 65):
            with self.subTest(run_id=run_id), self.assertRaises(ValueError):
                DistributionRun(run_id)
        with self.assertRaises(ValueError):
            DistributionRun("run", mode="smoke")

    def test_refused_permission_is_not_tamper_detection(self):
        checks = {c.name: c for c in default_plan()["reject-tampered"]}
        for code in (0, 1, 2, 3, 4, 5, 6, 127):
            self.assertEqual(checks["update.exit"].evaluate(code)[0], code == 5)
        for reason in ("", "Permission denied", "invalid package transaction response"):
            self.assertFalse(checks["update.output"].evaluate(reason)[0])
        self.assertTrue(checks["update.output"].evaluate(
            "mpk: package contents do not match the signed manifest"
        )[0])

    def test_updated_package_must_still_be_installed_and_work(self):
        for stage in ("update-v2", "reject-tampered"):
            checks = {c.name: c for c in default_plan()[stage]}
            self.assertFalse(checks["list.exit"].evaluate(1)[0])
            self.assertFalse(checks["list.installed"].evaluate("false")[0])
            self.assertFalse(checks["launch.output"].evaluate("")[0])

    def test_default_plan_is_complete_and_well_formed(self):
        plan = default_plan(previous_sha256="a" * 64, payload_sha256="b" * 64)
        self.assertEqual(tuple(plan), STAGES)
        for stage, checks in plan.items():
            with self.subTest(stage=stage):
                self.assertTrue(checks)
                self.assertEqual(len({check.name for check in checks}), len(checks))
        build_v2 = [check.name for check in plan["build-v2"]]
        for name in ("sync.exit", "verify.exit", "manifest.version", "binary.reproducible", "mpkg.sha256", "payload.sha256"):
            self.assertIn(name, build_v2)
        self.assertIn("list.exit", [check.name for check in plan["remove"]])
        self.assertIn("payload.absent.output", [check.name for check in plan["remove"]])

    def test_report_round_trips_through_json_and_junit(self):
        import tempfile
        from pathlib import Path

        run = DistributionRun("run")
        self.passing_stage(run, "build-v1")
        run.skip_remaining("later guests were not started")
        report = run.report()
        with tempfile.TemporaryDirectory() as temporary:
            path = write_report(Path(temporary) / "evidence", report)
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["status"], "not-run")
            self.assertEqual(loaded["stages"][1]["status"], "skipped")
            tree = ET.parse(Path(temporary) / "evidence" / "junit.xml")
            cases = tree.findall("testcase")
            self.assertEqual(len(cases), len(STAGES))
            self.assertEqual(cases[1].find("skipped").get("message"), "later guests were not started")
            # A driver error that is not attached to a stage still shows up in JUnit.
            error_report = run.report({"error": "RuntimeError: boom"})
            self.assertEqual(error_report["status"], "fail")
            write_report(Path(temporary) / "error", error_report)
            error_cases = [
                case
                for case in ET.parse(Path(temporary) / "error" / "junit.xml").findall("testcase")
                if case.get("name") == "run.error"
            ]
            self.assertEqual(error_cases[0].find("error").text, "RuntimeError: boom")


class MpkgTests(unittest.TestCase):
    """The host reads back exactly what the guest will install."""

    @staticmethod
    def build(entries):
        import struct

        stream = b""
        for name, content in entries:
            header = bytearray(512)
            header[0:len(name)] = name.encode()
            header[100:108] = b"0000644\0"
            header[108:116] = b"0000000\0"
            header[116:124] = b"0000000\0"
            header[124:136] = f"{len(content):011o}\0".encode()
            header[136:148] = b"00000000000\0"
            header[148:156] = b"        "
            header[156:157] = b"0"
            header[257:263] = b"ustar\0"
            header[263:265] = b"00"
            header[148:156] = f"{sum(header):06o}\0 ".encode()
            stream += bytes(header) + content
            stream += b"\0" * ((512 - len(content) % 512) % 512)
        stream += b"\0" * 1024
        return struct.pack("<4sHHHBBQ", b"MPKG", 1, 0, 32, 0, 0, len(stream)) + b"\0" * 12 + stream

    MANIFEST = b'format = 1\n\n[package]\nid = "org.mochios.hello"\nversion = "1.0.0"\n'

    def package(self, directory):
        path = Path(directory) / "hello.mpkg"
        path.write_bytes(
            self.build(
                [
                    ("manifest.toml", self.MANIFEST),
                    ("payload/root/bin/hello", b"binary-payload"),
                ]
            )
        )
        return path

    def test_reads_manifest_and_entries(self):
        import tempfile
        from pathlib import Path as _Path

        with tempfile.TemporaryDirectory() as temporary:
            package = self.package(temporary)
            manifest = mpkg_manifest(package)
            self.assertEqual(manifest["package"]["version"], "1.0.0")
            names = [name for name, _flag, _offset, _size in mpkg_entries(package)]
            self.assertEqual(names, ["manifest.toml", "payload/root/bin/hello"])

    def test_tamper_changes_payload_but_not_manifest(self):
        import tempfile
        from pathlib import Path as _Path

        with tempfile.TemporaryDirectory() as temporary:
            package = self.package(temporary)
            changed = _Path(temporary) / "tampered.mpkg"
            result = tamper_mpkg(package, changed)
            self.assertEqual(result["entry"], "payload/root/bin/hello")
            self.assertNotEqual(changed.read_bytes(), package.read_bytes())
            self.assertEqual(mpkg_manifest(changed)["package"]["version"], "1.0.0")
            original = package.read_bytes()
            tampered = changed.read_bytes()
            differences = [i for i, (a, b) in enumerate(zip(original, tampered)) if a != b]
            self.assertEqual(differences, [result["offset"]])

    def test_invalid_containers_are_rejected(self):
        import tempfile
        from pathlib import Path as _Path

        with tempfile.TemporaryDirectory() as temporary:
            path = _Path(temporary) / "bad.mpkg"
            for data in (
                b"",
                b"MPKG",
                b"MPKG" + b"\0" * 28,
                self.build([("payload/root/bin/hello", b"x")]),  # no manifest
            ):
                with self.subTest(length=len(data)):
                    path.write_bytes(data)
                    with self.assertRaises(ValueError):
                        mpkg_manifest(path)
            # A header that claims more tar bytes than the file holds.
            good = self.build([("manifest.toml", self.MANIFEST)])
            path.write_bytes(good[:-512])
            with self.assertRaises(ValueError):
                list(mpkg_entries(path))


class ElfTests(unittest.TestCase):
    def header(self):
        data = bytearray(64)
        data[:4] = b"\x7fELF"
        data[4] = 2  # ELFCLASS64
        data[5] = 1  # little endian
        struct.pack_into("<H", data, 18, 62)  # EM_X86_64
        struct.pack_into("<Q", data, 24, 0x401000)
        struct.pack_into("<H", data, 52, 64)  # e_ehsize
        return data

    def test_accepts_x86_64_little_endian(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "hello"
            path.write_bytes(self.header())
            summary = elf_summary(path)
            self.assertEqual(summary["class"], "ELF64")
            self.assertEqual(summary["machine"], "x86-64")
            self.assertEqual(summary["entry"], 0x401000)
            self.assertEqual(summary["size"], 64)

    def test_accepts_header_tables_inside_the_file(self):
        import tempfile

        data = self.header()
        data += b"\0" * 56  # one program header
        data += b"\0" * 64  # one section header
        struct.pack_into("<Q", data, 32, 64)  # e_phoff
        struct.pack_into("<H", data, 54, 56)  # e_phentsize
        struct.pack_into("<H", data, 56, 1)  # e_phnum
        struct.pack_into("<Q", data, 40, 120)  # e_shoff
        struct.pack_into("<H", data, 58, 64)  # e_shentsize
        struct.pack_into("<H", data, 60, 1)  # e_shnum
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "hello"
            path.write_bytes(data)
            summary = elf_summary(path)
            self.assertEqual(summary["program_headers"], 1)
            self.assertEqual(summary["section_headers"], 1)

    def test_rejects_truncated_header_tables(self):
        import tempfile

        cases = {}
        data = self.header()  # no table bytes follow the 64-byte header
        struct.pack_into("<Q", data, 32, 64)
        struct.pack_into("<H", data, 54, 56)
        struct.pack_into("<H", data, 56, 2)
        cases["program-table"] = data
        data = self.header()
        struct.pack_into("<Q", data, 40, 64)
        struct.pack_into("<H", data, 58, 64)
        struct.pack_into("<H", data, 60, 1)
        cases["section-table"] = data
        data = self.header() + b"\0" * 32
        struct.pack_into("<Q", data, 32, 64)
        struct.pack_into("<H", data, 54, 32)
        struct.pack_into("<H", data, 56, 1)
        cases["program-entry-size"] = data
        data = self.header()
        struct.pack_into("<H", data, 52, 200)
        cases["header-size"] = data
        with tempfile.TemporaryDirectory() as temporary:
            for name, data in cases.items():
                with self.subTest(name=name):
                    path = Path(temporary) / name
                    path.write_bytes(data)
                    with self.assertRaises(ValueError):
                        elf_summary(path)

    def test_rejects_truncated_and_wrong_binaries(self):
        import tempfile

        variants = {
            "short": bytes(self.header()[:32]),
            "magic": b"MPKG" + bytes(self.header()[4:]),
            "class": bytes(self.header()[:4]) + b"\x01" + bytes(self.header()[5:]),
            "endian": bytes(self.header()[:5]) + b"\x02" + bytes(self.header()[6:]),
            "machine": bytes(self.header()[:18]) + struct.pack("<H", 183) + bytes(self.header()[20:]),
        }
        with tempfile.TemporaryDirectory() as temporary:
            for name, data in variants.items():
                with self.subTest(name=name):
                    path = Path(temporary) / name
                    path.write_bytes(data)
                    with self.assertRaises(ValueError):
                        elf_summary(path)


if __name__ == "__main__":
    unittest.main()
