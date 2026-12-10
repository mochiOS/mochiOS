#!/usr/bin/env python3
"""Two-guest package-distribution E2E test for mochiOS.

The driver boots guest A (developer-tools image), builds the hello sample,
extracts the produced binary through the host, packs and signs MPKG releases on
the host, then boots a fresh guest B and exercises install, launch, update,
tampered-package rejection and removal.  Every stage is recorded by the state
machine in ``scripts/testing/package_distribution.py``.

Real runs need Linux, KVM, OVMF Secure Boot firmware, a virgl-capable DRM
device, ``qemu-img``, ``sfdisk``, ``debugfs`` and an image built with
``USER_INSTALL_DEVELOPER_TOOLS=y``.  ``--dry-run`` starts no VM and validates the
procedure and the state machine instead.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from testing.package_distribution import (  # noqa: E402
    Check,
    DistributionRun,
    SHA256,
    STAGE_DESCRIPTIONS,
    STAGES,
    default_plan,
    mpkg_manifest,
    tamper_mpkg,
    write_report,
)

# GPT type GUIDs used by make-disk-image.sh / build-ab-layout-image.sh.
SYSTEM_PARTITION = "6d6f6368-694f-5300-8000-6d5061727401"
DATA_PARTITION = "6d6f6368-694f-5300-8000-6d5061727402"

PROMPT = "/ $"
EXIT_MARKER = re.compile(r"Process exiting with code: (-?\d+)")


# --------------------------------------------------------------------------
# Host helpers
# --------------------------------------------------------------------------


def sha256_file(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(4 * 1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def run(argv, *, input_text=None, check=False, cwd=None, timeout=None):
    result = subprocess.run(
        [str(part) for part in argv],
        input=input_text,
        text=True,
        capture_output=True,
        cwd=cwd,
        timeout=timeout,
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(map(str, argv))}\n"
            f"{result.stdout}{result.stderr}"
        )
    return result


def git_output(*arguments):
    result = run(["git", "-C", ROOT, *arguments])
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(arguments)} failed ({result.returncode}): "
            f"{result.stdout}{result.stderr}"
        )
    return result.stdout.strip()


def git_state():
    """Commit and dirty state, degraded explicitly when git is unavailable."""
    try:
        return {
            "commit": git_output("rev-parse", "HEAD"),
            "source_dirty": bool(git_output("status", "--porcelain")),
        }
    except (OSError, RuntimeError) as error:
        return {"commit": None, "source_dirty": None, "git_error": str(error)}


def require_tools(names):
    missing = [name for name in names if shutil.which(name) is None]
    if missing:
        raise RuntimeError("missing required tools: " + ", ".join(missing))


def default_host_tool(name):
    for candidate in (
        ROOT / "out/build/os/host-tools" / name,
        ROOT / "out/host-tools" / name,
        ROOT / "out/build/host-tools" / name,
    ):
        if candidate.is_file():
            return candidate
    return ROOT / "out/build/os/host-tools" / name


# --------------------------------------------------------------------------
# Disk-image helpers (Linux: sfdisk, qemu-img, debugfs)
# --------------------------------------------------------------------------


def partition_range(image, partition_type):
    table = json.loads(run(["sfdisk", "--json", image], check=True).stdout)
    for part in table["partitiontable"]["partitions"]:
        if part["type"].lower() == partition_type:
            return part["start"] * 512, part["size"] * 512
    raise RuntimeError(f"partition {partition_type} not found in {image}")


def export_partition(image, image_format, partition_type, output, layout=None):
    """Copy one partition out of a raw or qcow2 disk image.

    ``layout`` is the raw image that carries the partition table when
    ``image`` is a qcow2 overlay (sfdisk cannot read qcow2).
    """
    start, size = partition_range(layout or image, partition_type)
    if image_format == "raw":
        run(
            [
                "dd", f"if={image}", f"of={output}", "bs=1M",
                "iflag=skip_bytes,count_bytes", f"skip={start}", f"count={size}",
                "status=none",
            ],
            check=True,
        )
    elif image_format == "qcow2":
        view = {
            "driver": "raw",
            "offset": start,
            "size": size,
            "file": {"driver": "qcow2", "file": {"driver": "file", "filename": str(image)}},
        }
        run(
            ["qemu-img", "convert", "-U", "-O", "raw", "-S", "4096",
             "json:" + json.dumps(view), str(output)],
            check=True,
        )
    else:
        raise ValueError(f"unsupported disk format: {image_format}")
    if output.stat().st_size != size:
        raise RuntimeError(f"partition export is incomplete: {output}")


def import_partition(image, partition_type, source):
    """Write a raw partition image back into a raw disk image."""
    start, size = partition_range(image, partition_type)
    if source.stat().st_size != size:
        raise ValueError("partition image size does not match the disk")
    run(
        [
            "dd", f"if={source}", f"of={image}", "bs=1M",
            "oflag=seek_bytes", f"seek={start}", "conv=notrunc", "status=none",
        ],
        check=True,
    )


def debugfs(partition, commands, write=False):
    payload = "\n".join(commands) + "\n"
    return run(
        ["debugfs"] + (["-w"] if write else []) + ["-f", "-", partition],
        input_text=payload,
    )


def debugfs_export(partition, guest_path, host_path):
    host_path = Path(host_path)
    host_path.parent.mkdir(parents=True, exist_ok=True)
    result = debugfs(partition, [f"dump {guest_path} {host_path}"])
    if not host_path.is_file() or host_path.stat().st_size == 0:
        raise RuntimeError(
            f"debugfs could not dump {guest_path}: {result.stdout}{result.stderr}"
        )
    return host_path


def debugfs_import(partition, files):
    """Write ``{guest_path: host_path}`` into an unmounted ext image."""
    directories = sorted(
        {str(Path(guest).parent) for guest in files}, key=len
    )
    commands = []
    for directory in directories:
        parts = Path(directory).parts
        for index in range(2, len(parts) + 1):
            commands.append("mkdir " + str(Path(*parts[:index])))
    for guest, host in sorted(files.items()):
        commands.append(f"write {host} {guest}")
        commands.append(f"set_inode_field {guest} mode 0100644")
    result = debugfs(partition, commands, write=True)
    output = result.stdout + result.stderr
    for problem in ("File not found", "Could not allocate", "No space left"):
        if problem in output:
            raise RuntimeError(f"debugfs import failed: {problem}\n{output}")


# --------------------------------------------------------------------------
# Guest console
# --------------------------------------------------------------------------

# QEMU qcodes for the characters the test procedure needs.  The stock
# Qmp.text only supports lowercase ASCII; commands here also use '>' and '='.
_KEYMAP = {
    " ": "spc", "-": "minus", ".": "dot", "/": "slash", "=": "equal",
    ">": "dot", "<": "comma", "|": "backslash", "&": "7", "$": "4",
    "_": "minus", ":": "semicolon", ";": "semicolon", "'": "apostrophe",
    '"': "apostrophe", "~": "grave_accent", "`": "grave_accent",
    "\\": "backslash", "(": "9", ")": "0", "*": "8", "+": "equal",
    "[": "bracket_left", "]": "bracket_right", "{": "bracket_left",
    "}": "bracket_right", ",": "comma", "!": "1", "?": "slash",
    "#": "3", "%": "5", "^": "6", "@": "2",
}
_SHIFTED = set('<>|&$_:;"~()*+[]{}!?#%@^')


def key_for(character):
    if character.isalpha() and character.isascii():
        if character.isupper():
            return True, character.lower()
        return False, character
    if character.isdigit():
        return False, character
    if character in _KEYMAP:
        return character in _SHIFTED, _KEYMAP[character]
    raise ValueError(f"cannot type character {character!r} over QMP")


class CommandOutput:
    def __init__(self, command, exit_code, text, seconds):
        self.command = command
        self.exit_code = exit_code
        self.text = text
        self.seconds = seconds

    def tail(self, limit=800):
        return self.text[-limit:]


class GuestConsole:
    """Type commands into a guest Terminal and collect their serial output."""

    def __init__(self, vm, label, consent=()):
        self.vm = vm
        self.label = label
        self.consent = list(consent)
        self.answered = set()
        self.position = len(vm.serial())
        self.buffer = ""

    # -- low level ---------------------------------------------------------

    def drain(self):
        text = self.vm.serial()
        chunk, self.position = text[self.position:], len(text)
        self.buffer += chunk
        if len(self.buffer) > 8 * 1024 * 1024:
            raise ValueError(
                f"guest {self.label}: serial output exceeded the 8 MiB command limit"
            )
        return chunk

    def tap(self, qcode):
        self.vm.qmp.key(qcode, True)
        time.sleep(0.02)
        self.vm.qmp.key(qcode, False)
        time.sleep(0.02)

    def type_text(self, text):
        for character in text:
            shift, qcode = key_for(character)
            if shift:
                self.vm.qmp.key("shift", True)
            self.tap(qcode)
            if shift:
                self.vm.qmp.key("shift", False)

    def wait_for(self, predicate, label, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.vm.check()
            fresh = self.drain()
            for index, (pattern, response) in enumerate(self.consent):
                if index in self.answered:
                    continue
                if pattern.search(fresh):
                    self.answered.add(index)
                    self.type_text(response)
                    self.tap("ret")
            found = predicate(self.buffer)
            if found is not None:
                return found
            time.sleep(0.1)
        raise TimeoutError(
            f"guest {self.label}: timed out waiting for {label}; "
            f"serial tail: {self.buffer[-800:]!r}"
        )

    # -- command interface -------------------------------------------------

    def run(self, command, timeout, expect=None):
        """Run one command; return its exit code and serial segment.

        ``expect`` only turns an unexpected exit code into an immediate error.
        Stages that accept several codes (for example a rejected package) pass
        ``None`` and record the actual value as evidence.
        """
        for character in command:
            key_for(character)
        self.buffer = ""
        self.answered = set()
        self.position = len(self.vm.serial())
        started = time.monotonic()
        self.type_text(command)
        self.tap("ret")
        match = self.wait_for(
            lambda text: EXIT_MARKER.search(text), "exit status", timeout
        )
        exit_code = int(match.group(1))
        self.wait_for(lambda text: PROMPT in text[match.end():], "shell prompt", timeout)
        seconds = time.monotonic() - started
        output = CommandOutput(command, exit_code, self.buffer, seconds)
        if expect is not None and exit_code not in expect:
            raise RuntimeError(
                f"guest {self.label}: {command!r} exited {exit_code} "
                f"(expected {expect}); output tail: {output.tail()!r}"
            )
        return output


# --------------------------------------------------------------------------
# VM lifecycle
# --------------------------------------------------------------------------


def terminal_console(vm, label, consent):
    vm.boot()
    vm.terminal()
    return GuestConsole(vm, label, consent)


def snapshot_partition(vm, partition_type, output, layout, image_format="qcow2"):
    """Pause, flush, export one partition, resume.  The VM keeps running."""
    vm.qmp.command("stop")
    try:
        vm.qmp.command(
            "human-monitor-command", {"command-line": 'qemu-io osdisk "flush"'}
        )
        export_partition(vm.directory / "disk.qcow2", image_format, partition_type, output, layout)
    finally:
        vm.qmp.command("cont")


def capture_guest_files(vm, work, output_dir, guest_paths, label, layout, image_format="qcow2"):
    """Export selected files from the guest Data partition for evidence."""
    output_dir.mkdir(parents=True, exist_ok=True)
    data = Path(work) / f"data-{label}-evidence.img"
    snapshot_partition(vm, DATA_PARTITION, data, layout, image_format)
    captured = {}
    for guest in guest_paths:
        target = output_dir / (guest.strip("/").replace("/", "_") or "root")
        try:
            debugfs_export(data, guest, target)
            captured[guest] = {"path": str(target.relative_to(output_dir.parent)), "sha256": sha256_file(target)}
        except RuntimeError as error:
            captured[guest] = {"error": str(error)}
    data.unlink(missing_ok=True)
    return captured


def prepare_guest_disk(base_image, destination, inbox_files):
    """Clone the base image sparsely and inject files into its Data partition."""
    run(["cp", "--reflink=auto", "--sparse=always", str(base_image), str(destination)], check=True)
    data = destination.with_name(destination.name + ".data")
    export_partition(destination, "raw", DATA_PARTITION, data)
    debugfs_import(data, inbox_files)
    import_partition(destination, DATA_PARTITION, data)
    data.unlink(missing_ok=True)


def close_guest(vm, context, label):
    if vm is None:
        return
    try:
        vm.close()
        context.setdefault("guests", {})[label] = {
            "closed": True,
            "vm": vm.details,
        }
    except Exception as error:  # pragma: no cover - defensive cleanup
        context.setdefault("guests", {})[label] = {"closed": False, "error": str(error)}


# --------------------------------------------------------------------------
# Host packaging
# --------------------------------------------------------------------------


CONFIG_TEMPLATE = """\
format = 1

