"""Verify sample and test-identity staging in stage-development-tools.py."""
import base64
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
STAGER = ROOT / "scripts/mmake/stage-development-tools.py"
SAMPLES = ROOT / "tools/devkit/samples"
FIXTURES = ROOT / "tools/devkit/fixtures/development"


def load_stager():
    spec = importlib.util.spec_from_file_location("development_stager", STAGER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def elf(machine=62):
    data = bytearray(64 + 56)
    data[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHIQQQIHHHHHH", data, 16, 2, machine, 1, 0x400000,
                     64, 0, 0, 64, 56, 1, 64, 0, 0)
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 0, 0x400000, 0x400000,
                     len(data), len(data), 4096)
    return bytes(data)


class DevelopmentToolsStaging(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="development staging-")
        self.addCleanup(self.work.cleanup)
        directory = Path(self.work.name)
        self.sdk = directory / "sdk"
        self.llvm = directory / "llvm"
        self.tools = directory / "tools"
        self.stage = directory / "rootfs"
        files = {
            self.sdk / name: ("supplied " + name).encode()
            for name in (
                "lib/crt0.o", "lib/linker.ld", "lib/libmochi_user_newlib_runtime.a",
                "lib/libgcc.a", "sysroot/lib/libc.a", "sysroot/lib/libm.a",
                "sysroot/include/stdio.h",
            )
        }
        files[self.llvm / "lib/clang/18/include/stddef.h"] = b"resource header"
        for path in (self.llvm / "bin/clang-18", self.llvm / "bin/lld",
                     self.tools / "ld", self.tools / "msign"):
            files[path] = elf()
        for path, content in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def run_stage(self, **options):
        load_stager().stage_tools(
            self.stage, self.sdk, self.llvm, self.tools, **options)

    def test_samples_are_staged_with_expected_modes(self):
        self.run_stage(samples=SAMPLES)
        prefix = self.stage / "system/developer/samples"
        for source in sorted(SAMPLES.rglob("*")):
            if source.is_dir():
                continue
            target = prefix / source.relative_to(SAMPLES)
            self.assertEqual(target.read_bytes(), source.read_bytes(), target)
            expected = 0o755 if source.suffix == ".sh" else 0o644
            self.assertEqual(target.stat().st_mode & 0o777, expected, target)
        self.assertEqual((prefix / "hello/build.sh").stat().st_mode & 0o777, 0o755)

    def test_test_identity_is_staged_with_expected_modes(self):
        self.run_stage(test_identity=FIXTURES)
        identity = self.stage / "system/developer/test-identity"
        expected = base64.b64decode(
            "".join((FIXTURES / "developer.cert.b64").read_text().split()), validate=True)
        certificate = identity / "developer.cert"
        self.assertEqual(certificate.read_bytes(), expected)
        self.assertEqual(certificate.read_bytes()[:4], b"MCER")
        self.assertEqual(certificate.stat().st_mode & 0o777, 0o644)
        key = identity / "developer.key"
        self.assertEqual(key.read_bytes(), (FIXTURES / "developer.key").read_bytes())
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        root = identity / "root.pub"
        self.assertEqual(root.read_bytes(), (FIXTURES / "root.pub").read_bytes())
        self.assertEqual(root.stat().st_mode & 0o777, 0o644)
        issuer = identity / "issuer.pub"
        self.assertEqual(issuer.read_bytes(), (FIXTURES / "issuer.pub").read_bytes())
        self.assertEqual(issuer.stat().st_mode & 0o777, 0o644)
        self.assertEqual((identity / "readme.md").stat().st_mode & 0o777, 0o644)
        self.assertFalse((identity / "root.key").exists())
        self.assertFalse((identity / "issuer.key").exists())

    def test_invalid_identity_is_rejected_before_publication(self):
        broken = Path(self.work.name) / "broken"
        broken.mkdir()
        (broken / "developer.cert.b64").write_text("not base64!\n")
        (broken / "developer.key").write_text("key\n")
        (broken / "root.pub").write_text("root\n")
        with self.assertRaisesRegex(ValueError, "not valid base64"):
            self.run_stage(test_identity=broken)
        self.assertFalse(self.stage.exists())

    def test_missing_identity_key_is_rejected_before_publication(self):
        broken = Path(self.work.name) / "broken"
        broken.mkdir()
        (broken / "developer.cert.b64").write_bytes(
            (FIXTURES / "developer.cert.b64").read_bytes())
        (broken / "root.pub").write_text("root\n")
        with self.assertRaisesRegex(ValueError, "missing or empty"):
            self.run_stage(test_identity=broken)
        self.assertFalse(self.stage.exists())

    def test_sample_symlink_is_rejected_before_publication(self):
        samples = Path(self.work.name) / "samples"
        (samples / "hello").mkdir(parents=True)
        (samples / "hello/hello.c").write_text("int main(void) { return 0; }\n")
        (samples / "hello/escape.c").symlink_to(samples / "hello/hello.c")
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            self.run_stage(samples=samples)
        self.assertFalse(self.stage.exists())

    def test_failure_preserves_existing_placement(self):
        existing = self.stage / "system/bin/ld"
        existing.parent.mkdir(parents=True)
        existing.write_text("keep")
        with self.assertRaisesRegex(ValueError, "refusing to replace"):
            self.run_stage(samples=SAMPLES, test_identity=FIXTURES)
        self.assertEqual(existing.read_text(), "keep")
        self.assertFalse((self.stage / "system/developer").exists())
        self.assertFalse((self.stage / "system/packages/development-tools").exists())

    def test_four_argument_call_still_stages_only_tools(self):
        self.run_stage()
        developer = self.stage / "system/developer"
        for name in ("clang", "ld.lld", "ld", "msign"):
            self.assertTrue((developer / "bin" / name).is_file())
            self.assertTrue((self.stage / "system/bin" / name).is_symlink())
        self.assertFalse((developer / "samples").exists())
        self.assertFalse((developer / "test-identity").exists())
        manifest = (self.stage / "system/packages/development-tools/manifest.toml").read_text()
        self.assertEqual(manifest.count("[[binary]]"), 4)


if __name__ == "__main__":
    unittest.main()
