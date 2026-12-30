import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import time

from .model import GuestSession, Result, SerialReport
from .qmp import Frame, Qmp
from .inbox import prepare_guest_disk
from .evidence import digest


class VM:
    def __init__(self, root, directory, image, timeout, *, storage_fixture=False):
        self.root, self.directory = root, directory
        self.process = self.qmp = self.log = None
        self.started = time.monotonic()
        self.deadline = self.started + timeout
        self.details = {}
        for tool in ("qemu-system-x86_64", "qemu-img"):
            if not shutil.which(tool):
                raise RuntimeError(f"missing tool: {tool}")
        # Neither missing KVM nor unavailable GL may silently select a weaker
        # test environment and produce release-quality evidence.
        with open("/dev/kvm", "rb+"):
            pass
        code = Path(os.environ.get("MOCHIOS_TEST_OVMF_CODE", "/usr/share/OVMF/OVMF_CODE_4M.secboot.fd"))
        variables = Path(os.environ.get("MOCHIOS_TEST_OVMF_VARS", "/usr/share/OVMF/OVMF_VARS_4M.snakeoil.fd"))
        if not code.is_file() or not variables.is_file() or not image.is_file():
            raise RuntimeError("missing OS image or OVMF firmware")
        display = os.environ.get("MOCHIOS_TEST_DISPLAY", "gtk")
        if display not in ("gtk", "egl-headless"):
            raise ValueError("MOCHIOS_TEST_DISPLAY must be gtk or egl-headless")
        if display == "gtk" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            raise RuntimeError("GTK needs a desktop; select MOCHIOS_TEST_DISPLAY=egl-headless on a GL-capable headless host")
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "raw", "-b", str(image), str(directory / "disk.qcow2")], check=True)
        shutil.copyfile(variables, directory / "vars.fd")
        memory_mib = int(os.environ.get("MOCHIOS_TEST_MEMORY_MIB", "2048"))
        if not 256 <= memory_mib <= 65536:
            raise ValueError("MOCHIOS_TEST_MEMORY_MIB must be between 256 and 65536")
        arguments = [
            "-machine", "q35,accel=kvm,smm=on", "-m", f"{memory_mib}M", "-smp", "2", "-cpu", "host",
            "-rtc", "base=utc,clock=host", "-no-reboot", "-no-shutdown",
            "-boot", "order=c,menu=off,strict=on",
            "-drive", f"if=pflash,format=raw,readonly=on,file={code}",
            "-drive", f"if=pflash,format=raw,file={directory / 'vars.fd'}",
            "-global", "driver=cfi.pflash01,property=secure,value=on",
            "-drive", f"id=osdisk,if=none,format=qcow2,file={directory / 'disk.qcow2'}",
            "-device", "virtio-blk-pci,disable-modern=on,drive=osdisk,bootindex=1",
            "-object", "rng-random,id=rng0,filename=/dev/urandom", "-device", "virtio-rng-pci,rng=rng0",
            "-netdev", "user,id=net0", "-device", "virtio-net-pci,disable-legacy=on,netdev=net0,mac=52:54:00:12:34:56",
            "-device", "virtio-gpu-gl-pci,id=virtio-gpu,disable-legacy=on",
            "-device", "qemu-xhci,id=xhci", "-device", "usb-tablet,bus=xhci.0",
            "-display", "gtk,gl=on,show-cursor=off" if display == "gtk" else "egl-headless",
            "-serial", f"file:{directory / 'serial.log'}", "-monitor", "none",
            "-qmp", "unix:qmp.sock,server=on,wait=off",
        ]
        if storage_fixture:
            # A read-only, zero-backed secondary device with no host-file access.
            arguments += [
                "-blockdev", "driver=null-co,node-name=auxdisk,size=34603008,read-only=on",
                "-device", "virtio-blk-pci,disable-modern=on,drive=auxdisk,logical_block_size=4096,physical_block_size=4096",
            ]
        if display == "egl-headless":
            arguments += ["-vnc", "unix:" + str(directory / "vnc.sock")]
        self.details = {"arguments": arguments, "cpus": 2, "memory_mib": memory_mib, "graphics": "virgl", "display": display, "stages": {}}
        self.details["firmware_sha256"] = {str(code): digest(code), str(variables): digest(variables)}
        self.log = (directory / "qemu.log").open("wb")
        self.process = subprocess.Popen(["qemu-system-x86_64", *arguments], cwd=directory, stdout=self.log, stderr=subprocess.STDOUT)
        self.details["pid"] = self.process.pid

    def check(self):
        if time.monotonic() >= self.deadline:
            raise TimeoutError("KVM suite timed out")
        if self.process.poll() is not None:
            raise RuntimeError("QEMU exited; see qemu.log")
        serial = self.serial()
        for name, marker in {"kernel": "kernel: start", "desktop": "Binder.app ready",
                             "resident": "resident requests enabled", "input": "IME initialization finished"}.items():
            if marker in serial and name not in self.details["stages"]:
                self.details["stages"][name] = round(time.monotonic() - self.started, 3)
        # A failed isolated case may quote its panic in a result detail.
        # Preserve that case result instead of mislabelling it a VM panic.
        diagnostics = "\n".join(line for line in serial.splitlines()
                                if not line.startswith(SerialReport.RECORD.decode()))
        for marker in ("PAGE FAULT", "kernel panic", "panicked at", "Faulting user context:"):
            if marker.lower() in diagnostics.lower():
                raise RuntimeError(f"fatal guest error: {marker}")

    def serial(self):
        path = self.directory / "serial.log"
        return path.read_text(errors="replace") if path.exists() else ""

    def wait(self, predicate, label, timeout=60):
        deadline = min(self.deadline, time.monotonic() + timeout)
        while time.monotonic() < deadline:
            self.check()
            if predicate():
                return
            time.sleep(.1)
        raise TimeoutError("timed out waiting for " + label)

    def boot(self, *, autorun=False, on_autorun=None, dismiss_warning=False, on_setup=None):
        self.wait(lambda: (self.directory / "qmp.sock").exists(), "QMP")
        self.qmp = Qmp(self.directory / "qmp.sock")
        self.details["kvm"] = self.qmp.command("query-kvm")
        if self.details["kvm"] != {"enabled": True, "present": True}:
            raise RuntimeError("QEMU did not enable KVM")
        # Normal images keep service logs private. Require an observable
        # response to input instead of waiting for debug-only serial messages.
        self.wait(lambda: "Kernel initialization complete" in self.serial(), "kernel initialization")
        if autorun:
            if on_autorun is not None:
                on_autorun()
            # The development startup profile opens Terminal itself. Sending
            # the launcher chord here would obscure it and steal focus.
            self.wait(lambda: SerialReport.RECORD.decode() in self.serial()
                      and self.qmp.frame(self.directory / ".frame.ppm").terminal(),
                      "autorun Terminal and first guest record")
            self.qmp.capture(self.directory / "terminal.png")
        else:
            if on_setup is not None:
                on_setup()
            # Alt+Space toggles the launcher. Retrying while Binder is still
            # processing the first chord can close it as the query is typed.
            frame = self.directory / ".frame.ppm"
            deadline = time.monotonic() + 60
            self.wait(lambda: self.qmp.frame(frame).desktop(), "populated desktop")
            if dismiss_warning:
                self.qmp.capture(self.directory / "warning.png")
                self.qmp.tap("esc")
                time.sleep(.5)
                self.wait(lambda: self.qmp.frame(frame).desktop(), "desktop after warning")
            desktop = Frame(frame.read_bytes())
            self.qmp.capture(self.directory / "desktop.png")
            self.qmp.key("alt", True)
            self.qmp.tap("spc")
            self.qmp.key("alt", False)
            self.wait(lambda: self.qmp.frame(frame).launcher(desktop),
                      "launcher input readiness", deadline - time.monotonic())
            frame.replace(self.directory / "launcher.ppm")
        self.details["stages"]["autorun" if autorun else "launcher"] = round(time.monotonic() - self.started, 3)
        nodes = []
        for entry in Path(f"/proc/{self.process.pid}/fd").iterdir():
            try:
                name = os.readlink(entry)
                if name.startswith("/dev/dri/"):
                    nodes.append(name)
            except FileNotFoundError:
                pass
        if not nodes:
            raise RuntimeError("QEMU has no DRM render device; GL environment was not verified")
        self.details["render_devices"] = nodes

    def terminal(self):
        self.qmp.text("terminal")
        time.sleep(.5)
        self.qmp.tap("ret")
        self.wait(lambda: self.qmp.frame(self.directory / ".frame.ppm").terminal(), "Terminal", 30)
        time.sleep(1)
        self.qmp.capture(self.directory / "terminal.png")

    def close(self):
        if self.qmp is not None:
            try:
                self.qmp.close()
            except OSError as error:
                self.details["control_close_error"] = str(error)
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            self.details["exit"] = self.process.returncode
            self.details["stopped"] = True
        if self.log is not None:
            self.log.close()
        (self.directory / ".frame.ppm").unlink(missing_ok=True)
        (self.directory / "vm.json").write_text(json.dumps(self.details, indent=2) + "\n")