[package]
id = "{package_id}"
name = "{package_name}"
version = "{version}"
vendor = "mochiOS Project"
kind = "binary"
architecture = "x86_64"
abi = "mochios-1"

[build]
source = "hello.c"
output = "hello"
command = ["/system/developer/bin/clang", "-O2", "-o", "{{output}}", "{{source}}"]

[[payload]]
source = "hello"
path = "{payload_path}"
mode = "0755"
binary = true

[release]
repository = "mochiOS/app-distribution-test"
tag = "v{version}"
asset = "{asset}"
"""


def package_asset(package_id, version, architecture="x86_64"):
    return f"{package_id}-{version}-{architecture}.mpkg"


def next_version(version):
    """Bump the last numeric component so the tampered candidate is an update."""
    parts = version.split(".")
    for index in range(len(parts) - 1, -1, -1):
        if parts[index].isdigit():
            parts[index] = str(int(parts[index]) + 1)
            return ".".join(parts)
    return version + ".1"


def write_project(directory, binary, options, version):
    directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(binary, directory / "hello")
    asset = package_asset(options.package_id, version)
    config = CONFIG_TEMPLATE.format(
        package_id=options.package_id,
        package_name=options.package_name,
        version=version,
        payload_path=options.payload_path,
        asset=asset,
    )
    path = directory / "mochios-package.toml"
    path.write_text(config, encoding="utf-8")
    return path, asset


def decode_certificate(source, destination):
    source = Path(source)
    data = source.read_bytes()
    if source.suffix == ".b64":
        import base64

        destination.write_bytes(base64.b64decode(b"".join(data.split()), validate=True))
        return destination
    return source


def package_release(options, work, version, binary, log_path):
    """Pack, sign and verify one release on the host; return its evidence."""
    project = work / f"project-{version}"
    config, asset = write_project(project, binary, options, version)
    unsigned = work / f"unsigned-{version}.mpkg"
    signed = work / f"signed-{version}.mpkg"
    steps = {}
    commands = [
        ("mpack", [options.mpack, "project", "--config", config, "--output", unsigned, "--force"]),
        (
            "sign",
            [
                options.msign, "package", "sign", unsigned,
                "--certificate", options.certificate,
                "--key", options.signing_key,
                "--output", signed,
                "--unix-time", options.unix_time,
            ],
        ),
        (
            "verify",
            [
                options.msign, "package", "verify", signed,
                "--root-public-key", options.root_public_key,
                "--unix-time", options.unix_time,
            ],
        ),
    ]
    with Path(log_path).open("w", encoding="utf-8") as log:
        for name, argv in commands:
            result = run(argv)
            steps[name] = result.returncode
            log.write(f"$ {' '.join(map(str, argv))}\n")
            log.write(f"exit={result.returncode}\n{result.stdout}{result.stderr}\n")
            if name != "verify" and result.returncode != 0:
                break
    if not signed.is_file():
        raise RuntimeError(f"signing did not produce {signed.name}; see {log_path}")
    manifest = mpkg_manifest(signed)
    digest = sha256_file(signed)
    release = {
        "format": 1,
        "package_id": manifest["package"]["id"],
        "name": manifest["package"]["name"],
        "version": manifest["package"]["version"],
        "architecture": manifest["package"]["architecture"],
        "abi": manifest["package"]["abi"],
        "sha256": digest,
        "size": signed.stat().st_size,
        "tag": f"v{version}",
        "asset": asset,
        "requires": sorted(
            {
                capability
                for binary in manifest.get("binary", [])
                for capability in binary.get("requires", [])
            }
        ),
        "min_os_version": options.min_os_version,
    }
    release_dir = work / f"release-{version}"
    release_dir.mkdir(exist_ok=True)
    shutil.copyfile(signed, release_dir / asset)
    (release_dir / (asset + ".sha256")).write_text(
        f"{digest}  {asset}\n", encoding="ascii"
    )
    (release_dir / "release.json").write_text(
        json.dumps(release, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "versions": version,
        "mpack": steps.get("mpack"),
        "sign": steps.get("sign"),
        "verify": steps.get("verify"),
        "mpkg": str(signed),
        "sha256": digest,
        "size": signed.stat().st_size,
        "manifest_version": manifest["package"]["version"],
        "manifest_id": manifest["package"]["id"],
        "asset": asset,
        "release_dir": str(release_dir),
        "log": str(log_path),
    }


def preserve_release(release, artifacts):
    """Keep the signed package and its release metadata as evidence."""
    target = artifacts / "releases" / f"v{release['versions']}"
    target.mkdir(parents=True, exist_ok=True)
    for file in sorted(Path(release["release_dir"]).iterdir()):
        shutil.copyfile(file, target / file.name)
    release["preserved"] = str(target)


# --------------------------------------------------------------------------
# Procedure
# --------------------------------------------------------------------------


def base_context(options):
    context = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        **git_state(),
        "environment": {
            "platform": sys.platform,
            "python": sys.version.split()[0],
        },
        "procedure": {
            "build_command": options.build_command,
            "binary_path": options.binary_path,
            "pkg": options.pkg,
            "inbox": options.inbox,
            "payload_path": options.payload_path,
            "package_id": options.package_id,
            "versions": {"v1": options.version_v1, "v2": options.version_v2},
        },
    }
    if sys.platform.startswith("linux"):
        context["environment"]["uname"] = run(["uname", "-a"]).stdout.strip()
        context["environment"]["qemu"] = run(["qemu-system-x86_64", "--version"]).stdout.splitlines()[:1]
    return context


def execute_stage(run, stage_id, action, extra_checks=()):
    """Run one stage; a raised error is recorded and never becomes success."""
    checks = list(default_plan(
        version_v1=run.versions["v1"],
        version_v2=run.versions["v2"],
        launch_marker=run.launch_marker,
        previous_sha256=run.previous_sha256,
        rejection_codes=run.rejection_codes,
    )[stage_id]) + list(extra_checks)
    run.begin(stage_id, checks)
    print(f"[stage] {stage_id}: {STAGE_DESCRIPTIONS[stage_id]}", file=sys.stderr, flush=True)
    try:
        action()
    except BaseException as error:
        if run.active is not None:
            run.fail(f"{type(error).__name__}: {error}")
        run.skip_remaining(f"stopped after {stage_id}")
        raise
    status = run.finish()
    print(f"[{status}] {stage_id}", file=sys.stderr, flush=True)
    return status


# The state machine itself is version-agnostic; the driver attaches the values
# it learns at runtime (versions, previous digest) as attributes.
def attach_run_values(run, options, launch_marker):
    run.versions = {"v1": options.version_v1, "v2": options.version_v2}
    run.launch_marker = launch_marker
    run.previous_sha256 = None
    run.rejection_codes = (4, 5)


def install_json_helper():
    import json as _json

    decoder = _json.JSONDecoder()

    def extract_json(text):
        for index, character in enumerate(text):
            if character not in "[{":
                continue
            try:
                value, _end = decoder.raw_decode(text[index:])
            except _json.JSONDecodeError:
                continue
            return value
        return None

    def installed_entry(value, package_id):
        if isinstance(value, dict):
            rows = value.get("packages") or value.get("results") or [value]
        elif isinstance(value, list):
            rows = value
        else:
            return None
        for row in rows:
            if isinstance(row, dict) and row.get("package_id") == package_id:
                return row
        return None

    return extract_json, installed_entry


EXTRACT_JSON, INSTALLED_ENTRY = install_json_helper()


def dry_run(options):
    """Validate the plan without starting QEMU; never claim a test result."""
    launch_marker = options.launch_marker
    plan = default_plan(
        version_v1=options.version_v1,
        version_v2=options.version_v2,
        launch_marker=launch_marker,
        previous_sha256="0" * 64,
    )
    if tuple(plan) != STAGES:
        raise ValueError("plan does not cover the documented stages exactly")
    # Walk a throwaway state machine with synthetic values: this proves every
    # stage is reachable in order and every check definition is usable.
    probe = DistributionRun("dry-run-plan", mode="dry-run")
    for stage in STAGES:
        checks = plan[stage]
        probe.begin(stage, checks)
        for check in checks:
            probe.observe(check.name, simulated_value(check))
        if probe.finish() != "pass":
            raise ValueError(f"plan self-check failed for {stage}")
    # And prove that a stage without observations is not success.
    unobserved = DistributionRun("dry-run-unobserved", mode="dry-run")
    unobserved.begin("build-v1", plan["build-v1"])
    if unobserved.finish() != "fail":
        raise ValueError("unobserved stage was accepted as success")

    run_id = new_run_id()
    run = DistributionRun(run_id, mode="dry-run")
    context = {
        **git_state(),
        "notes": ["QEMU was not started; no stage result is claimed."],
        "plan": {
            stage: [
                {"name": check.name, "kind": check.kind, "expected": check.expected}
                for check in plan[stage]
            ]
            for stage in STAGES
        },
    }
    report = run.report(context)
    for stage in STAGES:
        print(f"[plan] {stage}: {STAGE_DESCRIPTIONS[stage]}")
        for check in plan[stage]:
            print(f"       - {check.name} {check.kind} {check.expected!r}")
    print("[plan] the unobserved-stage check correctly fails")
    if options.output is not None:
        path = write_report(options.output / run_id, report)
        print(f"[dry-run] report: {path}")
    return 0


def simulated_value(check):
    """A value that satisfies a check, for plan validation only."""
    if check.kind == "equals":
        return check.expected
    if check.kind == "not-equals":
        return check.expected + "x" if isinstance(check.expected, str) else not check.expected
    if check.kind == "one-of":
        return check.expected[0]
    if check.kind == "matches":
        if check.expected == SHA256:
            return "0" * 64
        raise ValueError(f"no sample value for pattern {check.expected!r}")
    if check.kind == "contains":
        return "prefix " + check.expected + " suffix"
    if check.kind == "at-least":
        return check.expected
    raise ValueError(f"unsupported check kind: {check.kind}")


def new_run_id():
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(4)}"


def real_run(options):
    from testing.kvm import VM

    require_tools(["qemu-system-x86_64", "qemu-img", "sfdisk", "debugfs", "dd", "cp"])
    image = options.image
    if not image.is_file():
        raise RuntimeError(f"OS image not found: {image} (build it or pass --image)")
    image = image.resolve()
    for tool in (options.mpack, options.msign):
        if not Path(tool).is_file():
            raise RuntimeError(f"host tool not found: {tool} (pass --mpack/--msign)")
    for source in (options.certificate, options.signing_key, options.root_public_key):
        if not Path(source).is_file():
            raise RuntimeError(f"signing input not found: {source}")

    run_id = new_run_id()
    run = DistributionRun(run_id)
    attach_run_values(run, options, options.launch_marker)
    if options.unix_time is None:
        options.unix_time = int(time.time())
    if options.unix_time <= 0:
        raise RuntimeError("--unix-time must be positive")
    directory = options.output / run_id
    directory.mkdir(parents=True, exist_ok=True)
    work = directory / ".work"
    work.mkdir()
    artifacts = directory / "artifacts"
    artifacts.mkdir()
    context = base_context(options)
    context["image"] = {
        "path": str(image),
        "sha256": sha256_file(image),
        "size": image.stat().st_size,
    }

    certificate = decode_certificate(options.certificate, artifacts / "developer.cert")
    options.certificate = certificate

    vm_a = vm_b = None
    inbox = {}
    prepared = {}
    try:
        print("[guest] booting guest A", file=sys.stderr, flush=True)
        (directory / "guest-a").mkdir()
        vm_a = VM(ROOT, directory / "guest-a", image, options.timeout)
        console_a = terminal_console(vm_a, "A", [])
        extract_json, installed_entry = EXTRACT_JSON, INSTALLED_ENTRY

        def build_v1():
            output = console_a.run(options.build_command, options.command_timeout, expect=(0,))
            run.observe("guest", "A")
            run.observe("build.exit", output.exit_code)
            run.observe("build.output", output.text)
            run.measure("build.seconds", round(output.seconds, 3))
            run.add_log("guest-a/serial.log")
            binary = work / "hello-v1"
            data = work / "data-a-v1.img"
            snapshot_partition(vm_a, DATA_PARTITION, data, image)
            debugfs_export(data, options.binary_path, binary)
            data.unlink(missing_ok=True)
            run.measure("binary.sha256", sha256_file(binary))
            run.measure("binary.size", binary.stat().st_size)
            run.observe("binary.exists", True)
            return binary

        binary_v1 = None

        def build_v1_action():
            nonlocal binary_v1
            binary_v1 = build_v1()
            shutil.copyfile(binary_v1, artifacts / "hello-v1")

        execute_stage(run, "build-v1", build_v1_action)

        def package_v1_action():
            release = package_release(
                options, work, options.version_v1, binary_v1,
                directory / "package-v1.log",
            )
            run.observe("mpack.exit", release["mpack"])
            run.observe("sign.exit", release["sign"])
            run.observe("verify.exit", release["verify"])
            run.observe("mpkg.sha256", release["sha256"])
            run.observe("manifest.version", release["manifest_version"])
            run.measure("mpkg.size", release["size"])
            run.measure("mpkg.asset", release["asset"])
            run.measure("manifest.id", release["manifest_id"])
            run.add_log("package-v1.log")
            run.previous_sha256 = release["sha256"]
            prepared["v1"] = release
            preserve_release(release, artifacts)

        execute_stage(run, "package-v1", package_v1_action)

        # v2 and the tampered v2.0.1 candidate are prepared before guest B
        # boots because files must be injected into its disk while it is off.
        # build-v2 later rebuilds and revalidates the same package.
        v2 = package_release(
            options, work, options.version_v2, binary_v1, directory / "prepare-v2.log"
        )
        tampered_version = next_version(options.version_v2)
        tampered_source = package_release(
            options, work, tampered_version, binary_v1, directory / "prepare-tampered.log"
        )
        tampered = work / f"hello-{tampered_version}-tampered.mpkg"
        tamper = tamper_mpkg(tampered_source["mpkg"], tampered)
        prepared["v2"] = v2
        prepared["tampered"] = {
            "path": str(tampered),
            "sha256": sha256_file(tampered),
            "source_sha256": tampered_source["sha256"],
            "manifest_version": tampered_source["manifest_version"],
            **tamper,
        }
        context["preparation"] = prepared
        preserve_release(v2, artifacts)
        shutil.copyfile(tampered, artifacts / tampered.name)
        (artifacts / "tampered.json").write_text(
            json.dumps(prepared["tampered"], indent=2) + "\n", encoding="utf-8"
        )

        inbox = {
            f"{options.inbox}/{Path(prepared['v1']['asset']).name}": Path(prepared["v1"]["mpkg"]),
            f"{options.inbox}/{Path(v2['asset']).name}": Path(v2["mpkg"]),
            f"{options.inbox}/{tampered.name}": tampered,
        }
        disk_b = work / "disk-b.img"
        prepare_guest_disk(image, disk_b, inbox)
        print("[guest] booting guest B", file=sys.stderr, flush=True)
        (directory / "guest-b").mkdir()
        vm_b = VM(ROOT, directory / "guest-b", disk_b, options.timeout)
        consent = []
        if options.consent_pattern:
            consent = [(re.compile(options.consent_pattern), options.consent_response)]
        console_b = terminal_console(vm_b, "B", consent)

        def install_v1():
            path = f"{options.inbox}/{Path(prepared['v1']['asset']).name}"
            output = console_b.run(f"{options.pkg} install {path}", options.install_timeout)
            run.observe("guest", "B")
            run.observe("install.exit", output.exit_code)
            listing = console_b.run(f"{options.pkg} list --json", options.command_timeout)
            entry = installed_entry(extract_json(listing.text), options.package_id)
            run.observe("list.version", entry.get("version") if entry else None)
            run.observe("list.installed", bool(entry and entry.get("installed")))
            exists = console_b.run(f"{options.ls} {options.payload_path}", options.command_timeout)
            run.observe("payload.exists", exists.exit_code == 0)
            run.measure("install.seconds", round(output.seconds, 3))
            run.add_log("guest-b/serial.log")
            run.measure("list.output", listing.text[-2000:])

        execute_stage(run, "install-v1", install_v1)

        def launch_v1():
            output = console_b.run(options.payload_path, options.command_timeout)
            run.observe("launch.exit", output.exit_code)
            run.observe("launch.output", output.text)
            run.measure("launch.seconds", round(output.seconds, 3))

        execute_stage(run, "launch-v1", launch_v1)

        def build_v2():
            output = console_a.run(options.build_command, options.command_timeout, expect=(0,))
            run.observe("guest", "A")
            run.observe("build.exit", output.exit_code)
            data = work / "data-a-v2.img"
            snapshot_partition(vm_a, DATA_PARTITION, data, image)
            binary = work / "hello-v2"
            debugfs_export(data, options.binary_path, binary)
            data.unlink(missing_ok=True)
            rebuilt = package_release(
                options, work / "rebuild", options.version_v2, binary,
                directory / "package-v2.log",
            )
            run.observe("mpack.exit", rebuilt["mpack"])
            run.observe("sign.exit", rebuilt["sign"])
            run.observe("verify.exit", rebuilt["verify"])
            run.observe("manifest.version", rebuilt["manifest_version"])
            run.observe("mpkg.sha256", rebuilt["sha256"])
            run.measure("binary.sha256", sha256_file(binary))
            run.measure("injected.sha256", prepared["v2"]["sha256"])
            if rebuilt["sha256"] != prepared["v2"]["sha256"]:
                raise RuntimeError(
                    "the rebuilt 2.0.0 package does not match the package "
                    f"injected into guest B ({rebuilt['sha256']} != "
                    f"{prepared['v2']['sha256']}); the update evidence would be stale"
                )
            preserve_release(rebuilt, artifacts / "rebuild-v2")
            run.add_log("package-v2.log")

        execute_stage(run, "build-v2", build_v2)

        def update_v2():
            path = f"{options.inbox}/{Path(prepared['v2']['asset']).name}"
            output = console_b.run(f"{options.pkg} update {path}", options.install_timeout)
            run.observe("update.exit", output.exit_code)
            listing = console_b.run(f"{options.pkg} list --json", options.command_timeout)
            entry = installed_entry(extract_json(listing.text), options.package_id)
            run.observe("list.version", entry.get("version") if entry else None)
            launched = console_b.run(options.payload_path, options.command_timeout)
            run.observe("launch.exit", launched.exit_code)
            run.measure("update.seconds", round(output.seconds, 3))

        execute_stage(run, "update-v2", update_v2)

        def reject_tampered():
            path = f"{options.inbox}/{tampered.name}"
            output = console_b.run(f"{options.pkg} update {path}", options.install_timeout)
            run.observe("update.exit", output.exit_code)
            listing = console_b.run(f"{options.pkg} list --json", options.command_timeout)
            entry = installed_entry(extract_json(listing.text), options.package_id)
            run.observe("list.version", entry.get("version") if entry else None)
            launched = console_b.run(options.payload_path, options.command_timeout)
            run.observe("launch.exit", launched.exit_code)
            run.measure("rejected.output", output.tail())

        execute_stage(run, "reject-tampered", reject_tampered)

        def remove():
            output = console_b.run(
                f"{options.pkg} remove {options.package_id}", options.install_timeout
            )
            run.observe("remove.exit", output.exit_code)
            listing = console_b.run(f"{options.pkg} list --json", options.command_timeout)
            entry = installed_entry(extract_json(listing.text), options.package_id)
            run.observe("list.absent", entry is None)
            exists = console_b.run(f"{options.ls} {options.payload_path}", options.command_timeout)
            run.observe("payload.absent", exists.exit_code != 0)
            run.measure("remove.seconds", round(output.seconds, 3))
            console_b.run(
                f"{options.pkg} list --json > {options.inbox}/list-final.json",
                options.command_timeout,
            )
            evidence = capture_guest_files(
                vm_b, work, directory / "guest-b-evidence",
                [
                    "/var/log/services/package.service.log",
                    "/var/log/services/signature.service.log",
                    f"{options.inbox}/list-final.json",
                ],
                "b",
                disk_b,
            )
            context["evidence"] = evidence
            run.measure("evidence.files", sorted(evidence))
            run.observe(
                "evidence.captured",
                "error" not in evidence.get(f"{options.inbox}/list-final.json", {"error": "missing"}),
            )

        execute_stage(
            run, "remove", remove,
            extra_checks=(Check("evidence.captured", "equals", True),),
        )
    except Exception as error:  # recorded in the report, never swallowed
        context["error"] = f"{type(error).__name__}: {error}"
    finally:
        if run.active is not None:
            run.fail("driver stopped before the stage finished")
        run.skip_remaining("driver stopped before this stage")
        close_guest(vm_b, context, "B")
        close_guest(vm_a, context, "A")
        # Also covers a VM that failed during construction, before it was
        # assigned: no temporary disk or firmware copy may be left behind.
        for guest_dir in (directory / "guest-a", directory / "guest-b"):
            for name in ("disk.qcow2", "vars.fd", "qmp.sock", ".frame.ppm"):
                (guest_dir / name).unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)
        context["finished_at"] = datetime.now(timezone.utc).isoformat()
        report = run.report(context)
        path = write_report(directory, report)
        print(
            f"[{report['status']}] package-distribution: "
            f"{sum(stage['status'] == 'pass' for stage in report['stages'])}/{len(report['stages'])}; {path}",
            file=sys.stderr,
            flush=True,
        )
    return 0 if report["status"] == "pass" else 1


def parse_options(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="validate the plan without starting QEMU")
    parser.add_argument("--image", type=Path, default=ROOT / "out/images/system/disk.img")
    parser.add_argument("--output", type=Path, default=None, help="evidence directory (default: out/reports/package-distribution)")
    parser.add_argument("--timeout", type=int, default=1800, help="overall VM deadline per guest")
    parser.add_argument("--command-timeout", type=int, default=600)
    parser.add_argument("--install-timeout", type=int, default=300)
    parser.add_argument("--build-command", default="/system/developer/samples/hello/build.sh")
    parser.add_argument("--binary-path", default="/tmp/hello")
    parser.add_argument("--pkg", default="/system/bin/pkg")
    parser.add_argument("--ls", default="/system/bin/ls")
    parser.add_argument("--inbox", default="/tmp/pkgtest")
    parser.add_argument("--package-id", default="org.mochios.hello")
    parser.add_argument("--package-name", default="hello")
    parser.add_argument("--version-v1", default="1.0.0")
    parser.add_argument("--version-v2", default="2.0.0")
    parser.add_argument("--payload-path", default="/bin/hello")
    parser.add_argument("--launch-marker", default="hello from mochiOS")
    parser.add_argument("--min-os-version", default="1.0.0")
    parser.add_argument("--mpack", type=Path, default=default_host_tool("mpack"))
    parser.add_argument("--msign", type=Path, default=default_host_tool("msign"))
    parser.add_argument("--certificate", type=Path, default=ROOT / "tools/devkit/fixtures/development/developer.cert.b64")
    parser.add_argument("--signing-key", type=Path, default=ROOT / "tools/devkit/fixtures/development/developer.key")
    parser.add_argument("--root-public-key", type=Path, default=ROOT / "tools/devkit/fixtures/development/root.pub")
    parser.add_argument("--consent-pattern", default=r"(?i)(approve|allow|consent|permission)")
    parser.add_argument("--consent-response", default="y")
    parser.add_argument("--unix-time", type=int, default=None, help="certificate validity time (default: now)")
    options = parser.parse_args(argv)
    if options.timeout <= 0 or options.command_timeout <= 0 or options.install_timeout <= 0:
        parser.error("timeouts must be positive")
    if options.version_v1 == options.version_v2:
        parser.error("--version-v1 and --version-v2 must differ")
    if not options.launch_marker:
        parser.error("--launch-marker must not be empty")
    for name in ("build_command", "binary_path", "pkg", "ls", "inbox", "payload_path"):
        value = getattr(options, name)
        if not value.startswith("/") or " " in value and name != "build_command":
            parser.error(f"--{name.replace('_', '-')} must be an absolute guest path")
    return options


def main(argv=None):
    options = parse_options(argv)
    if options.dry_run:
        return dry_run(options)
    if options.output is None:
        options.output = ROOT / "out/reports/package-distribution"
    options.output.mkdir(parents=True, exist_ok=True)
    try:
        return real_run(options)
    except KeyboardInterrupt:
        raise
    except (OSError, RuntimeError, ValueError) as error:
        print(f"[error] {error}", file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
