#!/usr/bin/env python3
"""Send audio through the LV2 using private PipeWire/WirePlumber and no hardware."""

import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import wave

import numpy as np


CHAIN = '''context.modules = [
 { name = libpipewire-module-filter-chain
   args = {
     node.description = "Private XPS DSP test"
     filter.graph = {
       nodes = [ { type = lv2 name = dsp plugin = "urn:nova:xps9520:dsp"
                   control = { volume = 0.44 stages = 255 gate = 1 } } ]
       inputs = [ "dsp:in_l" "dsp:in_r" ]
       outputs = [ "dsp:out_l" "dsp:out_r" ]
     }
     capture.props = {
       node.name = "nova-test-in" media.class = Audio/Sink
       audio.position = [ FL FR ]
     }
     playback.props = {
       node.name = "nova-test-out" media.class = Audio/Source
       audio.position = [ FL FR ]
     }
   }
 }
]
'''


def wait_for(test, why, timeout=7):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if test():
            return
        time.sleep(.06)
    raise RuntimeError(f'timed out: {why}')


def main(root, build, *, chain=CHAIN, configure=None, during_playback=None,
         tuning=.44, gain=1., stereo=False, makeup=0):
    for sub in ('run', 'conf/pipewire/pipewire.conf.d', 'conf/wireplumber/wireplumber.conf.d', 'data', 'state'):
        (root / sub).mkdir(mode=0o700, parents=True)
    (root / 'conf/pipewire/pipewire.conf.d/95-private-nova-test.conf').write_text(chain)
    (root / 'conf/wireplumber/wireplumber.conf.d/95-no-hardware.conf').write_text('''
wireplumber.profiles = { main = {
 hardware.audio = disabled
 hardware.bluetooth = disabled
 hardware.video-capture = disabled
} }
''')
    pulse_socket = root/'run/pulse/native'
    env = dict(os.environ, XDG_RUNTIME_DIR=str(root/'run'), PIPEWIRE_RUNTIME_DIR=str(root/'run'),
               XDG_CONFIG_HOME=str(root/'conf'), XDG_DATA_HOME=str(root/'data'), XDG_STATE_HOME=str(root/'state'),
               PIPEWIRE_REMOTE='pipewire-0', PIPEWIRE_CORE='pipewire-0', LV2_PATH=str(build), GIO_USE_VFS='local',
               PULSE_SERVER=f'unix:{pulse_socket}', PULSE_RUNTIME_PATH=str(pulse_socket.parent))
    for key in ('PIPEWIRE_CONFIG_DIR', 'PIPEWIRE_CONFIG_PREFIX', 'PIPEWIRE_CONFIG_NAME',
                'WIREPLUMBER_CONFIG_DIR', 'PULSE_CONFIG_PATH', 'PULSE_CLIENTCONFIG'):
        env.pop(key, None)
    children = []

    def start(args, log, **kwargs):
        with (root/log).open('wb') as stderr:
            proc = sp.Popen(args, env=env, stderr=stderr, **kwargs)
            children.append(proc)
            return proc

    def get_nodes():
        out = sp.check_output(['pw-dump'], env=env, timeout=4)
        return {v['id']: v['info']['props'] for v in json.loads(out)
                if v.get('type') == 'PipeWire:Interface:Node'}

    rate = 48000
    samples = np.arange(rate*(4 if during_playback else 2), dtype=np.float64)
    left = .035*np.sin(2*np.pi*997*samples/rate) + .008*np.sin(2*np.pi*14300*samples/rate)
    right = .026*np.sin(2*np.pi*701*samples/rate) if stereo else np.zeros_like(left)
    signal = np.column_stack((left, right))
    pcm = (signal*32768).astype('<i2')
    with wave.open(str(root/'input.wav'), 'wb') as dest:
        dest.setparams((2, 2, rate, 0, 'NONE', 'not compressed'))
        dest.writeframes(pcm.tobytes())
    expected = sp.check_output([build/'render', str(rate), str(tuning), '255', str(makeup)],
                               input=(pcm.astype('<f4')/32768).tobytes())
    expected = np.frombuffer(expected, '<f4').reshape(-1, 2)
    try:
        core = start(['pipewire'], 'pipewire.log')
        wait_for(lambda: (root/'run/pipewire-0').is_socket() or core.poll() is not None, 'private core')
        if core.poll() is not None:
            raise RuntimeError('private PipeWire exited')
        start(['wireplumber'], 'wireplumber.log')
        nodes = get_nodes()
        names = {p.get('node.name'): i for i, p in nodes.items()}
        assert {'nova-test-in', 'nova-test-out'} <= names.keys(), nodes
        assert not any(p.get('device.api') in {'alsa', 'bluez5'} or p.get('api.alsa.path')
                       for p in nodes.values()), nodes
        # Open the monitor first; a finite input stream should not loop back to any host node.
        cap = root/'capture.raw'
        rec = start(['pw-record', '--target', 'nova-test-out', '--format', 'f32',
                     '--rate', str(rate), '--channels', '2', '--raw', cap], 'record.log')
        wait_for(lambda: cap.exists() and cap.stat().st_size >= 8*256, 'private recorder running')
        if configure is not None:
            start(['pipewire-pulse'], 'pulse.log')
            wait_for(pulse_socket.is_socket, 'private Pulse socket')
            configure(env)
        play = start(['pw-play', '--target', 'nova-test-in', root/'input.wav'], 'play.log')
        if during_playback is not None:
            during_playback(env, play, cap, rate)
        if play.wait(timeout=8) != 0:
            raise RuntimeError('private playback failed')
        time.sleep(.2)
        rec.terminate()
        rec.wait(timeout=4)
        data = np.fromfile(cap, '<f4').reshape(-1, 2)
        from scipy.signal import correlate
        lag = int(np.argmax(correlate(data[:, 0], expected[:, 0], mode='full', method='fft'))) - len(expected) + 1
        skip = 2 if during_playback else 0
        start_frame = int((.25+skip)*rate)
        end_frame = int((1.75+skip)*rate)
        observed = data[lag+start_frame:lag+end_frame]
        ref = expected[start_frame:end_frame]*gain
        rms = lambda x: float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64)**2)))
        error = rms(observed-ref) / rms(ref)
        assert np.isfinite(error) and error < .005, f'LV2 signal differs: relative RMS {error:.6f}, lag {lag}'
        print(f'Private PipeWire LV2: {len(observed)} aligned stereo frames, relative RMS error={error:.6f}, no ALSA/BT nodes')
    except Exception:
        for name in ('pipewire.log', 'wireplumber.log', 'pulse.log', 'record.log', 'play.log'):
            p = root/name
            if p.exists():
                print(f'--- {name} ---\n{p.read_text(errors="replace")[-4000:]}', file=sys.stderr)
        raise
    finally:
        for p in reversed(children):
            if p.poll() is None:
                p.terminate()
            try:
                p.wait(timeout=4)
            except sp.TimeoutExpired:
                p.kill()
                p.wait(timeout=4)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='xps-pw-') as name:
        main(Path(name), Path(sys.argv[1]).resolve())
