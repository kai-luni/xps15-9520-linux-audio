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

    def test_enable_needs_staged_bundle_and_host_plugin(self):
        with patch.object(AUDIO, 'platform_check', return_value=(True, 'validated fixture')):
            status, message = self.cli('enable')
            self.assertNotEqual(status, 0)
            self.assertIn('nothing staged', message)
            self.assertEqual(self.cli('install', '--build', str(self.build))[0], 0)
            status, message = self.cli('enable')
            self.assertNotEqual(status, 0)
            self.assertIn('LV2 host plugin copy missing', message)
        self.assertFalse((self.root / 'config').exists())

    def test_enable_disable_round_trip(self):
        calls = []
        patch.object(AUDIO, 'run', side_effect=lambda *a: calls.append(a) or (0, '')).start()
        patch.object(AUDIO.subprocess, 'Popen').start()
        spa = self.root / 'spa.so'
        spa.write_bytes(b'spa')
        autostart = self.root / 'config/autostart' / AUDIO.EE_AUTOSTART
        autostart.parent.mkdir(parents=True)
        autostart.write_text('[Desktop Entry]\nExec=easyeffects --hide-window --service-mode\n')
        unrelated = self.root / 'config/wireplumber/wireplumber.conf.d/50-mine.conf'
        unrelated.parent.mkdir(parents=True)
        unrelated.write_text('mine')
        with patch.object(AUDIO, 'platform_check', return_value=(True, 'validated fixture')):
            self.assertEqual(self.cli('install', '--build', str(self.build), '--spa-lv2', str(spa),
                                      '--spa-version', '1.6.2-1ubuntu1.3')[0], 0)
            for _ in range(2):  # idempotent
                self.assertEqual(self.cli('enable')[0], 0)
        files = AUDIO.managed_files()
        self.assertEqual(len(files), 7)
        for path in files:
            self.assertTrue(AUDIO.owned(path), path)
        conf = (self.data / 'xps-audio/nova-xps-dsp.conf').read_text()
        self.assertEqual(conf.count('alsa_output.pci-0000_00_1f.3.nova-speaker'), 2)
        self.assertNotIn('speaker-only', conf)
        self.assertIn('libpipewire-module-protocol-native', conf)
        self.assertIn('makeup = 26', conf)
        self.assertEqual(conf.count('context.modules = ['), 1)
        self.assertNotIn('nofail ]\n    args', conf)
        self.assertLess(conf.index('protocol-native'), conf.index('module-filter-chain'))
        self.assertTrue(os.access(self.data / 'xps-audio/nova-xps-dsp.sh', os.X_OK))
        self.assertFalse(autostart.exists())
        self.assertIn(('systemctl', '--user', 'enable', AUDIO.SERVICE), calls)
        self.assertIn(('systemctl', '--user', 'restart', 'wireplumber.service'), calls)
        self.assertIn('Enabled: yes', self.cli('status')[1])
        self.assertNotEqual(self.cli('uninstall')[0], 0)  # must disable first
        self.assertEqual(self.cli('disable')[0], 0)
        for path in files:
            self.assertFalse(path.exists(), path)
        self.assertIn('Exec=easyeffects', autostart.read_text())
        self.assertEqual(unrelated.read_text(), 'mine')
        self.assertIn(('systemctl', '--user', 'disable', '--now', AUDIO.SERVICE), calls)
        self.assertIn('Enabled: no', self.cli('status')[1])
        self.assertEqual(self.cli('uninstall')[0], 0)
        self.assertFalse((self.data / 'xps-audio/spa-lv2.so').exists())

    def test_enable_refuses_foreign_file(self):
        patch.object(AUDIO, 'run', return_value=(0, '')).start()
        spa = self.root / 'spa.so'
        spa.write_bytes(b'spa')
        foreign = self.root / 'config/wireplumber/wireplumber.conf.d/90-nova-xps9520.conf'
        foreign.parent.mkdir(parents=True)
        foreign.write_text('user file')
        with patch.object(AUDIO, 'platform_check', return_value=(True, 'validated fixture')):
            self.cli('install', '--build', str(self.build), '--spa-lv2', str(spa), '--spa-version', 'x')
            status, message = self.cli('enable')
        self.assertNotEqual(status, 0)
        self.assertIn('not owned', message)
        self.assertEqual(foreign.read_text(), 'user file')
        self.assertFalse((self.data / 'xps-audio/nova-xps-dsp.conf').exists())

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
            with patch.object(AUDIO, 'run', return_value=(0, '')):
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
