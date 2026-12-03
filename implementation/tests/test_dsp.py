#!/usr/bin/env python3
"""Exercise the compiled LV2 and renderer, without a sound device."""

import ctypes as C
import json
from pathlib import Path
import subprocess
import sys
import unittest

import numpy as np
from scipy.signal import sosfreqz

RENDER, PLUGIN = map(Path, sys.argv[1:3])
del sys.argv[1:3]
PROFILE = json.loads((Path(__file__).resolve().parents[2] / 'windows-dsp-parameters.json').read_text())
PEAK = 10 ** (-3 / 20)


def run(signal, rate=48000, volume=.44, stages=255, makeup=None):
    extra = [] if makeup is None else [str(makeup)]
    p = subprocess.run([RENDER, str(rate), str(volume), str(stages), *extra], input=signal.astype('<f4').tobytes(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    return np.frombuffer(p.stdout, '<f4').reshape(-1, 2)


def tone(freq, db, rate=48000, duration=1, right=True):
    x = 10 ** (db / 20) * np.sin(2 * np.pi * freq * np.arange(int(rate * duration)) / rate)
    return np.stack((x, x if right else np.zeros_like(x)), axis=1)


def db(value):
    return 20 * np.log10(np.maximum(np.abs(value), 1e-30))


def rms(x):
    return np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2))