def guest_plan(run_id, cases):
    GuestSession(run_id, cases)
    if not re.fullmatch(r"[a-f0-9]{32}", run_id) or any(
        not re.fullmatch(r"[a-z0-9.-]{1,64}", case["id"]) for case in cases
    ):
        raise ValueError("invalid autorun plan")
    return f"run_id={run_id}\ncases={','.join(case['id'] for case in cases)}\n"


def run(root, directory, image, cases, run_id, timeout, *, prepared=False, dismiss_warning=False):
    results = []
    session = GuestSession(run_id, cases)
    vm = None
    scratch = None
    start = time.monotonic()
    try:
        autorun = os.environ.get("MOCHIOS_TEST_AUTORUN") == "1"
        if prepared and not autorun:
            raise ValueError("a prepared test disk requires the development autorun profile")
        if autorun and not prepared:
            plan = directory / "plan.conf"
            plan.write_text(guest_plan(run_id, cases), encoding="ascii")
            scratch = directory / "autorun.raw"
            prepare_guest_disk(image, scratch, {"/tmp/test-inbox/plan.conf": plan})
            image = scratch
        vm = VM(root, directory, image, timeout,
                storage_fixture=any(case["id"] == "storage.inventory" for case in cases))
        def dismiss():
            # The read-only warning covers Terminal. Preserve the frame and
            # dismiss it only after this boot has reported its storage result.
            vm.wait(lambda: SerialReport.has_event(vm.serial(), run_id, "result", cases[0]["id"]),
                    "protected storage result")
            vm.qmp.capture(directory / "warning.png")
            vm.qmp.tap("esc")

        vm.boot(autorun=autorun, on_autorun=dismiss if dismiss_warning else None)
        results.append(Result("kvm.boot", "pass", time.monotonic()-start))
        if not autorun:
            vm.terminal()
        results.append(Result("desktop.terminal", "pass", time.monotonic()-start))
        if not autorun:
            vm.qmp.text(f"os-test --kvm {run_id}")
            vm.qmp.tap("ret")
        transport = SerialReport(session)
        with (directory / "serial.log").open("rb") as source, (directory / "guest.jsonl").open("wb") as log:
            received = 0
            phase_deadline = time.monotonic() + 40
            while not transport.finished:
                vm.check()
                if time.monotonic() > phase_deadline:
                    if not session.started and not autorun:
                        raise TimeoutError(
                            "no initial guest report; inspect failure.png for Terminal errors. "
                            "If kernel.debug is denied, use the development autorun profile in docs/testing.md"
                        )
                    raise TimeoutError("guest result timeout: " + (session.active or "protocol completion"))
                data = source.read(65536)
                if not data:
                    time.sleep(.1)
                    continue
                received += len(data)
                if received > 16 * 1024 * 1024:
                    raise ValueError("guest serial log exceeded the 16 MiB limit")
                for raw in transport.lines(data):
                    if raw.startswith(transport.RECORD):
                        log.write(raw[len(transport.RECORD):])
                        log.flush()
                    frame = transport.accept_line(raw)
                    if frame is not None:
                        phase_deadline = time.monotonic() + (next(c["timeout"] for c in cases if c["id"] == session.active) + 5 if session.active else 10)
        vm.qmp.capture(directory / "completed.png")
        results.extend(session.results)
        results.append(Result("kvm.report-complete", "pass", time.monotonic()-start))
    except (OSError, ValueError, RuntimeError, TimeoutError, subprocess.SubprocessError) as error:
        results.extend(session.results)
        results.append(Result("kvm.infrastructure", "error", time.monotonic()-start, str(error)))
        if vm and vm.qmp:
            try:
                vm.qmp.capture(directory / "failure.png")
            except (OSError, ValueError, RuntimeError):
                pass
    finally:
        if vm is not None:
            vm.close()
        if scratch is not None:
            scratch.unlink(missing_ok=True)
    present = {r.id for r in results}
    for case in cases:
        if case["id"] not in present:
            results.append(Result(case["id"], "error", detail="required guest test did not complete"))
    return results
