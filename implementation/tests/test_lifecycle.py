import contextlib
import importlib.util
import io
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / 'integration/xps-audio.py'
SPEC = importlib.util.spec_from_file_location('xps_audio', SCRIPT)
AUDIO = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIO)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='xps-lifecycle-')
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.build = self.root / 'build'
        self.bundle = self.build / 'xps9520.lv2'
        self.bundle.mkdir(parents=True)
        self.data = self.root / 'data'
        self.target = self.data / 'xps-audio/xps9520-staged.lv2'
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {'XDG_DATA_HOME': str(self.data),
                                'XDG_CONFIG_HOME': str(self.root / 'config')}).start()
        for name in AUDIO.FILES:
            (self.bundle / name).write_bytes(name.encode())

    def cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            status = AUDIO.main(list(args))
        return status, output.getvalue()

    def test_enable_refuses_shared_route(self):
        status, message = self.cli('enable')
        self.assertNotEqual(status, 0)
        self.assertIn('no isolated speaker endpoint', message)
        self.assertFalse(self.data.exists())

    def test_wrong_model_cannot_stage(self):
        with patch.object(AUDIO, 'platform_check', return_value=(False, 'DMI mismatch')):
            self.assertNotEqual(self.cli('install', '--build', str(self.build))[0], 0)
        self.assertFalse(self.data.exists())

    def test_install_update_and_uninstall_only_stage(self):
        with patch.object(AUDIO, 'platform_check', return_value=(True, 'validated fixture')):
            for verb, content in (('install', b'first'), ('install', b'first'), ('update', b'new')):
                (self.bundle / 'xps9520.so').write_bytes(content)
                self.assertEqual(self.cli(verb, '--build', str(self.build))[0], 0)
                self.assertEqual((self.target / 'xps9520.so').read_bytes(), content)
                self.assertIn('Staged: True', self.cli('status')[1])
                self.assertIn('Enabled: no', self.cli('status')[1])
            self.assertEqual(self.cli('disable')[0], 0)
            self.assertTrue(self.target.exists())
            for _ in range(2):
                self.assertEqual(self.cli('uninstall')[0], 0)
                self.assertFalse(self.target.exists())
        self.assertFalse((self.root / 'config').exists())

    def test_refuses_unowned_target(self):
        self.target.mkdir(parents=True)
        original = self.target / 'keep'
        original.write_text('user data')
        with patch.object(AUDIO, 'platform_check', return_value=(True, 'validated fixture')):
            self.assertNotEqual(self.cli('install', '--build', str(self.build))[0], 0)
        self.assertNotEqual(self.cli('uninstall')[0], 0)
        self.assertEqual(original.read_text(), 'user data')

    def test_incomplete_update_leaves_staged_version(self):
        with patch.object(AUDIO, 'platform_check', return_value=(True, 'validated fixture')):
            self.assertEqual(self.cli('install', '--build', str(self.build))[0], 0)
            (self.bundle / 'xps9520.so').unlink()
            self.assertNotEqual(self.cli('update', '--build', str(self.build))[0], 0)
        self.assertEqual((self.target / 'xps9520.so').read_bytes(), b'xps9520.so')


if __name__ == '__main__':
    unittest.main(verbosity=2)
