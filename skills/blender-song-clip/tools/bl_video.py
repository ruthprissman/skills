"""רץ בתוך Blender. תמונות ושיר -> MP4, בלי ffmpeg נפרד. מופעל מתוך clip.py.
-- make <רשימת תמונות JSON> <שיר או -> <פלט> <fps של התמונות> <fps של הסרט> <רוחב> <גובה> <איכות> <היסט השיר בשניות>
-- slides <JSON: תמונה, תמונה ראשונה, מספר תמונות> <שיר או -> <פלט> <fps> <רוחב> <גובה>      סטוריבורד עם השיר
-- song <שיר>            אורך השיר בשניות
-- probe <סרט>           בודק קובץ מוכן: אורך, תמונות, גודל, קול
-- scan <רשימת תמונות JSON> <פלט JSON>      מחפש קפיצות ותמונות שחורות
-- sheet <רשימת תמונות JSON> <פלט> <עמודות> <fps>      גיליון תמונות עם זמנים"""
import bpy, sys, json, os
import numpy as np

a = sys.argv[sys.argv.index('--') + 1:]
job = a[0]


def seconds(path):
    import aud
    s = aud.Sound(path)
    return s.length / s.specs[0]


def small(path, w):
    """תמונה מוקטנת כמערך (גובה, רוחב, 3), שורה 0 למעלה."""
    im = bpy.data.images.load(path)
    W, H = im.size
    im.scale(w, max(2, round(H * w / W)))
    px = np.empty(im.size[0] * im.size[1] * 4, np.float32)
    im.pixels.foreach_get(px)
    out = px.reshape(im.size[1], im.size[0], 4)[::-1, :, :3].copy()
    bpy.data.images.remove(im)
    return out


if job == 'song':
    print('@@ song', seconds(a[1]))

elif job in ('make', 'slides'):
    if job == 'make':
        files, song, out, fin, fout, W, H, quality, offset = json.loads(open(a[1], encoding='utf-8').read()), a[2], a[3], int(a[4]), int(a[5]), int(a[6]), int(a[7]), a[8], float(a[9])
    else:
        slides, song, out, fin, W, H, quality, offset = json.loads(open(a[1], encoding='utf-8').read()), a[2], a[3], int(a[4]), int(a[5]), int(a[6]), 'MEDIUM', 0.0
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    r = s.render
    r.fps, r.resolution_x, r.resolution_y, r.resolution_percentage, r.use_sequencer = fin, W, H, 100, True
    s.view_settings.view_transform = 'Standard'                                    # התמונות כבר גמורות: לא לצבוע אותן פעם שנייה
    q = s.sequence_editor_create().strips
    if job == 'make':
        v = q.new_image('v', files[0], 1, 1, fit_method='FIT')
        for p in files[1:]:
            v.elements.append(os.path.basename(p))
        s.frame_start, s.frame_end = 1, len(files)
    else:
        for k, (p, first, count) in enumerate(slides):
            v = q.new_image(f'v{k}', p, 1, first + 1, fit_method='FILL')
            v.frame_final_duration = count
        s.frame_start, s.frame_end = 1, slides[-1][1] + slides[-1][2]
    if song != '-':
        q.new_sound('a', song, 2, 1 - round(offset * fin))
    i, f = r.image_settings, r.ffmpeg
    if hasattr(i, 'media_type'):
        i.media_type = 'VIDEO'
    i.file_format = 'FFMPEG'
    f.format, f.codec, f.constant_rate_factor, f.ffmpeg_preset, f.gopsize = 'MPEG4', 'H264', quality, 'GOOD', fin
    f.audio_codec, f.audio_bitrate, f.audio_mixrate = 'AAC' if song != '-' else 'NONE', 256, 48000
    r.use_file_extension, r.filepath = False, out
    bpy.ops.render.render(animation=True)
    print('@@ made', os.path.getsize(out))

elif job == 'probe':
    bpy.ops.wm.read_factory_settings(use_empty=True)
    q = bpy.context.scene.sequence_editor_create().strips
    m = q.new_movie('m', a[1], 1, 1)
    try:
        sound = seconds(a[1])
    except Exception:
        sound = 0
    print('@@ probe', json.dumps(dict(frames=m.frame_duration, fps=round(m.fps, 3), width=m.elements[0].orig_width, height=m.elements[0].orig_height, sound=round(sound, 2), mb=round(os.path.getsize(a[1]) / 1e6, 1))))

elif job == 'scan':
    files, prev, diff, dark = json.loads(open(a[1], encoding='utf-8').read()), None, [], []
    for p in files:
        x = small(p, 160)
        n = int(os.path.basename(p)[:5])
        if x.mean() < 0.012:
            dark.append(n)
        if prev is not None:
            diff.append((n, float(np.abs(x - prev).mean())))
        prev = x
    d = np.array([y for _, y in diff])
    near = np.array([np.median(d[max(0, i - 12):i + 13]) for i in range(len(d))]) if len(d) else d
    jumps = [n for (n, y), m in zip(diff, near) if y > 0.02 and y > 4 * m]
    still = [n for n, y in diff if y < 1e-5]
    open(a[2], 'w').write(json.dumps(dict(jumps=jumps, dark=dark, still=still)))

elif job == 'sheet':
    files, cols, fps = json.loads(open(a[1], encoding='utf-8').read()), int(a[3]), float(a[4])
    bits = {'0': (7, 5, 5, 5, 7), '1': (2, 6, 2, 2, 7), '2': (7, 1, 7, 4, 7), '3': (7, 1, 7, 1, 7), '4': (5, 5, 7, 1, 1), '5': (7, 4, 7, 1, 7), '6': (7, 4, 7, 5, 7), '7': (7, 1, 1, 1, 1), '8': (7, 5, 7, 5, 7), '9': (7, 5, 7, 1, 7), '.': (0, 0, 0, 0, 2)}
    w = 1900 // cols
    tiles = []
    for p in files:
        x = small(p, w)
        label = f'{int(os.path.basename(p)[:5]) / fps:.2f}'
        pad = np.zeros((7, 4 * len(label) + 1), np.float32)
        for k, ch in enumerate(label):
            for row, b in enumerate(bits[ch]):
                for c in range(3):
                    pad[row + 1, 1 + 4 * k + c] = b >> (2 - c) & 1
        big = np.kron(pad, np.ones((3, 3), np.float32))
        x[4:4 + big.shape[0], 4:4 + big.shape[1]] = big[..., None]
        tiles.append(x)
    h = max(t.shape[0] for t in tiles)
    rows = -(-len(tiles) // cols)
    S = np.zeros((h * rows, w * cols, 3), np.float32)
    for k, t in enumerate(tiles):
        y, x = k // cols * h, k % cols * w
        S[y:y + t.shape[0], x:x + w] = t
    im = bpy.data.images.new('sheet', S.shape[1], S.shape[0])
    im.pixels.foreach_set(np.dstack([S[::-1], np.ones(S.shape[:2])]).astype(np.float32).ravel())
    im.filepath_raw, im.file_format = a[2], 'JPEG'
    im.save(quality=88)
    print('@@ sheet', a[2])
