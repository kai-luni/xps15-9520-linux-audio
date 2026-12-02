#!/usr/bin/env python3
"""Compare a native render with the two verified 48 kHz Windows loopbacks."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time

import numpy as np
from scipy.io import wavfile

ROOT = Path(__file__).resolve().parents[2]
REFS = ('20261202-101704_enh_on', '20261202-103757_enh_off_verified')
POINTS = np.array([50, 100, 200, 400, 1000, 3000, 8000, 15000])
GRID = np.geomspace(20, 20000, 240)


def seg(x, spec, lag, pad):
    start = spec['start'] + lag
    length = spec['length'] + pad
    res = np.zeros((length, 2))
    begin, end = max(0, start), min(len(x), start+length)
    if end > begin:
        res[begin-start:end-start] = x[begin:end]
    return res


def read_wave(path, fs):
    rate, x = wavfile.read(path)
    if rate != fs or x.ndim != 2 or x.shape[1] != 2 or x.dtype.kind != 'f' or x.dtype.itemsize != 4:
        raise ValueError(f'not stereo float32 at {fs} Hz: {path}')
    if not np.all(np.isfinite(x)):
        raise ValueError(f'nonfinite samples: {path}')
    return x


def transfer(x, y, fs, origin, observed):
    n = 1 << (len(x)-1).bit_length()
    freq = np.fft.rfftfreq(n, 1/fs)
    X = np.fft.rfft(x, n, axis=0)
    Y = np.fft.rfft(y[:, observed], n)
    eps = 1e-6 * np.max(np.abs(X)) + 1e-20
    h = (np.abs(Y*np.conj(X[:, origin]) / (np.abs(X[:, origin])**2 + eps**2)))**2
    iu = np.searchsorted(freq, GRID)
    idx = np.unique(np.concatenate((iu-1, iu)))
    lo = np.maximum(np.searchsorted(freq, freq[idx]*2**(-1/48)), idx[0])
    hi = np.minimum(np.searchsorted(freq, freq[idx]*2**(1/48), side='right'), idx[-1]+1)
    db = [20*np.log10(np.sqrt(np.mean(h[i:j])) + 1e-15) for i, j in zip(lo, hi)]
    return np.interp(POINTS, GRID, np.interp(GRID, freq[idx], db))


def amplitudes(x, fs, hz):
    win = np.hanning(len(x))
    spectrum = 2*np.abs(np.fft.rfft(x*win))/sum(win)
    peak = lambda f: np.max(spectrum[round(f*len(x)/fs)-3:round(f*len(x)/fs)+4])
    fund = peak(hz)
    return {f'h{k}': round(float(20*np.log10(peak(k*hz) / fund + 1e-15)), 2) for k in (2, 3)}


def relative(d):
    return (d-d[4]).round(2).tolist()


def main(renderer):
    dirs = [ROOT/'measurements'/name for name in REFS]
    ms = [json.loads((d/'meta.json').read_text(encoding='utf-8-sig')) for d in dirs]
    for key in ('endpoint', 'volume_scalar', 'fs', 'segments'):
        if ms[0][key] != ms[1][key]:
            raise ValueError(f'incompatible capture metadata: {key}')
    paths = [d/'stimulus.wav' for d in dirs]
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    if hashes[0] != hashes[1]:
        raise ValueError('capture stimuli differ')
    refs = [json.loads((d/'analysis/summary.json').read_text()) for d in dirs]
    lags = [r['lag_samples'] for r in refs]
    rate = ms[0]['fs']
    volume = ms[0]['volume_scalar']
    fs = int(rate)
    source = read_wave(paths[0], fs)
    captures = [read_wave(d/'loopback.wav', fs) for d in dirs]
    before = time.monotonic()
    raw = subprocess.check_output([renderer, str(fs), str(volume), '255'], input=source.astype('<f4').tobytes())
    elapsed = time.monotonic() - before
    native = np.frombuffer(raw, '<f4').reshape(-1, 2)
    if native.shape != source.shape or not np.all(np.isfinite(native)):
        raise ValueError('invalid native render')
    peak = float(np.max(np.abs(native)))
    if peak > 10**(-3/20) + 1e-7:
        raise ValueError('native render exceeded the output ceiling')
    result = {'capture_ids': REFS, 'rate': fs, 'frames': len(source), 'windows_volume_scalar': volume,
              'stimulus_sha256': hashes[0], 'native_runtime_s': round(elapsed, 3),
              'native_peak_dbfs': round(float(20*np.log10(peak)), 2), 'hz': POINTS.tolist(), 'segments': {}}
    for spec in ms[0]['segments']:
        key = spec['name']
        x = seg(source, spec, 0, fs//2)
        ys = [seg(c, spec, lag, fs//2) for c, lag in zip(captures+[native], lags+[0])]
        if key in ('sweep_m20', 'sweep_m40', 'sweep_L', 'sweep_R'):
            origin = 1 if key == 'sweep_R' else 0
            values = [transfer(x, y, fs, origin, origin) for y in ys]
            for i, ref in enumerate(refs):
                prior = [ref['segments'][key]['db_at'][str(f)][origin] for f in POINTS]
                np.testing.assert_allclose(values[i], prior, atol=.03, rtol=0)
            row = {name: relative(v) for name, v in zip(('windows_on', 'windows_off', 'native'), values)}
            row['window_on_minus_off_rel_1khz'] = relative(values[0]-values[1])
            row['native_minus_windows_on_rel_1khz'] = relative(values[2]-values[0])
            row['native_minus_windows_on_rms_db'] = round(float(np.sqrt(np.mean(np.array(row['native_minus_windows_on_rel_1khz'])**2))), 2)
            if key in ('sweep_L', 'sweep_R'):
                row['crosstalk_at_1khz_db'] = [(round(float(transfer(x, y, fs, origin, 1-origin)[4]-v[4]), 2))
                                               for y, v in zip(ys, values)]
        elif key in ('steps_1k', 'burst_1k'):
            chunks = lambda y: [round(float(20*np.log10(np.sqrt(2*np.mean(y[k+fs//4:k+3*fs//4, 0]**2)) + 1e-15)), 2)
                                for k in range(0, spec['length'], fs)]
            row = {name: chunks(y) for name, y in zip(('input', 'windows_on', 'windows_off', 'native'), [x]+ys)}
        elif key in ('tone_60', 'tone_1k'):
            freq = 60 if key == 'tone_60' else 1000
            sl = slice(fs//4, spec['length']-fs//4)
            row = {name: amplitudes(y[sl, 0], fs, freq) for name, y in zip(('windows_on', 'windows_off', 'native'), ys)}
        else:
            continue
        result['segments'][key] = row
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('renderer', type=Path)
    args = parser.parse_args()
    print(json.dumps(main(args.renderer.resolve()), indent=2, allow_nan=False))
