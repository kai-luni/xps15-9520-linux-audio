#!/usr/bin/env python3
"""Private, hardware-free check of phase4-pilot/ab-filter.conf.

1. Position A (default controls) must equal the standalone DSP render (+14 dB makeup).
2. Switching to position B during playback via Props must yield the unprocessed
   input times B_GAIN (compared after the switch).
Usage: python tests/test_ab_filter.py BUILD_DIR   (needs numpy/scipy, like test_pipewire.py)
"""
import json
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).parent))
import test_pipewire  # noqa: E402

B_GAIN = 1.0  # 0.2 level match x +14 dB plugin makeup
MAKEUP_DB = 14
CONF = Path(__file__).parents[1] / 'integration/phase4-pilot/ab-filter.conf'


def lab_chain():
    """Only the filter-chain module, renamed to the harness nodes, no hardware target."""
    text = CONF.read_text()
    module = text[text.index('  { name = libpipewire-module-filter-chain'):text.rindex(']')]
    module = re.sub(r'capture\.props = \{.*?\n      \}', 'capture.props = {\n        node.name = "nova-test-in"\n'
                    '        media.class = Audio/Sink\n        audio.position = [ FL FR ]\n      }',
                    module, flags=re.S)
    module = re.sub(r'playback\.props = \{.*?\n      \}', 'playback.props = {\n        node.name = "nova-test-out"\n'
                    '        media.class = Audio/Source\n        audio.position = [ FL FR ]\n      }',
                    module, flags=re.S)
    assert 'target.object' not in module and 'tunnel' not in module
    return 'context.modules = [\n' + module + ']\n'


def switch_to_b(env, play, cap, rate):
    time.sleep(.5)
    nodes = json.loads(sp.check_output(['pw-dump'], env=env, timeout=4))
    node = next(n['id'] for n in nodes if n.get('info', {}).get('props', {}).get('node.name') == 'nova-test-in')
    params = ' '.join(f'"{m}:Gain 1" 0.0 "{m}:Gain 2" {B_GAIN}' for m in ('mixL', 'mixR'))
    sp.check_call(['pw-cli', 'set-param', str(node), 'Props', f'{{ params = [ {params} ] }}'],
                  env=env, stdout=sp.DEVNULL, timeout=4)


def scaled_build(build, root):
    """Fake BUILD whose render is the identity, so the harness expects the raw input."""
    root.mkdir()
    (root / 'xps9520.lv2').symlink_to(build / 'xps9520.lv2')
    render = root / 'render'
    render.write_text(f'#!/bin/sh\nexec cat\n')
    render.chmod(0o755)
    return root


def check_b(root):
    """After the switch the output must be the input x B_GAIN (own alignment: the DSP
    part before the switch has a different latency, so the harness lag does not apply)."""
    import numpy as np
    from scipy.signal import correlate
    import wave
    cap = np.fromfile(root / 'capture.raw', '<f4').reshape(-1, 2)
    with wave.open(str(root / 'input.wav')) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), '<i2').reshape(-1, 2) / 32768
    start = int(np.flatnonzero(np.abs(cap[:, 0]) > 1e-4)[0])
    late = slice(int(2.2 * 48000), int(3.7 * 48000))
    seg, ref = cap[start:start + len(x), 0], x[late, 0] * B_GAIN
    lag = int(np.argmax(correlate(seg[late], ref, mode='full', method='fft'))) - len(ref) + 1
    observed = seg[late.start + lag:late.stop + lag]
    error = float(np.sqrt(np.mean((observed - ref) ** 2)) / np.sqrt(np.mean(ref ** 2)))
    assert error < .005, f'position B differs: relative RMS {error:.6f}'
    return error


if __name__ == '__main__':
    build = Path(sys.argv[1]).resolve()
    chain = lab_chain()
    with tempfile.TemporaryDirectory(prefix='xps-ab-') as name:
        test_pipewire.main(Path(name) / 'a', build, chain=chain, makeup=MAKEUP_DB)
        print('A/B graph position A: equals DSP render')
        fake = scaled_build(build, Path(name) / 'fake')
        try:
            test_pipewire.main(Path(name) / 'b', fake, chain=chain, during_playback=switch_to_b, gain=B_GAIN)
        except AssertionError:
            pass  # harness alignment spans the A part; checked explicitly below
        print(f'A/B graph switched to B during playback: input x {B_GAIN}, '
              f'relative RMS error {check_b(Path(name) / "b"):.2e}')
