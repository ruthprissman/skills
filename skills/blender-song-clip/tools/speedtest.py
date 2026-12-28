"""מבחן מהירות: כמה זמן ייקח קליפ על המחשב הזה, במדידה ולא בניחוש. דקה עד שלוש.

  python speedtest.py [--seconds 180] [--patient] [--json תוצאה.json]

מרנדר כמה תמונות מהסצנה לדוגמה, בשני הסגנונות:
  מונפש (EEVEE): חפצים בתנועה מלאה, 24 תמונות בשנייה.
  מציאותי (Cycles): אור מחושב באמת, 12 תמונות בשנייה. נבדק על מה שהסרט ירוץ עליו: כרטיס נפרד, ואם אין, המעבד יחד עם הגרפיקה המובנית.
בפעם הראשונה כרטיס מסך עלול להכין את עצמו כמה דקות, פעם אחת בלבד. אם הוא לא הספיק, --patient מחכה לו עד רבע שעה.
"""
import argparse, json, os, re, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clip

DATA = json.loads((clip.SKILL / 'references' / 'hardware.json').read_text(encoding='utf-8'))
FIXED = 0.5     # שניות לתמונה שלא תלויות בכרטיס: הזזת הסצנה ושמירת הקובץ. נמדד על הסצנה לדוגמה
PROBE = '''import bpy, json
p = bpy.context.preferences.addons['cycles'].preferences
out = []
for k in ('OPTIX', 'CUDA', 'HIP', 'METAL', 'ONEAPI'):
    try:
        p.compute_device_type = k
        p.refresh_devices()
    except TypeError:
        continue
    out += [(k, d.name) for d in p.devices if d.type == k and [k, d.name] not in out]
cpu = [d.name for d in p.devices if d.type == 'CPU']
print('@@ devices', json.dumps(dict(gpu=out, cpu=cpu[0] if cpu else 'CPU', version=bpy.app.version_string)))
'''


def score(name):
    """הציון של הכרטיס או המעבד ב־Blender Open Data, אם הוא ברשימה."""
    n = re.sub(r'\((R|TM)\)|NVIDIA|AMD|Intel|\s+', lambda m: ' ' if m.group().isspace() else '', name, flags=re.I)
    n = ' '.join(n.split()).lower()
    hits = [(len(k), v) for k, v in DATA['scores'].items() if ' '.join(k.lower().split()) in n and ('laptop' in k.lower()) == ('laptop' in n)]
    return max(hits)[1] if hits else None


def run(engine, device, samples, limit):
    """שניות לתמונה בגודל מלא, ועל מה היא רצה. התמונה הראשונה היא חימום ולא נספרת. None = לא הספיק."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        log = open(Path(d) / 'log.txt', 'w+', encoding='utf-8', errors='replace')
        q = subprocess.Popen([clip.find_blender(), '--background', '--factory-startup', '--python-exit-code', '1', '--python', str(clip.SKILL / 'engine' / 'film.py'), '--',
                              str(clip.SKILL / 'demo'), d, clip.listing([60, 61, 190]), '1920', str(samples), engine, device], stdout=log, stderr=subprocess.STDOUT)
        try:
            q.wait(limit)
        except subprocess.TimeoutExpired:
            q.kill(); q.wait()
        log.seek(0)
        lines = log.read().split('\n')
        log.close()
    s = [float(x.split()[3]) for x in lines if x.startswith('@@ frame')][1:]
    if not s and any('Error' in x for x in lines):
        print('\n'.join([x for x in lines if x.strip()][-6:]))
    return (sum(s) / len(s) if s else None), next((x[10:].strip() for x in lines if x.startswith('@@ device')), '')


def main():
    a = argparse.ArgumentParser()
    a.add_argument('--seconds', type=float, default=180, help='אורך השיר')
    a.add_argument('--patient', action='store_true')
    a.add_argument('--json')
    a = a.parse_args()
    with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False, encoding='utf-8') as f:
        f.write(PROBE)
    info = json.loads([x for x in clip.blender(f.name, []) if x.startswith('@@ devices')][0][11:])
    os.unlink(f.name)
    limit, N, L = 900 if a.patient else 150, 24 * a.seconds, f'{int(a.seconds) // 60}:{int(a.seconds) % 60:02d}'
    out = dict(info, seconds=a.seconds, results=[])
    print(f'Blender {info["version"]}\nמעבד: {info["cpu"]}')
    print('כרטיסים ש־Blender מזהה:', ', '.join(dict.fromkeys(n for _, n in info['gpu'])) or 'אין', flush=True)

    def tell(title, sec, frames):
        text = 'לא הספיק. אפשר לנסות שוב עם --patient, או לוותר על הסגנון הזה.' if sec is None else f'{sec:.1f} שניות לתמונה. שיר של {L}: בערך {clip.human(sec * frames)}'
        print(f'{title}: {text}', flush=True)
        out['results'].append(dict(what=title, per_frame=sec, hours=None if sec is None else round(sec * frames / 3600, 2)))

    with clip.OneAtATime():
        x, _ = run('EEVEE', 'auto', 16, limit)
        tell('\nמונפש (EEVEE), 24 תמונות בשנייה', x, N)
        now, on = run('CYCLES', 'auto', 24, limit)
        tell(f'מציאותי (Cycles), 12 תמונות בשנייה, על {on or "המעבד"}', now, N / 2)
        own = on and on != 'CPU' and not on.endswith('+ CPU')                      # כרטיס נפרד: ממנו מחשבים. אחרת מודדים גם את המעבד לבד
        base, ref = (score(on), now) if own else (score(info['cpu']), now if on == 'CPU' else run('CYCLES', 'CPU', 24, limit)[0])
    print('\nסרט אמיתי יכול להיות קל או כבד פי שניים מהסצנה הזאת, ולפעמים יותר. לפני הרינדור מודדים שוב, על הסרט עצמו (clip.py measure).')
    if now and ref and base:
        print('\nכמה כרטיס אחר היה מקצר, רק בסגנון המציאותי. זה חישוב לפי ציוני Blender Open Data, לא מדידה:')
        for g in DATA['cards']:
            est = FIXED + max(0, ref - FIXED) * base / DATA['scores'][g['name']]
            if est < now * 0.75:
                print(f'  {g["name"]}, {g["memory"]}GB: בערך {clip.human(est * N / 2)}')
                out.setdefault('upgrade', []).append(dict(card=g['name'], hours=round(est * N / 7200, 2)))
        if 'upgrade' not in out:
            print('  אף כרטיס ברשימה לא היה משנה הרבה.')
    if a.json:
        Path(a.json).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
