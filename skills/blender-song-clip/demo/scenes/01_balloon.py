"""סצנה לדוגמה: כדור פורח קטן עולה מהדשא ולוקח איתו את השיר. צילום אחד, בלי חיתוך."""
import math
import numpy as np
from kit import *

TIME = (0.0, 11.0)
LOOK = 'day'
RED, CREAM, SUN = '#ef5a4a', '#fff1d6', '#ffc52e'


def balloon(colors, size=1.0):
    """כדור עם פסים, חבלים וסל. מחזיר ידית אחת, והתחתית של הסל בגובה 0."""
    root = empty('balloon')
    c = [np.array(lin(x)) for x in colors]
    prof = [(0.09, 0.44), (0.13, 0.48), (0.24, 0.61), (0.38, 0.79), (0.49, 0.99), (0.53, 1.19), (0.49, 1.39), (0.36, 1.56), (0.18, 1.66), (0.0, 1.69)]
    skin = cached(('skin', *colors), lambda: material('skin', rough=0.42, through=0.28, coat=0.15, by_vertex=True))
    stripe = lambda a, z: c[int(a / (2 * np.pi) * 12 + 1e-6) % len(c)] * (0.92 + 0.08 * abs(math.sin(a * 6)))
    lathe('skin', [(r * size, z * size) for r, z in prof], skin, n=96, parent=root, subdiv=1, colors=stripe)
    lathe('ring', [(0.085 * size, 0.42 * size), (0.105 * size, 0.425 * size), (0.105 * size, 0.455 * size), (0.085 * size, 0.46 * size)],
          cached('ring', lambda: material('ring', '#7a4a26', rough=0.6)), n=32, parent=root, subdiv=0)
    rope, wicker = cached('rope', lambda: material('rope', '#c9a26a', rough=0.9)), cached('wicker', lambda: material('wicker', '#b07a3f', rough=0.85, vary=0.35, vary_scale=30, bump=0.9, bump_scale=60))
    for k in range(6):
        a = k * math.pi / 3 + 0.3
        tube('rope', [(0.095 * size * math.cos(a), 0.095 * size * math.sin(a), 0.43 * size), (0.115 * size * math.cos(a), 0.115 * size * math.sin(a), 0.22 * size)], 0.007 * size, rope, n=6, parent=root)
    lathe('basket', [(0, 0.0), (0.095 * size, 0.0), (0.11 * size, 0.02 * size), (0.128 * size, 0.21 * size), (0.142 * size, 0.225 * size), (0.142 * size, 0.25 * size),
                     (0.118 * size, 0.25 * size), (0.105 * size, 0.06 * size), (0, 0.05 * size)], wicker, n=40, parent=root, subdiv=1)
    return root


def build(film):
    s = film.song
    ground(far=27)
    hills(y=26, high=3.0)
    film.grass = Grass(80000, area=(-7.5, 7.5, -4.8, 11))
    film.flowers = Flowers(44, (-4.4, 4.4, -1.8, 6), avoid=[(0, 0, 0.95), (-0.2, -1.3, 0.8)])
    film.motes = Motes(34, (-3, 3, -1.5, 3))
    film.trees = Trees(26000, x=(-22, 22), y=(13, 19), top=5.0)
    film.hero = balloon((RED, CREAM, RED, SUN), 1.35)
    film.friends = [(balloon(c, z), x, y, h, d) for c, z, x, y, h, d in (
        (('#4aa3df', CREAM), 1.5, -4.6, 7.0, 3.2, 0.0), (('#7a6be0', SUN), 1.4, 4.6, 8.5, 2.3, 0.5), (('#3fae7a', CREAM), 1.6, 8.2, 13.0, 4.4, 0.9), ((SUN, RED), 1.5, -3.2, 15.0, 5.8, 1.3))]
    film.clouds = [(cloud(k, z), x, y, h) for k, (z, x, y, h) in enumerate(((3.4, -9, 24, 9.5), (4.2, 8, 28, 12.5), (2.8, 0.5, 30, 15.5), (3.2, -13, 32, 16.0)))]
    film.words = [
        Words(s.rows(0, [2, 1], {2: SUN}), screen=(0.42, 0.52), size=0.14, out=s.until(0)),
        Words(s.rows(1, [2, 2], {0: '#dc4632'}), screen=(0.42, 0.52), size=0.14, out=s.until(1), color='#2f7a3c', rim='#fff6e2'),
        Words(s.rows(2, [2, 2], {3: '#1f7fae'}), screen=(0.42, 0.30), size=0.15, color='#dc4632', rim='#fff6e2')]   # שמיים בהירים: אותיות כהות ומתאר בהיר


def update(t, film):
    # הגיבור: נושם במקום, מתכווץ, וממריא על המילה "עולה"
    go = film.song.word(1, 0)
    rise = max(0.0, t - go)
    high = 0.62 * rise ** 1.55 / (1 + 0.10 * rise)
    ready = ramp(go - 0.45, go - 0.1, t) * (1 - ramp(go - 0.05, go + 0.25, t))
    squash = 1 + 0.022 * math.sin(t * 2.4) * (1 - ramp(go, go + 1, t)) - 0.13 * ready + 0.10 * ramp(go, go + 0.3, t) * math.exp(-1.6 * rise)
    drift = 0.16 * math.sin(rise * 0.9)
    put(film.hero, (drift, 0, high), squash, tilt=0.055 * math.sin(t * 1.5) + 0.05 * math.sin(rise * 0.9), yaw=0.25 * t)
    push = [(drift, 0, 0.85, clamp(1 - high / 1.6))]
    if rise > 0:                                                                   # הדשא נפתח ברגע ההמראה
        push.append((0, 0, 0.6 + 1.6 * rise, 0.8 * math.exp(-1.8 * rise)))
    # החברים עולים אחריו, רחוק
    for k, (b, x, y, h, d) in enumerate(film.friends):
        q = max(0.0, t - go - 0.5 - d)
        put(b, (x + 0.2 * math.sin(t * 0.7 + k), y, -3.2 + (h + 3.2) * (1 - math.exp(-0.42 * q)) + 0.12 * t), 1, 0.05 * math.sin(t * 1.2 + k), 0.2 * t + k)
    for c, x, y, h in film.clouds:
        c.location = (x + 0.10 * t, y, h)
    film.grass.update(t, push)
    film.flowers.update(t, push)
    film.motes.update(t)
    film.trees.update(t)
    # המצלמה: נמוך בדשא, ואז עולה אחרי הכדור
    follow = high * 0.93
    pos = path([(0, (0.1, -6.3, 0.90)), (go, (0.75, -5.9, 0.95)), (11, (1.7, -6.8, 0.75))], t)
    look = path([(0, (1.05, 0, 1.32)), (go, (1.10, 0, 1.38)), (11, (1.35, 0, 0.95))], t)
    pos[2] += follow
    look[2] += follow
    aim(film.cam, pos, look, lens=33, focus=(drift, -0.2, high + 1.1), fstop=0.22)
    for w in film.words:
        w.update(t, film.cam)
