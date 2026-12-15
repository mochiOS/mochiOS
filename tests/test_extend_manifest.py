"""Host tests for scripts/mmake/extend-manifest.py (no build needed)."""

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "extend_manifest", ROOT / "scripts/mmake/extend-manifest.py"
)
extend_manifest = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(extend_manifest)

MANIFEST = """\
[[binary]]
file = "code-1"
kind = "application"
path = "/bin/first"
requires = ["a.b"]

[[binary]]
capability_profile = "coreutils.second"
file = "code-2"
kind = "application"
path = "/bin/second"

[[binary]]
file = "code-3"
kind = "application"
path = "/bin/third"
requires = [
    "c.d",
]

[package]
id = "org.example"
"""


class ExtendManifestTests(unittest.TestCase):
    def test_adds_a_new_requires_array(self):
        result = extend_manifest.extend(MANIFEST, "/bin/second", ["kernel.debug", "x.y"])
        block = result.split("[[binary]]")[2]
        self.assertIn('path = "/bin/second"', block)
        self.assertIn('requires = ["kernel.debug", "x.y"]', block)
        self.assertIn('requires = ["a.b"]', result)

    def test_merges_and_deduplicates_an_existing_array(self):
        result = extend_manifest.extend(MANIFEST, "/bin/first", ["a.b", "new.cap"])
        self.assertIn('requires = ["a.b", "new.cap"]', result)
        self.assertEqual(result.count('"a.b"'), 1)
        result = extend_manifest.extend(MANIFEST, "/bin/third", ["c.d", "e.f"])
        self.assertIn('"e.f",', result)
        self.assertEqual(result.count('"c.d"'), 1)

    def test_leaves_other_entries_untouched(self):
        result = extend_manifest.extend(MANIFEST, "/bin/first", ["z.z"])
        self.assertIn('capability_profile = "coreutils.second"', result)
        self.assertIn('[package]\nid = "org.example"', result)

    def test_rejects_missing_binary_and_bad_capability(self):
        with self.assertRaises(ValueError):
            extend_manifest.extend(MANIFEST, "/bin/missing", ["a.b"])
        with self.assertRaises(ValueError):
            extend_manifest.extend(MANIFEST, "/bin/first", ["Bad Cap"])

    def test_last_block_extends_to_eof(self):
        text = '[[binary]]\npath = "/bin/last"\n'
        result = extend_manifest.extend(text, "/bin/last", ["x.y"])
        self.assertIn('requires = ["x.y"]', result)

    def test_requires_before_path_is_merged(self):
        text = '[[binary]]\nrequires = ["a.b"]\npath = "/bin/early"\n'
        result = extend_manifest.extend(text, "/bin/early", ["a.b", "c.d"])
        self.assertIn('requires = ["a.b", "c.d"]', result)
        self.assertEqual(result.count('"a.b"'), 1)

    def test_clear_profile_only_touches_the_target(self):
        result = extend_manifest.extend(
            MANIFEST, "/bin/second", [], clear_profile=True
        )
        self.assertNotIn('capability_profile = "coreutils.second"', result)
        self.assertIn('path = "/bin/second"', result)

    def test_output_may_equal_the_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.toml"
            path.write_text(MANIFEST, encoding="utf-8")
            script = ROOT / "scripts/mmake/extend-manifest.py"
            subprocess.run(
                [
                    sys.executable, str(script),
                    "--manifest", str(path),
                    "--binary", "/bin/first",
                    "--capability", "new.cap",
                    "--output", str(path),
                ],
                check=True,
                capture_output=True,
            )
            self.assertIn('requires = ["a.b", "new.cap"]', path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
