#!/usr/bin/env python3
"""Bootstrap installs only expected local command links."""
import importlib.util
import os
import socket
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('bootstrap', ROOT / 'scripts/dev/bootstrap.py')
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


class BootstrapTests(unittest.TestCase):
    def test_install_idempotence_and_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'bin'
            bootstrap.install(ROOT, directory)
            bootstrap.install(ROOT, directory)
            for name in ('mdp', 'mdev'):
                result = subprocess.run([str(directory / name), '--help'], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((directory / name).is_symlink())

    def test_refuse_foreign_command_before_any_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'mdev').write_text('unrelated command')
            with self.assertRaises(ValueError):
                bootstrap.install(ROOT, directory)
            self.assertFalse((directory / 'mdp').exists())
            self.assertEqual((directory / 'mdev').read_text(), 'unrelated command')

    def test_refuse_foreign_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'mdp').symlink_to('/does-not-exist')
            with self.assertRaises(ValueError):
                bootstrap.install(ROOT, directory)

    def test_run_wrapper_preserves_configured_backend(self):
        """mmake's launcher must retain a VM's explicit settings on later runs."""
        md = ROOT / 'tools/mdev/mdev'
        name = 'wrapper-check-' + uuid.uuid4().hex[:12]
        store = ROOT / 'out/develop'
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            image = directory / 'base.img'
            image.write_bytes(b'base')
            backend = directory / 'backend'
            backend.write_text('#!/bin/sh\ntest "$EXAMPLE_SETTING" = preserved\n')
            backend.chmod(0o755)
            command = [str(md), '--directory', str(store)]
            subprocess.run([*command, 'create', name, '--image', str(image), '--runner', str(backend),
                            '--env', 'EXAMPLE_SETTING=preserved'], check=True, capture_output=True)
            try:
                result = subprocess.run(['bash', str(ROOT / 'scripts/dev/run-vm.sh')], cwd=ROOT,
                                        env=dict(os.environ, MDEV_NAME=name), capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            finally:
                subprocess.run([*command, 'remove', name, '--yes'], check=True, capture_output=True)


@unittest.skipIf(os.geteuid() == 0, 'the VM runner requires a regular user')
class DebugRunnerTests(unittest.TestCase):
    def test_private_debug_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            runtime = directory / 'runtime'
            disk = directory / 'disk.img'
            disk.touch()
            endpoint = runtime / 'debug/gdb.sock'
            qemu = directory / 'qemu-system-x86_64'
            qemu.write_text("""#!/usr/bin/env python3
import os, socket, sys, time
print(*sys.argv[1:], sep=chr(10))
if '-gdb' in sys.argv:
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(os.environ['MDEV_RUNTIME_DIR'] + '/debug/gdb.sock')
    listener.listen()
    time.sleep(.25)
""")
            qemu.chmod(0o700)
            env = dict(PATH=tmp + ':' + os.environ['PATH'], MDEV_RUNTIME_DIR=str(runtime),
                       MDEV_IMAGE=str(disk), OVMF_CODE=str(disk), OVMF_VARS_TEMPLATE=str(disk),
                       DEBUG_QEMU_AMD_IOMMU='n', QEMU_ACCELERATOR='tcg', DEBUG_QEMU_GPU_BACKEND='n',
                       DEBUG_QEMU_GUI='y', QEMU_NETWORK='n', QEMU_TCP_ECHO_SERVER='n',
                       QEMU_SECURE_BOOT='0', QEMU_QMP_DIAGNOSTICS='n')

            def launch(mode, legacy='n', success=True):
                result = subprocess.run(['bash', str(ROOT / 'scripts/runner.sh')], cwd=ROOT,
                                        env=dict(env, QEMU_GDB=mode, DEBUG_QEMU_DEBUG=legacy),
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                self.assertNotIn('-s', result.stdout.splitlines())
                self.assertEqual('target remote' in result.stdout, success and mode != 'off')
                return result.stdout.splitlines()

            args = launch('attach')
            self.assertIn('socket,id=localgdb,path=' + str(endpoint) + ',server=on,wait=off', args)
            self.assertIn('chardev:localgdb', args)
            self.assertNotIn('-S', args)
            self.assertEqual(endpoint.parent.stat().st_mode & 0o777, 0o700)
            self.assertFalse(endpoint.exists())
            self.assertIn('-S', launch('wait'))
            self.assertIn('-S', launch('', legacy='y'))
            with socket.socket(socket.AF_UNIX) as stale:
                stale.bind(str(endpoint))
            args = launch('off', legacy='y')
            self.assertFalse(endpoint.exists())
            self.assertNotIn('-gdb', args)
            self.assertNotIn('-S', args)
            launch('invalid', success=False)
            qemu.write_text('#!/bin/sh\nexit 1\n')
            launch('attach', success=False)
            endpoint.write_text('unrelated')
            launch('attach', success=False)
            self.assertEqual(endpoint.read_text(), 'unrelated')


if __name__ == '__main__':
    unittest.main()
