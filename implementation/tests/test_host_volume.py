#!/usr/bin/env python3
"""Verify native Pulse-compatible volume, balance and mute in a private graph."""


from pathlib import Path
import subprocess as sp
import sys
import tempfile

import numpy as np

from test_pipewire import main, wait_for


def pulse(env, *args):
    return sp.check_output(['pactl', *args], env=env, timeout=4, text=True)


def mute_sink(env, mute):
    pulse(env, 'set-sink-mute', 'nova-test-in', str(int(mute)))


def check_live_mute(env, player, path, rate):
    def window():
        # Skip queued data and the gain ramp; compare while playback remains active.
        start = path.stat().st_size // 8 + rate//4
        end = start + rate//4
        wait_for(lambda: path.stat().st_size >= end*8, 'capture window', timeout=2)
        assert player.poll() is None, 'fixture ended before live volume change completed'
        return np.fromfile(path, '<f4', offset=start*8, count=(end-start)*2).reshape(-1, 2)

    before = window()
    mute_sink(env, True)
    muted = window()
    mute_sink(env, False)
    after = window()
    rms = lambda frames: np.sqrt(np.mean(frames**2, axis=0))
    level = rms(before)
    assert np.all(level > 1e-4), 'no stereo signal before mute'
    assert np.max(np.abs(muted)) < 1e-7, 'live mute leaked audio'
    np.testing.assert_allclose(rms(after), level, rtol=.02)
    print('Private host volume: live mute is silent and unmute restores both channel levels.')


def run(build):
    graph = Path(__file__).resolve().parents[1] / 'integration' / 'lab-host-volume.conf'
    for volume, live_check in [((32768, 19661), None), ((26214, 26214), check_live_mute)]:
        gain = (np.array(volume)/65536)**3
        tuning = max(volume)/65536

        def configure(env):
            pulse(env, 'set-sink-volume', 'nova-test-in', *map(str, volume))
            mute_sink(env, False)

        with tempfile.TemporaryDirectory(prefix='xps-host-volume-') as name:
            main(Path(name), build, chain=graph.read_text(), configure=configure,
                 during_playback=live_check, tuning=tuning, gain=gain, stereo=True, makeup=26)
    print('Private host volume: +26 dB makeup after protection, once-only host gain, balance, mute, and volume-dependent DSP verified.')


if __name__ == '__main__':
    run(Path(sys.argv[1]).resolve())
