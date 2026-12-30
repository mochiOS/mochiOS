#!/usr/bin/env python3
"""Preview builds use one Cargo feature graph and preserve unchanged inputs."""
import os
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class PreviewBuildTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("mmake"), "requires the workspace build tool")
    def test_preview_target_accepts_one_directory_from_the_environment(self):
        for app, diagnostic in (
            ("", "APP=<application-directory> mmake preview-app"),
            ("not-a-preview-application", "<application-directory|check|test>"),
            ("settings extra", "<application-directory|check|test>"),
        ):
            with self.subTest(app=app):
                result = subprocess.run(
                    ["mmake", "preview-app"], cwd=ROOT,
                    env=dict(os.environ, APP=app, DISPLAY="", WAYLAND_DISPLAY=""),
                    text=True, capture_output=True, timeout=30,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(diagnostic, result.stdout + result.stderr)

    def test_desktop_check_invokes_cargo_once_with_all_binaries(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            scripts = root / "scripts/dev"
            scripts.mkdir(parents=True)
            for name in ("desktop-ui.sh", "preview-app.sh", "preview_catalog.py"):
                shutil.copy2(ROOT / "scripts/dev" / name, scripts / name)
            (scripts / "prepare-preview.py").write_text(
                "import pathlib,sys\n"
                "p=pathlib.Path(sys.argv[1])/'out/build/preview';p.mkdir(parents=True,exist_ok=True)\n"
                "(p/'Cargo.toml').write_text('[workspace]\\n')\n"
            )
            (root / "applications").mkdir()
            (root / "version.toml").write_text('release = "26.0.0"\nbuild = 1\n')
            binary = root / "bin"
            binary.mkdir()
            cargo = binary / "cargo"
            cargo.write_text(
                '#!/bin/bash\nprintf "CALL\\n%s\\n" "$*" >> "$CARGO_CALL_LOG"\n'
                'printf "%s %s\\n" "$CARGO_INCREMENTAL" "$CARGO_PROFILE_DEV_DEBUG" >> "$CARGO_CALL_LOG"\n'
            )
            cargo.chmod(0o755)
            log = root / "cargo.log"
            env = dict(os.environ, PATH=f"{binary}:{os.environ['PATH']}", CARGO_CALL_LOG=str(log))
            env.pop("CARGO_INCREMENTAL", None)
            env.pop("CARGO_PROFILE_DEV_DEBUG", None)
            subprocess.run(["bash", str(scripts / "desktop-ui.sh"), "--check"], env=env, check=True)
            calls = log.read_text()
            self.assertEqual(calls.count("CALL\n"), 1)
            self.assertIn("--workspace --bins", calls)
            self.assertIn("1 0\n", calls)

    def test_viewkit_test_command_uses_the_rust_preview_framework_override(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            scripts = root / "scripts/dev"
            scripts.mkdir(parents=True)
            for name in ("preview-app.sh", "preview_catalog.py"):
                shutil.copy2(ROOT / "scripts/dev" / name, scripts / name)
            (scripts / "prepare-preview.py").write_text(
                "import pathlib,sys\n"
                "p=pathlib.Path(sys.argv[1])/'out/build/preview';p.mkdir(parents=True,exist_ok=True)\n"
                "(p/'Cargo.toml').write_text('[workspace]\\n')\n"
                "f=p/'frameworks/appcore';f.mkdir(parents=True,exist_ok=True)\n"
                "(f/'Cargo.toml').write_text('[package]\\nname=\"mochios-appcore\"\\n')\n"
            )
            (root / "version.toml").write_text('release = "26.0.0"\nbuild = 1\n')
            for directory, executable in (("file", "files"), ("test.app", "test_app")):
                app = root / "applications" / directory
                app.mkdir(parents=True)
                (app / "manifest.toml").write_text('[package]\nkind = "application"\n')
                (app / "Cargo.toml").write_text(
                    f'[package]\nname="{executable}"\n[[bin]]\nname="{executable}"\n'
                    '[[bin]]\nname="auxiliary"\n'
                )
            binary = root / "bin"
            binary.mkdir()
            cargo = binary / "cargo"
            cargo.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$CARGO_CALL_LOG"\n')
            cargo.chmod(0o755)
            log = root / "cargo.log"
            env = dict(os.environ, PATH=f"{binary}:{os.environ['PATH']}", CARGO_CALL_LOG=str(log))
            subprocess.run(["bash", str(scripts / "preview-app.sh"), "test", "all"], env=env, check=True)
            command = log.read_text()
            self.assertEqual(len(command.splitlines()), 2)
            self.assertIn("--workspace --bin files --bin test_app", command.splitlines()[1])
            self.assertNotIn("auxiliary", command)
            self.assertEqual(command.count("mochios-appcore.path="), 2)
            self.assertIn("-p viewkit --lib", command)
            self.assertIn("-p mochios-appcore", command.splitlines()[0])
            self.assertIn("-p mochios-file-publication", command.splitlines()[0])
            self.assertIn("mochios-appcore.path=", command)
            self.assertIn("out/build/preview/frameworks/appcore", command)

            for alias, expected in (("files", "files"), ("file", "files"), ("test-app", "test_app")):
                with self.subTest(alias=alias):
                    log.write_text("")
                    subprocess.run(["bash", str(scripts / "preview-app.sh"), alias, "--test"], env=env, check=True)
                    single = log.read_text().splitlines()
                    self.assertEqual(len(single), 1)
                    self.assertEqual(single[0], command.splitlines()[1].split(" --bin ")[0] + " --bin " + expected)

    def test_catalog_uses_declared_binary_instead_of_directory_name(self):
        spec = importlib.util.spec_from_file_location("preview_catalog", ROOT / "scripts/dev/preview_catalog.py")
        catalog = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(catalog)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app = root / "applications/arbitrary-browser"
            (app / "src").mkdir(parents=True)
            (app / "Cargo.toml").write_text('[package]\nname="web-browser"\nversion="0.1.0"\n')
            (app / "manifest.toml").write_text('[package]\nkind="application"\n')
            (app / "src/main.rs").write_text('fn main() {}\n')
            self.assertEqual(catalog.applications(root), [("arbitrary-browser", "web-browser")])

    def test_preparation_does_not_touch_identical_protocol_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            apps = ("binder", "file", "settings", "edit", "terminal", "terra", "appstore", "system-monitor",
                    "viewer", "calendar", "calculator", "mail", "keychain", "disk-utility", "fonts",
                    "installer", "test.app")
            for name in apps:
                app = root / "applications" / name
                app.mkdir(parents=True)
                (app / "Cargo.toml").write_text(f'[workspace]\n[package]\nname="{name}"\nversion="0.1.0"\n')
                (app / "manifest.toml").write_text('[package]\nkind="application"\n')
                (app / "src").mkdir()
                (app / "src/main.rs").write_text('fn main() {}\n')
            store = root / "applications/appstore"
            (store / "manifest.toml").write_text('[package]\nkind="application"\n[application]\nresources=["initial-apps.json"]\n')
            (store / "initial-apps.json").write_text('{"format":1,"applications":[]}')
            protocol = root / "applications/binder/crates/binder_protocol/src"
            protocol.mkdir(parents=True)
            source = protocol / "lib.rs"
            source.write_text("pub const VALUE: u32 = 1;\n")
            (root / "applications/binder/Cargo.lock").write_text("version = 4\n")
            (root / "resources").mkdir()
            for name in ("tools/desktop-ime", "services/keychain"):
                path = root / name
                path.mkdir(parents=True)
                (path / "src").mkdir()
                (path / "Cargo.toml").write_text('[package]\nname="test"\nversion="0.1.0"\n')
            appcore = root / "tools/devkit/crates/appcore"
            (appcore / "src").mkdir(parents=True)
            original = '[package]\nname="mochios-appcore"\nversion="0.1.0"\n[lib]\ncrate-type=["rlib", "staticlib", "cdylib"]\n'
            (appcore / "Cargo.toml").write_text(original)
            (appcore / "src/lib.rs").write_text("pub fn example() {}\n")
            command = ["python3", str(ROOT / "scripts/dev/prepare-preview.py"), str(root)]
            subprocess.run(command, check=True)
            generated = root / "out/build/preview/frameworks/appcore"
            self.assertIn('crate-type = ["rlib"]', (generated / "Cargo.toml").read_text())
            self.assertEqual((appcore / "Cargo.toml").read_text(), original)
            self.assertTrue((generated / "src").is_symlink())
            # The root development Cargo config may still select the original
            # AppCore. Do not explicitly force a second package into the members.
            self.assertNotIn('"frameworks/appcore"', (root / "out/build/preview/Cargo.toml").read_text())
            self.assertIn('[profile.dev.package.mochios-viewkit-gpu-protocol]', (root / "out/build/preview/Cargo.toml").read_text())
            target = root / "out/build/preview/applications/binder/crates/binder_protocol/src/lib.rs"
            self.assertEqual((root / "out/build/preview/applications/appstore/initial-apps.json").read_text(), (store / "initial-apps.json").read_text())
            before = target.stat().st_mtime_ns
            os.utime(source, ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns + 10_000_000_000))
            subprocess.run(command, check=True)
            self.assertEqual(target.stat().st_mtime_ns, before)
            source.write_text("pub const VALUE: u32 = 2;\n")
            subprocess.run(command, check=True)
            self.assertEqual(target.read_text(), source.read_text())

            # A copied workspace may have live links into the original checkout
            # as well as dangling links left behind after a directory move.
            with tempfile.TemporaryDirectory() as other:
                moved = Path(other) / "workspace"
                shutil.copytree(root, moved, symlinks=True)
                preview = moved / "out/build/preview"
                app_link = preview / "applications/appstore/src"
                app_link.unlink()
                app_link.symlink_to(store / "src")
                core_link = preview / "frameworks/appcore/src"
                core_link.unlink()
                core_link.symlink_to(root / "missing")
                (moved / "applications/appstore/src/main.rs").write_text("fn main() { /* moved */ }")
                subprocess.run([*command[:-1], str(moved)], check=True)
                self.assertIn("moved", (app_link / "main.rs").read_text())
                self.assertEqual(core_link.resolve(), moved / "tools/devkit/crates/appcore/src")
                self.assertFalse(app_link.readlink().is_absolute())
                self.assertFalse(core_link.readlink().is_absolute())
                self.assertEqual((store / "src/main.rs").read_text(), "fn main() {}\n")
                before = app_link.lstat().st_mtime_ns
                subprocess.run([*command[:-1], str(moved)], check=True)
                self.assertEqual(app_link.lstat().st_mtime_ns, before)



if __name__ == "__main__":
    unittest.main()
