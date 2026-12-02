#!/usr/bin/env python3
"""Exercise native smart-filter routing on a private, hardware-free graph."""

import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time

from test_pipewire import wait_for

GRAPH = Path(__file__).resolve().parents[1] / 'integration/speaker-filter.conf'
SPEAKER = 'test.xps.speakers'
CAPTURE = 'nova.xps.dsp.input'
PLAYBACK = 'nova.xps.dsp.output'
EXTERNAL = ('headphones', 'bluetooth', 'hdmi', 'usb')


def run(root, build, *, plugin_available=True):
    pw_conf = root / 'config/pipewire/pipewire.conf.d'
    wp_conf = root / 'config/wireplumber/wireplumber.conf.d'
    for path in (pw_conf, wp_conf, root / 'run', root / 'home', root / 'data', root / 'state'):
        path.mkdir(mode=0o700, parents=True)
    env = {
        'PATH': os.environ['PATH'], 'HOME': str(root / 'home'),
        'DBUS_SESSION_BUS_ADDRESS': os.environ['DBUS_SESSION_BUS_ADDRESS'],
        'XDG_RUNTIME_DIR': str(root / 'run'), 'PIPEWIRE_RUNTIME_DIR': str(root / 'run'),
        'XDG_CONFIG_HOME': str(root / 'config'), 'XDG_CONFIG_DIRS': str(root / 'no-system-config'),
        'XDG_DATA_HOME': str(root / 'data'), 'XDG_STATE_HOME': str(root / 'state'),
        'LV2_PATH': str(build if plugin_available else root / 'missing-lv2'), 'LC_ALL': 'C',
        'GIO_USE_VFS': 'local',
    }
    (wp_conf / '95-no-hardware.conf').write_text('''
wireplumber.profiles = { main = {
 hardware.audio = disabled
 hardware.bluetooth = disabled
 hardware.video-capture = disabled
} }
''')
    assert GRAPH.is_file(), 'speaker smart-filter graph is missing'
    config = GRAPH.read_text()
    (pw_conf / '95-filter.conf').write_text(config.replace('nova.xps.speaker-only', SPEAKER))
    children = []

    def start(*args, **kwargs):
        with (root / f'{len(children):02}-{args[0]}.log').open('wb') as log:
            proc = sp.Popen(args, env=env, stdout=log, stderr=sp.STDOUT, **kwargs)
        children.append(proc)
        return proc

    def call(*args):
        return sp.check_output(args, env=env, timeout=5, text=True)

    def snapshot():
        objects = json.loads(call('pw-dump'))
        nodes = {o['id']: o['info']['props'] for o in objects if o['type'] == 'PipeWire:Interface:Node'}
        assert not any(p.get('device.api') in {'alsa', 'bluez5', 'v4l2', 'libcamera'}
                       or 'api.alsa.path' in p for p in nodes.values()), 'hardware node in private graph'
        names = {i: p.get('node.name', '?') for i, p in nodes.items()}
        links = [(names.get(o['info']['output-node-id']), names.get(o['info']['input-node-id']))
                 for o in objects if o['type'] == 'PipeWire:Interface:Link'
                 and o['info']['state'] == 'active']
        return {name: i for i, name in names.items()}, links

    def sink(name):
        call('pw-cli', 'create-node', 'adapter', json.dumps({
            'factory.name': 'support.null-audio-sink', 'media.class': 'Audio/Sink',
            'node.name': name, 'object.linger': True, 'audio.position': ['FL', 'FR'],
        }))
        wait_for(lambda: name in snapshot()[0], f'creation of {name}')

    def play(name, target=None):
        args = ['pw-play', '--raw', '--rate', '48000', '--channels', '2', '-P',
                json.dumps({'node.name': name})]
        if target is not None:
            args += ['--target', target]
        return start(*args, '/dev/zero')

    def expect(name, target):
        wait_for(lambda: snapshot()[1].count((name, target)) == 2, f'stereo link {name} -> {target}')
        assert [dst for src, dst in snapshot()[1] if src == name] == [target, target]

    def stays_disconnected():
        for _ in range(5):
            names, links = snapshot()
            assert PLAYBACK in names and not any(src == PLAYBACK for src, _ in links), (names, links)
            time.sleep(.06)

    try:
        core = start('pipewire')
        wait_for(lambda: (root / 'run/pipewire-0').is_socket() or core.poll() is not None, 'private core')
        assert core.poll() is None, 'private core exited'
        wp = start('wireplumber')
        if not plugin_available:
            for name in (SPEAKER, 'test.headphones'):
                sink(name)
                play(f'app.{name}', name)
                expect(f'app.{name}', name)
            assert {CAPTURE, PLAYBACK}.isdisjoint(snapshot()[0])
            assert 'urn:nova:xps9520:dsp' in (root / '00-pipewire.log').read_text()
            print('Private routing: missing LV2 leaves speaker and headphone playback direct.')
            return
        wait_for(lambda: {CAPTURE, PLAYBACK} <= set(snapshot()[0]), 'filter nodes')
        for name in EXTERNAL:
            sink(f'test.{name}')
        for name in EXTERNAL:
            play(f'app.{name}', f'test.{name}')
            expect(f'app.{name}', f'test.{name}')
        stays_disconnected()

        sink(SPEAKER)
        call('wpctl', 'set-default', str(snapshot()[0][SPEAKER]))
        play('app.default')
        expect('app.default', CAPTURE)
        expect(PLAYBACK, SPEAKER)
        for name in EXTERNAL:
            expect(f'app.{name}', f'test.{name}')

        call('wpctl', 'set-default', str(snapshot()[0]['test.headphones']))
        expect('app.default', 'test.headphones')
        call('wpctl', 'set-default', str(snapshot()[0][SPEAKER]))
        expect('app.default', CAPTURE)
        expect(PLAYBACK, SPEAKER)

        call('pw-cli', 'destroy', str(snapshot()[0][SPEAKER]))
        wait_for(lambda: SPEAKER not in snapshot()[0], 'speaker removal')
        stays_disconnected()
        for name in EXTERNAL:
            expect(f'app.{name}', f'test.{name}')
        wp.terminate()
        assert wp.wait(timeout=5) in (0, -15)
        start('wireplumber')
        for name in EXTERNAL:
            expect(f'app.{name}', f'test.{name}')
        stays_disconnected()
        sink(SPEAKER)
        play('app.reconnected', SPEAKER)
        expect('app.reconnected', CAPTURE)
        expect(PLAYBACK, SPEAKER)
        print('Private routing: stereo DSP only on synthetic speaker; 4 direct outputs; no fallback across removal/restart.')
    except Exception:
        print('Last graph:', snapshot() if (root / 'run/pipewire-0').is_socket() else '(no socket)', file=sys.stderr)
        for path in sorted(root.glob('*.log')):
            print(f'--- {path.name} ---\n{path.read_text(errors="replace")[-4000:]}', file=sys.stderr)
        raise
    finally:
        for proc in reversed(children):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=4)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='xps-routing-') as name:
        build = Path(sys.argv[1]).resolve()
        run(Path(name) / 'with-plugin', build)
        run(Path(name) / 'without-plugin', build, plugin_available=False)
