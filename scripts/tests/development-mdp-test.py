#!/usr/bin/env python3
"""Exercise a real producer-to-mmake composition without OS builds or a VM."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from testing import inbox

MDP = ROOT / 'tools/mdp/mdp'


class CompositionTests(unittest.TestCase):
    def test_project_to_root_composition_and_tamper_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mdp.toml').write_text('''format = 1
[package]
name = "example"
version = "1"
target = "test-target"
abi = "test-abi"
[build]
command = ["python3", "-c", "from pathlib import Path; Path('Example.mpkg').write_bytes(b'opaque test package')"]
[[files]]
source = "Example.mpkg"
area = "system"
destination = "applications/Example.mpkg"
''')
            for argv in (['lock'], ['sync'], ['build'], ['pack', '--output', 'example.tar.mdp']):
                subprocess.run([str(MDP), *argv], cwd=root, check=True, capture_output=True)
            (root / 'mdp.assembly.toml').write_text('''format = 1
target = "test-target"
abi = "test-abi"
[[artifacts]]
path = "example.tar.mdp"
''')
            subprocess.run([str(MDP), 'lock-assembly'], cwd=root, check=True, capture_output=True)
            # An assembly must not invoke the producer, even if its sources are gone.
            (root / 'mdp.toml').unlink()
            (root / 'Example.mpkg').unlink()
            output = root / 'assembled'
            command = ['mmake', '-v', 'mdp-assemble']
            env = dict(os.environ, MDP_ASSEMBLY_LOCK=str(root / 'mdp.assembly.lock'), MDP_OUTPUT=str(output))
            result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((output / 'tree/system/applications/Example.mpkg').read_bytes(), b'opaque test package')
            self.assertTrue((output / 'receipt.json').is_file())
            with (root / 'example.tar.mdp').open('ab') as stream:
                stream.write(b'tampered')
            env['MDP_OUTPUT'] = str(root / 'bad-output')
            result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('hash mismatch', result.stdout + result.stderr)
            self.assertFalse((root / 'bad-output').exists())


@unittest.skipUnless(all(shutil.which(cmd) for cmd in ('debugfs', 'sfdisk', 'mkfs.ext2')),
                     'requires the Linux image tools')
class PackageTransferTests(unittest.TestCase):
    def test_persistent_disk_is_rejected_before_access(self):
        result = subprocess.run([sys.executable, inbox.__file__], capture_output=True, text=True,
                                env=dict(os.environ, MDEV_DISK_MODE='persistent', MDEV_RUNTIME_DIR='/unused'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fresh mdev disk', result.stderr)

    def test_readback_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            disk = root / 'disk.img'
            with disk.open('wb') as out:
                out.truncate(12 * 1024 * 1024)
            inbox.run(['sfdisk', disk], input=f'label: gpt\nstart=2048,size=16384,type={inbox.DATA_PARTITION}\n')
            data = root / 'data'
            inbox.export_partition(disk, data)
            inbox.run(['mkfs.ext2', '-q', '-F', data])
            inbox.run(['debugfs', '-w', '-R', 'mkdir /tmp', data])
            inbox.import_partition(disk, data)
            package = root / 'Example "one"\n2.mpkg'
            package.touch()
            with self.assertRaises(ValueError):
                inbox.stage_package(disk, package)
            before = disk.read_bytes()
            package.write_bytes(b'x' * data.stat().st_size)
            with self.assertRaisesRegex(RuntimeError, 'guest Data has .*IMAGE_DATA_SIZE_MB'):
                inbox.stage_package(disk, package)
            self.assertEqual(disk.read_bytes(), before)
            package.write_bytes(bytes(range(256)) * 128)
            inbox.stage_package(disk, package)
            inbox.export_partition(disk, data)
            inbox.run(['debugfs', '-R', 'dump /tmp/install.mpkg guest', data], cwd=root)
            self.assertEqual((root / 'guest').read_bytes(), package.read_bytes())
            before = disk.read_bytes()
            package.write_bytes(b'new')
            with self.assertRaises(RuntimeError):
                inbox.stage_package(disk, package)
            self.assertEqual(disk.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
