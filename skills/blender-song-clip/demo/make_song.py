"""פסקול לדוגמה, כולו מחושב: תיבת נגינה ורוח. מריצים עם הפייתון של Blender: python make_song.py"""
import wave
from pathlib import Path
import numpy as np

SR, LEN = 48000, 11.0
t = np.arange(int(SR * LEN)) / SR
out = np.zeros_like(t)
note = lambda n: 440 * 2 ** ((n - 69) / 12)


def pluck(at, midi, loud=0.2, ring=1.6):
    k = t - at
    on = k > 0
    f, e = note(midi), np.exp(-k[on] / ring * 3.2) * np.minimum(1, k[on] * 400)
    out[on] += loud * e * (np.sin(2 * np.pi * f * k[on]) + 0.45 * np.sin(2 * np.pi * f * 3.01 * k[on]) * np.exp(-k[on] * 9) + 0.2 * np.sin(2 * np.pi * f * 2 * k[on]))


BEAT = 0.40
chords = [(48, 64, 67, 72), (45, 60, 64, 69), (53, 60, 65, 69), (55, 62, 67, 71)] * 2
for bar, c in enumerate(chords):
    at = 0.0 + bar * 4 * BEAT
    if at < 9.0:
        pluck(at, c[0], 0.22, 2.6)
        for k in range(1, 8):
            pluck(at + k * BEAT / 2, c[1 + (k * 2) % 3], 0.075)
tune = [(0.8, 76), (1.2, 79), (1.6, 76), (2.0, 74), (2.4, 72), (3.2, 72), (3.6, 74), (4.0, 76), (4.4, 77), (4.8, 79), (5.2, 81), (6.4, 84), (6.8, 81), (7.2, 79), (7.6, 77), (8.0, 76), (8.4, 74), (8.8, 72)]
for at, n in tune:
    pluck(at, n, 0.26, 2.0)
pluck(9.6, 60, 0.16, 3.0); pluck(9.6, 67, 0.12, 3.0); pluck(9.6, 72, 0.14, 3.0)
r = np.random.default_rng(1).normal(size=len(t))
wind = np.convolve(r, np.hanning(260) / np.hanning(260).sum(), 'same')
out += wind / wind.std() * 0.012 * (0.6 + 0.4 * np.sin(2 * np.pi * 0.13 * t))
out *= np.minimum(1, t * 8) * np.clip((LEN - t) / 0.9, 0, 1)
out *= 0.7 / np.abs(out).max()
p = Path(__file__).parent / 'song' / 'song.wav'
p.parent.mkdir(exist_ok=True)
with wave.open(str(p), 'wb') as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((out * 32767).astype('<i2').tobytes())
print(p, len(t) / SR)
