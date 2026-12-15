import importlib.util
import io
import json
import sys
import tarfile
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "mochipkg.py"
SPEC = importlib.util.spec_from_file_location("mochipkg", SCRIPT)
mochipkg = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("mochipkg", mochipkg)
SPEC.loader.exec_module(mochipkg)

CONFIG_TEXT = """
format = 1

[package]
id = "org.mochios.hello"
name = "hello"
version = "1.0.0"
vendor = "mochiOS Project"
kind = "binary"
architecture = "x86_64"
abi = "mochios-1"

[[payload]]
source = "hello"
path = "/bin/hello"
mode = "0755"
binary = true
requires = ["process.basic", "ipc.client"]

[[payload]]
source = "data"
path = "/libraries/data"
mode = "0644"

[release]
repository = "mochiOS/app-distribution-test"
tag = "v{version}"
asset = "{id}-{version}-{architecture}.mpkg"
min_os_version = "26.0.0"
"""

MANIFEST_TEXT = """
format = 1

[package]
id = "org.mochios.hello"
name = "hello"
version = "1.0.0"
vendor = "mochiOS Project"
kind = "binary"
architecture = "x86_64"
abi = "mochios-1"

[[file]]
id = "payload-1"
path = "$/hello"
digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
size = 5
mode = "0755"

[[binary]]
path = "/bin/hello"
file = "payload-1"
kind = "application"
requires = ["ipc.client"]
"""


def make_mpkg(manifest: str = MANIFEST_TEXT, certificate: bytes | None = None) -> bytes:
    tar_buffer = io.BytesIO()
    with tarfile.open(
        fileobj=tar_buffer, mode="w", format=tarfile.USTAR_FORMAT
    ) as archive:
        entries = {"manifest.toml": manifest.encode("utf-8")}
        if certificate is not None:
            entries["signatures/developer.cert"] = certificate
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))
    tar_bytes = tar_buffer.getvalue()
    header = (
        b"MPKG"
        + b"\x01\x00"
        + b"\x00\x00"
        + b"\x20\x00"
        + b"\x00\x00"
        + len(tar_bytes).to_bytes(8, "little")
        + b"\x00" * 12
    )
    return header + tar_bytes


class ReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = self.root / "mochios-package.toml"
        self.config.write_text(CONFIG_TEXT, encoding="utf-8")
        self.package = self.root / "signed.mpkg"
        self.package.write_bytes(make_mpkg())
        self.output = self.root / "release"

    def release_args(self, **overrides) -> Namespace:
        values = {
            "config": self.config,
            "package": self.package,
            "output": self.output,
            "base_url": None,
            "repository": "mochiOS/app-distribution-test",
            "allow_test_identity": False,
            "min_os_version": None,
            "root_public_key": None,
            "unix_time": None,
            "msign": None,
            "allow_custom_tag": False,
        }
        values.update(overrides)
        return Namespace(**values)

    def test_release_writes_expected_assets_and_manifest_requires(self) -> None:
        mochipkg.command_release(self.release_args())

        names = sorted(path.name for path in self.output.iterdir())
        self.assertEqual(
            names,
            [
                "org.mochios.hello-1.0.0-x86_64.mpkg",
                "org.mochios.hello-1.0.0-x86_64.mpkg.sha256",
                "release.json",
            ],
        )
        metadata = json.loads(
            (self.output / "release.json").read_text(encoding="utf-8")
        )
        asset = self.output / "org.mochios.hello-1.0.0-x86_64.mpkg"
        self.assertEqual(metadata["sha256"], mochipkg.sha256_file(asset))
        # The MPKG manifest only requires ipc.client; the config also lists
        # process.basic, which must not leak into release.json.
        self.assertEqual(metadata["requires"], ["ipc.client"])
        self.assertEqual(metadata["tag"], "v1.0.0")
        self.assertEqual(metadata["min_os_version"], "26.0.0")
        self.assertFalse(metadata["test_identity"])
        self.assertEqual(metadata["repository"], "mochiOS/app-distribution-test")
        self.assertTrue(
            metadata["download_url"].endswith(
                "/v1.0.0/org.mochios.hello-1.0.0-x86_64.mpkg"
            )
        )

    def test_release_rejects_manifest_identity_mismatch(self) -> None:
        mismatched = self.root / "mismatched.mpkg"
        mismatched.write_bytes(
            make_mpkg(MANIFEST_TEXT.replace('version = "1.0.0"', 'version = "2.0.0"'))
        )
        with self.assertRaisesRegex(mochipkg.DistributionError, "does not match"):
            mochipkg.command_release(
                self.release_args(package=mismatched, output=self.root / "other")
            )

    def test_release_restores_existing_outputs_on_failure(self) -> None:
        self.output.mkdir()
        target = self.output / "org.mochios.hello-1.0.0-x86_64.mpkg"
        checksum = self.output / "org.mochios.hello-1.0.0-x86_64.mpkg.sha256"
        metadata_path = self.output / "release.json"
        target.write_bytes(b"old asset")
        checksum.write_bytes(b"old checksum")
        metadata_path.write_bytes(b"old metadata")

        original = mochipkg.atomic_write
        state = {"failed": False}

        def flaky(path: Path, data: bytes) -> None:
            if Path(path).name == "release.json" and not state["failed"]:
                state["failed"] = True
                raise OSError("injected failure")
            original(path, data)

        with mock.patch.object(mochipkg, "atomic_write", new=flaky):
            with self.assertRaises(OSError):
                mochipkg.command_release(self.release_args())

        self.assertTrue(state["failed"])
        self.assertEqual(target.read_bytes(), b"old asset")
        self.assertEqual(checksum.read_bytes(), b"old checksum")
        self.assertEqual(metadata_path.read_bytes(), b"old metadata")

    def test_release_cleans_new_outputs_on_failure(self) -> None:
        original = mochipkg.atomic_write
        state = {"failed": False}

        def flaky(path: Path, data: bytes) -> None:
            if Path(path).name == "release.json" and not state["failed"]:
                state["failed"] = True
                raise OSError("injected failure")
            original(path, data)

        with mock.patch.object(mochipkg, "atomic_write", new=flaky):
            with self.assertRaises(OSError):
                mochipkg.command_release(self.release_args())

        self.assertEqual(list(self.output.iterdir()), [])

    def test_release_requires_test_identity_gate(self) -> None:
        certificate = mochipkg.fixture_certificate()
        test_package = self.root / "test-identity.mpkg"
        test_package.write_bytes(make_mpkg(certificate=certificate))

        mochipkg.command_release(
            self.release_args(package=test_package, output=self.root / "test")
        )
        metadata = json.loads(
            (self.root / "test" / "release.json").read_text(encoding="utf-8")
        )
        self.assertTrue(metadata["test_identity"])

        with self.assertRaisesRegex(mochipkg.DistributionError, "allow-test-identity"):
            mochipkg.command_release(
                self.release_args(
                    package=test_package,
                    output=self.root / "production",
                    repository="mochiOS/app-distribution",
                )
            )

        mochipkg.command_release(
            self.release_args(
                package=test_package,
                output=self.root / "allowed",
                repository="mochiOS/app-distribution",
                allow_test_identity=True,
            )
        )

    def test_custom_tag_requires_opt_in(self) -> None:
        config = self.root / "custom-tag.toml"
        config.write_text(
            CONFIG_TEXT.replace('tag = "v{version}"', 'tag = "release-{version}"'),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(mochipkg.DistributionError, "allow-custom-tag"):
            mochipkg.command_release(
                self.release_args(config=config, output=self.root / "rejected")
            )
        mochipkg.command_release(
            self.release_args(
                config=config,
                output=self.root / "accepted",
                allow_custom_tag=True,
            )
        )
        metadata = json.loads(
            (self.root / "accepted" / "release.json").read_text(encoding="utf-8")
        )
        self.assertEqual(metadata["tag"], "release-1.0.0")


class AtomicWriteTests(unittest.TestCase):
    def test_atomic_write_removes_temporary_file_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "output.bin"
            target.write_bytes(b"old")
            with mock.patch.object(
                mochipkg.os, "replace", side_effect=OSError("injected failure")
            ):
                with self.assertRaises(OSError):
                    mochipkg.atomic_write(target, b"new")
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual([path.name for path in root.iterdir()], ["output.bin"])


class MinOsVersionTests(unittest.TestCase):
    def test_priority_is_argument_then_config_then_default(self) -> None:
        release = {"min_os_version": "26.0.0"}
        self.assertEqual(
            mochipkg.resolve_min_os_version("27.0.0", release), "27.0.0"
        )
        self.assertEqual(mochipkg.resolve_min_os_version(None, release), "26.0.0")
        self.assertEqual(mochipkg.resolve_min_os_version(None, {}), "0.0.0")

    def test_rejects_invalid_values(self) -> None:
        for value in ["1.0 0", "1.0/0", "1..0"]:
            with self.assertRaises(mochipkg.DistributionError):
                mochipkg.resolve_min_os_version(value, {})


class MaterializeTests(unittest.TestCase):
    def test_path_content_and_fixture_selection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / "fixture.key"
            fixture.write_text("fixture", encoding="utf-8")
            destination = root / "destination.key"

            source = root / "source.key"
            source.write_text("from-file", encoding="utf-8")
            mochipkg._materialize(
                str(source), destination, fixture, decode_base64=False
            )
            self.assertEqual(destination.read_text(encoding="utf-8"), "from-file")

            mochipkg._materialize(
                "c29tZS1rZXk=", destination, fixture, decode_base64=False
            )
            self.assertEqual(
                destination.read_text(encoding="utf-8"), "c29tZS1rZXk="
            )

            mochipkg._materialize(None, destination, fixture, decode_base64=False)
            self.assertEqual(destination.read_text(encoding="utf-8"), "fixture")

            with self.assertRaisesRegex(
                mochipkg.DistributionError, "does not exist"
            ):
                mochipkg._materialize(
                    "missing/developer.key",
                    destination,
                    fixture,
                    decode_base64=False,
                )


class TestIdentityTests(unittest.TestCase):
    def test_gate(self) -> None:
        mochipkg.require_test_identity_allowed(
            "mochiOS/app-distribution-test", False
        )
        with self.assertRaises(mochipkg.DistributionError):
            mochipkg.require_test_identity_allowed(
                "mochiOS/app-distribution", False
            )
        mochipkg.require_test_identity_allowed("mochiOS/app-distribution", True)
        with self.assertRaises(mochipkg.DistributionError):
            mochipkg.require_test_identity_allowed(None, False)

    def test_missing_fixture_is_not_an_error(self) -> None:
        certificate = mochipkg.fixture_certificate()
        self.assertTrue(mochipkg.is_test_certificate(certificate))
        self.assertFalse(mochipkg.is_test_certificate(None))
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(
                mochipkg, "repository_root", return_value=Path(directory)
            ):
                self.assertFalse(mochipkg.is_test_certificate(certificate))


if __name__ == "__main__":
    unittest.main()
