"""Verify the development-tools MPKG project staging layout."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
STAGER = ROOT / "scripts/mmake/stage-development-tools.py"
BUILD = ROOT / "scripts/mmake/build-development-tools-package.py"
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


class DevelopmentToolsPackageStaging(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="development package-")
        self.addCleanup(self.work.cleanup)
        self.directory = Path(self.work.name)
        self.sdk = self.directory / "sdk"
        self.llvm = self.directory / "llvm"
        self.tools = self.directory / "tools"
        self.output = self.directory / "project"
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

    def run_package(self, output=None, version="1.0.0"):
        load_stager().stage_package(
            output or self.output, self.sdk, self.llvm, self.tools, SAMPLES,
            version=version,
        )

    def config(self, output=None):
        return tomllib.loads(
            ((output or self.output) / "mochios-package.toml").read_text())

    def test_layout_uses_the_libraries_mochios_sdk_prefix(self):
        self.run_package()
        prefix = self.output / "sdk"
        for name in ("clang", "ld.lld", "ld", "msign"):
            target = prefix / "bin" / name
            self.assertTrue(target.is_file(), target)
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)
        self.assertEqual((prefix / "lib/linker.ld").read_bytes(),
                         (self.sdk / "lib/linker.ld").read_bytes())
        self.assertEqual((prefix / "sysroot/include/stdio.h").read_bytes(),
                         (self.sdk / "sysroot/include/stdio.h").read_bytes())
        self.assertEqual((prefix / "lib/clang/18/include/stddef.h").read_bytes(),
                         b"resource header")
        self.assertEqual((prefix / "samples/hello/build.sh").stat().st_mode & 0o777, 0o755)
        for path in (prefix / "samples/hello").iterdir():
            if path.suffix != ".sh":
                self.assertEqual(path.stat().st_mode & 0o777, 0o644, path)
        self.assertEqual((self.output / "mochios-package.toml").stat().st_mode & 0o777, 0o644)
        for directory in (prefix, *(p for p in prefix.rglob("*") if p.is_dir())):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755, directory)

    def test_config_declares_every_staged_file_without_signing_material(self):
        self.run_package()
        config = self.config()
        self.assertEqual(config["package"]["id"], "org.mochios.development-tools")
        self.assertEqual(config["package"]["version"], "1.0.0")
        self.assertEqual(config["package"]["kind"], "binary")
        self.assertEqual(config["package"]["architecture"], "x86_64")
        self.assertEqual(config["package"]["abi"], "mochios-1")
        payloads = config["payload"]
        staged = sorted(
            p.relative_to(self.output / "sdk").as_posix()
            for p in (self.output / "sdk").rglob("*") if p.is_file()
        )
        self.assertEqual(sorted(p["source"] for p in payloads),
                         sorted("sdk/" + name for name in staged))
        paths = [p["path"] for p in payloads]
        self.assertEqual(len(paths), len(set(paths)))
        for payload in payloads:
            self.assertTrue(payload["path"].startswith("/libraries/mochios-sdk/"))
            self.assertTrue((self.output / payload["source"]).is_file())
            self.assertNotIn("test-identity", payload["source"])
            self.assertNotIn(".key", payload["source"])
            self.assertNotIn(".cert", payload["source"])
            self.assertNotIn("fs.write.all", payload.get("requires", []))
        binaries = {Path(p["path"]).name: p for p in payloads if p.get("binary")}
        self.assertEqual(set(binaries), {"clang", "ld.lld", "ld", "msign"})
        expected = load_stager().TOOL_CAPABILITIES
        for name, payload in binaries.items():
            self.assertEqual(tuple(payload["requires"]), expected[name])
            if "process.spawn" in payload["requires"]:
                self.assertIn("system.random.read", payload["requires"], name)
            if name == "ld.lld":
                self.assertCountEqual(payload["requires"], [
                    "fs.read.all", "fs.write.tmp", "fs.write.user",
                    "ipc.client", "system.random.read",
                ])
            self.assertEqual(payload["kind"], "application")
            self.assertEqual(payload["mode"], "0755")

    def test_distribution_strips_only_executable_copies_before_signing(self):
        # A sectioned static ELF with one loadable instruction and a local
        # symbol. Section headers and symbol names are outside PT_LOAD.
        data = bytearray(elf())
        names = b"\0.text\0.symtab\0.strtab\0.shstrtab\0"
        strings = b"\0local_symbol\0"
        data.extend(bytes(4096 - len(data)) + b"\xc3" + bytes(7))
        data.extend(bytes(24) + struct.pack("<IBBHQQ", 1, 2, 0, 1, 0x400000, 1))
        data.extend(strings + names)
        data.extend(bytes(-len(data) % 8))
        struct.pack_into("<Q", data, 40, len(data))
        struct.pack_into("<HH", data, 60, 5, 4)
        struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 4096, 0x400000, 0x400000, 1, 1, 4096)
        data.extend(bytes(64))
        for section in [
            (1, 1, 6, 0x400000, 4096, 1, 0, 0, 1, 0),
            (7, 2, 0, 0, 4104, 48, 3, 2, 8, 24),
            (15, 3, 0, 0, 4152, len(strings), 0, 0, 1, 0),
            (23, 3, 0, 0, 4152 + len(strings), len(names), 0, 0, 1, 0),
        ]:
            data.extend(struct.pack("<IIQQQQIIQQ", *section))
        source = self.llvm / "bin/clang-18"
        source.write_bytes(data)
        (self.sdk / "lib/crt0.o").write_bytes(data)
        self.run_package()
        result = (self.output / "sdk/bin/clang").read_bytes()
        self.assertNotIn(b"local_symbol", result)
        self.assertEqual(result[4096:4097], b"\xc3")
        self.assertEqual(source.read_bytes(), data)
        self.assertEqual((self.output / "sdk/lib/crt0.o").read_bytes(), data)

    def test_strip_preserves_loaded_bytes_and_tls_across_zero_fill_boundary(self):
        stager = load_stager()
        source, target = self.directory / "original", self.directory / "stripped"
        data = bytearray(elf()) + bytes(56)
        struct.pack_into("<H", data, 56, 2)
        size = 256 * 1024 + 9
        struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 4096, 0x400000, 0x400000,
                         size, size + 16, 4096)
        struct.pack_into("<IIQQQQQQ", data, 120, 7, 4, 2048, 0x500000, 0x500000,
                         4, 64, 16)
        data.extend(bytes(4096 - len(data)) + bytes(size))
        source.write_bytes(data)
        struct.pack_into("<Q", data, 96, size - 8)
        target.write_bytes(data[:-8])
        stager.verify_stripped_tool(source, target)
        for offset in (24, 68, 136, 2048, 4096 + size - 9):
            with self.subTest(offset=offset):
                changed = data[:-8]
                changed[offset] ^= 1
                target.write_bytes(changed)
                with self.assertRaises(ValueError):
                    stager.verify_stripped_tool(source, target)
        target.write_bytes(data[:-9])
        with self.assertRaisesRegex(ValueError, "truncated segment"):
            stager.verify_stripped_tool(source, target)
        target.write_bytes(data[:-8])
        struct.pack_into("<Q", data, 96, size)
        data[-1] = 1
        source.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "segment contents"):
            stager.verify_stripped_tool(source, target)

    def test_output_is_deterministic(self):
        first = self.directory / "first"
        second = self.directory / "second"
        self.run_package(first, version="2.0.0")
        self.run_package(second, version="2.0.0")
        self.assertEqual((first / "mochios-package.toml").read_text(),
                         (second / "mochios-package.toml").read_text())
        for path in sorted((first / "sdk").rglob("*")):
            if path.is_file():
                other = second / "sdk" / path.relative_to(first / "sdk")
                self.assertEqual(hashlib.sha256(path.read_bytes()).digest(),
                                 hashlib.sha256(other.read_bytes()).digest(), path)

    def test_compiler_runtime_selection_is_preserved(self):
        manifest = self.sdk / "manifest.toml"
        manifest.write_text('version = "supplied"\narchitecture = "x86_64"\n'
                            'compiler_runtime = "compiler-rt"\n')
        (self.sdk / "lib/libgcc.a").unlink()
        (self.sdk / "lib/libclang_rt.builtins-x86_64.a").write_bytes(b"builtins")
        self.run_package()
        prefix = self.output / "sdk"
        self.assertEqual((prefix / "manifest.toml").read_text(), manifest.read_text())
        self.assertTrue((prefix / "lib/libclang_rt.builtins-x86_64.a").is_file())
        self.assertFalse((prefix / "lib/libgcc.a").exists())
        sources = {p["source"] for p in self.config()["payload"]}
        self.assertIn("sdk/manifest.toml", sources)
        self.assertIn("sdk/lib/libclang_rt.builtins-x86_64.a", sources)

    def test_existing_output_is_not_replaced(self):
        self.output.mkdir()
        marker = self.output / "keep"
        marker.write_text("keep")
        with self.assertRaisesRegex(ValueError, "refusing to replace"):
            self.run_package()
        self.assertEqual(marker.read_text(), "keep")
        self.assertFalse((self.output / "sdk").exists())

    def test_missing_or_invalid_inputs_fail_before_publication(self):
        self.tools.joinpath("ld").write_bytes(b"#!/bin/sh\n")
        with self.assertRaisesRegex(ValueError, "ELF64"):
            self.run_package()
        self.assertFalse(self.output.exists())

        self.tools.joinpath("ld").write_bytes(elf())
        self.sdk.joinpath("manifest.toml").write_text('architecture = "aarch64"\n')
        with self.assertRaisesRegex(ValueError, "architecture"):
            self.run_package()
        self.assertFalse(self.output.exists())

    def test_sample_symlink_is_rejected(self):
        samples = self.directory / "samples"
        (samples / "hello").mkdir(parents=True)
        (samples / "hello/hello.c").write_text("int main(void) { return 0; }\n")
        (samples / "hello/escape.c").symlink_to(samples / "hello/hello.c")
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            load_stager().stage_package(
                self.output, self.sdk, self.llvm, self.tools, samples)
        self.assertFalse(self.output.exists())

    def test_build_script_invokes_mpack_and_msign_and_publishes_the_asset(self):
        tools = self.directory / "fake-bin"
        tools.mkdir()
        mpack = tools / "mpack"
        mpack.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, tomllib\n"
            "from pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "config = Path(args[args.index('--config') + 1])\n"
            "output = Path(args[args.index('--output') + 1])\n"
            "data = tomllib.loads(config.read_text())\n"
            "for payload in data['payload']:\n"
            "    assert (config.parent / payload['source']).is_file()\n"
            "    assert payload['path'].startswith('/libraries/mochios-sdk/')\n"
            "output.write_bytes(b'MPKG-TEST')\n"
        )
        mpack.chmod(0o755)
        msign = tools / "msign"
        msign.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "from pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "when = int(args[args.index('--unix-time') + 1])\n"
            "if args[:2] == ['package', 'verify']:\n"
            "    assert Path(args[2]).read_bytes().endswith(b'-signed')\n"
            "    assert int(Path(__file__ + '.time').read_text()) == when\n"
            "    sys.exit(0)\n"
            "Path(__file__ + '.time').write_text(str(when))\n"
            "assert args[:2] == ['package', 'sign']\n"
            "source = Path(args[2])\n"
            "certificate = Path(args[args.index('--certificate') + 1])\n"
            "key = Path(args[args.index('--key') + 1])\n"
            "output = Path(args[args.index('--output') + 1])\n"
            "assert certificate.read_bytes().startswith(b'MCER')\n"
            f"assert key == Path({str(FIXTURES / 'developer.key')!r})\n"
            "output.write_bytes(source.read_bytes() + b'-signed')\n"
        )
        msign.chmod(0o755)
        bindings = self.directory / "out/cache/mdp/native-bindings.json"
        bindings.parent.mkdir(parents=True)
        bindings.write_text(json.dumps({"RUST_SDK": str(self.sdk)}))
        artifacts = self.directory / "artifacts"
        result = subprocess.run(
            [sys.executable, str(BUILD), "--root", str(self.directory),
             "--root-public-key", str(FIXTURES / "issuer.pub"), "--llvm", str(self.llvm),
             "--rust-tools", str(self.tools), "--samples", str(SAMPLES),
             "--mpack", str(mpack), "--msign", str(msign),
             "--certificate", str(FIXTURES / "developer.cert.b64"),
             "--key", str(FIXTURES / "developer.key"),
             "--output", str(artifacts), "--version", "1.2.3"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        asset = artifacts / "org.mochios.development-tools-1.2.3-x86_64.mpkg"
        self.assertEqual(asset.read_bytes(), b"MPKG-TEST-signed")
        checksum = Path(str(asset) + ".sha256").read_text()
        self.assertEqual(checksum, hashlib.sha256(b"MPKG-TEST-signed").hexdigest()
                         + "  " + asset.name + "\n")

    def test_cli_refuses_a_test_identity_in_a_package(self):
        result = subprocess.run(
            [sys.executable, str(STAGER), str(self.output),
             "--sdk", str(self.sdk), "--llvm", str(self.llvm),
             "--rust-tools", str(self.tools), "--samples", str(SAMPLES),
             "--package", "--test-identity",
             str(ROOT / "tools/devkit/fixtures/development")],
            capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must not include a test signing identity", result.stderr)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
