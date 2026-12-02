#!/usr/bin/env python3
"""Write a quiet, bounded pilot marker without opening an audio device."""

import math
import struct
import sys
import wave


rate = 48_000
seconds = 30
fade = rate // 10
frames = rate * seconds
peak = 512

with wave.open(sys.argv[1], 'wb') as out:
    out.setparams((2, 2, rate, frames, 'NONE', 'not compressed'))
    for second in range(seconds):
        data = bytearray(rate * 4)
        for offset in range(rate):
            i = second * rate + offset
            envelope = min(i, frames - 1 - i, fade) / fade
            left = round(peak * envelope * math.sin(math.tau * 719 * i / rate))
            right = round(peak * envelope * math.sin(math.tau * 911 * i / rate))
            struct.pack_into('<hh', data, offset * 4, left, right)
        out.writeframesraw(data)
