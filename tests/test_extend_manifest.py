"""Host tests for scripts/mmake/extend-manifest.py (no build needed)."""

import importlib.util
from pathlib import Path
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
        self.assertIn(
            'path = "/bin/second"\nrequires = ["kernel.debug", "x.y"]', result
        )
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


if __name__ == "__main__":
    unittest.main()