class DspTests(unittest.TestCase):
    def test_exact_q30_at_reference_rate(self):
        x = np.zeros((48000, 2))
        x[0, 0] = 1e-4
        bins = np.array([21, 44, 66, 100, 121, 160, 344, 449, 778, 1000, 3100, 7500, 15000])
        h0 = np.fft.rfft(run(x, stages=0)[:, 0])[bins]
        for mask, name in [(1, 'mfx_52983D04'), (2, 'efx_FAACC8CC')]:
            sos = []
            for row in PROFILE['sst_compiled_biquads'][name]['biquads']:
                b1, b2, ma1, ma2, b0 = np.array(row['q30_L'], dtype=float) / 2**30
                sos.append([b0, b1, b2, 1, -ma1, -ma2])
            _, expected = sosfreqz(sos, worN=bins, fs=48000)
            pred = np.fft.rfft(run(x, stages=mask)[:, 0])[bins] / h0
            # On activation, the supplied stage mask sets the initial headroom trim.
            np.testing.assert_allclose(pred, expected * 10**(-8/20), rtol=2e-5, atol=1e-7)

    def test_stages_individually_change_relevant_signal(self):
        x = (tone(63, -13, right=False) + tone(150, -13, right=False)
             + tone(900, -13, right=False) + tone(14500, -13, right=False))
        all_stages = run(x, volume=.28)
        for bit in (1, 2, 4, 8, 16, 32, 64, 128):
            with self.subTest(stage=bit):
                self.assertGreater(rms(all_stages[-24000:] - run(x, 48000, .28, 255 ^ bit)[-24000:]), 1e-5)

    def test_rate_volume_and_bass_bound(self):
        for rate in (32000, 44100, 48000, 96000, 192000):
            for volume in (0, .28, .44, .75, 1):
                for hz in (30, 63, 100, 150):
                    with self.subTest(rate=rate, volume=volume, hz=hz):
                        x = tone(hz, -36, rate, .35)
                        y = run(x, rate, volume)
                        self.assertTrue(np.all(np.isfinite(y)))
                        self.assertLessEqual(db(rms(y[-rate//8:]) / rms(x[-rate//8:])), .1)

    def test_headroom_stress_and_bad_input(self):
        rate = 48000
        rng = np.random.default_rng(9520)
        for stages in (0, 1, 2, 31, 255):
            x = np.vstack((rng.uniform(-1, 1, (rate // 2, 2)), tone(63, 0, duration=3),
                           tone(1900, 0, duration=3), np.zeros((rate // 4, 2))))
            x[0:3, 0] = np.nan, np.inf, -np.inf
            y = run(x, stages=stages)
            self.assertTrue(np.all(np.isfinite(y)))
            self.assertLessEqual(np.max(np.abs(y)), PEAK + 1e-7)
            self.assertLess(db(rms(y[3 * rate:3 * rate + rate // 2])), -23)
            self.assertLess(db(rms(y[-rate: -rate//4])), -15)
            self.assertLess(np.max(np.abs(y[-300:])), 1e-5)

    def test_makeup_gain_after_protection(self):
        rate = 48000
        quiet = tone(1000, -40, duration=2)
        base = run(quiet)
        np.testing.assert_array_equal(run(quiet, makeup=0), base)
        lifted = run(quiet, makeup=14)[rate:]
        self.assertAlmostEqual(db(rms(lifted) / rms(base[rate:])), 14, delta=.01)
        rng = np.random.default_rng(14)
        loud = np.vstack((rng.uniform(-1, 1, (rate, 2)), tone(63, 0, duration=2), tone(1900, 0, duration=2)))
        for makeup in (14, 20, 30):
            y = run(loud, makeup=makeup)
            self.assertTrue(np.all(np.isfinite(y)))
            self.assertLessEqual(np.max(np.abs(y)), PEAK + 1e-7)
            # Sustained guard: full-scale tones stay at or below stock-Linux music level
            # (-13 dBFS RMS), the 63 Hz tone at the bass guard (-18 dBFS RMS).
            self.assertLess(db(rms(y[4 * rate:])), -12.5)
            self.assertLess(db(rms(y[int(2.5 * rate):3 * rate])), -17)
        for bad in ('-1', '31', 'nan'):
            p = subprocess.run([RENDER, '48000', '.44', '255', bad], input=b'', capture_output=True)
            self.assertEqual(p.returncode, 2)

    def test_silence_and_spatial_control(self):
        x = tone(1000, -30, right=False)
        self.assertEqual(np.count_nonzero(run(x, stages=127)[:, 1]), 0)
        yy = run(x)
        self.assertLess(db(rms(yy[:, 1]) / rms(yy[:, 0])), -12)
        self.assertGreater(db(rms(yy[:, 1]) / rms(yy[:, 0])), -35)
        np.testing.assert_array_equal(run(np.zeros((16384, 2))), 0)

    def test_real_lv2_descriptor_and_control_slew(self):
        P = C.c_void_p
        D = C.c_double
        N = C.c_uint32
        Inst = C.CFUNCTYPE(P, P, D, C.c_char_p, P)
        Conn = C.CFUNCTYPE(None, P, N, P)
        Simple = C.CFUNCTYPE(None, P)
        Run = C.CFUNCTYPE(None, P, N)

        class Descriptor(C.Structure):
            _fields_ = [('uri', C.c_char_p), ('inst', Inst), ('connect', Conn), ('activate', Simple),
                        ('run', Run), ('deactivate', P), ('cleanup', Simple), ('extension', P)]

        lv2 = C.CDLL(str(PLUGIN))
        lv2.lv2_descriptor.argtypes = [N]
        lv2.lv2_descriptor.restype = C.POINTER(Descriptor)
        ptr = lv2.lv2_descriptor(0)
        d = ptr.contents
        self.assertEqual(d.uri, b'urn:nova:xps9520:dsp')
        self.assertFalse(lv2.lv2_descriptor(1))
        self.assertFalse(d.inst(ptr, 8000, None, None))
        h = d.inst(ptr, 48000, None, None)
        self.assertTrue(h)
        try:
            x = np.full(1024, .005, dtype=np.float32)
            y = np.zeros_like(x)
            v, s, m = C.c_float(.44), C.c_float(255), C.c_float(0)
            for i, p in enumerate((x.ctypes.data, x.ctypes.data, y.ctypes.data, y.ctypes.data,
                                   C.addressof(v), C.addressof(s))):
                d.connect(h, i, p)
            d.connect(h, 9, C.addressof(m))  # makeup port
            d.activate(h)
            d.run(h, len(x))
            self.assertTrue(np.all(np.isfinite(y)))
            last = y[-1]
            v.value, s.value = 1, 0
            d.run(h, len(x))
            self.assertLess(abs(y[0]-last), 2e-4)
            # Makeup through the LV2 port: settles to +14 dB without a step (1 kHz, -40 dBFS).
            # 960 samples hold exactly 20 periods, so every block sees the same input.
            x[:] = tone(1000, -40, duration=1024 / 48000)[:, 0]
            v.value, s.value, n = .44, 255, 960
            d.activate(h)
            for _ in range(48):
                d.run(h, n)
            flat = y[:n].copy()
            m.value = 14
            d.run(h, n)
            self.assertLess(abs(y[0] - flat[0]), 2e-4)
            for _ in range(48):
                d.run(h, n)
            self.assertAlmostEqual(db(rms(y[:n]) / rms(flat)), 14, delta=.05)
        finally:
            d.cleanup(h)


if __name__ == '__main__':
    unittest.main(verbosity=2)
