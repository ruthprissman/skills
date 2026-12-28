"""כל הפעולות על הסרט, בפקודה אחת. רץ עם הפייתון שמגיע בתוך Blender, בלי להתקין שום דבר נוסף.

  python clip.py new <תיקייה> --title "שם" [--song קובץ] [--size 1920x1080]     פרויקט חדש
  python clip.py demo <תיקייה ריקה>                                               הסצנה לדוגמה, מוכנה לטיוטה
  python clip.py board <פרויקט>                                                   storyboard.json -> דף סטוריבורד, ואם יש תמונות גם סרטון עם השיר
  python clip.py picture <פרויקט> board/01.png --prompt קובץ.txt                  תמונה דרך Codex, אם הוא מחובר
  python clip.py approve <פרויקט> storyboard | draft                             רושם שהאדם ראה ואישר. בלי זה render לא מתחיל
  python clip.py still <פרויקט> 3.5 [עוד זמנים] [--full]                          תמונה או כמה, ברגע מסוים בשיר
  python clip.py look  <פרויקט> --from 0 --to 8 [--every 0.25] [--columns 5]      גיליון תמונות, לבדיקת התנועה
  python clip.py draft <פרויקט> [--from --to]                                     טיוטה קטנה עם השיר
  python clip.py measure <פרויקט>                                                 כמה זמן ייקח הרינדור המלא, לפי הסרט עצמו
  python clip.py render <פרויקט> [--from --to] [--stop-at 06:30] [--redo 12-18]   הרינדור המלא. ממשיך מאיפה שנעצר
  python clip.py status <פרויקט>                                                  כמה אחוזים מוכנים
  python clip.py movie <פרויקט>                                                   תמונות + שיר -> הסרט, וגם עותק קטן לטלפון

לעצור רינדור באמצע: ליצור בתיקיית הפרויקט קובץ בשם stop.txt. הרצה חוזרת של render ממשיכה משם.
"""
import argparse, datetime as dt, glob, hashlib, json, os, shutil, statistics, subprocess, sys, tempfile, time
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
WIN = os.name == 'nt'
for s in (sys.stdout, sys.stderr):
    if hasattr(s, 'reconfigure'):
        s.reconfigure(encoding='utf-8', errors='replace')


# ------------------------------------------------------------------ Blender
def find_blender():
    """BLENDER מהסביבה, אחר כך המקומות הרגילים. מעדיף את הגרסה שנבדקה (5.2), ואז את החדשה ביותר."""
    if os.environ.get('BLENDER'):
        return os.environ['BLENDER']
    home, found = Path.home(), []
    if WIN:
        for pat in (os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), 'Blender Foundation', 'Blender*', 'blender.exe'),
                    os.path.join(os.environ.get('LOCALAPPDATA', str(home)), 'blender-song-clip', 'blender*', 'blender.exe'),
                    str(home / 'scoop' / 'apps' / 'blender' / 'current' / 'blender.exe')):
            found += glob.glob(pat)
    else:
        found += glob.glob('/Applications/Blender*.app/Contents/MacOS/Blender') + glob.glob(str(home / 'Applications/Blender*.app/Contents/MacOS/Blender'))
    w = shutil.which('blender')
    if w and 'shims' not in w:
        found.append(w)
    if not found:
        sys.exit('Blender לא נמצא. קודם מתקינים אותו (references/install.md), או קובעים את המשתנה BLENDER.')
    return sorted(found, key=lambda p: ('5.2' in p, p))[-1]


def blender(script, args, log=None, timeout=None):
    """מריץ קובץ בתוך Blender ומחזיר את השורות שלו. אם נכשל, מדפיס את סוף היומן."""
    p = subprocess.run([find_blender(), '--background', '--factory-startup', '--python-exit-code', '1', '--python', str(script), '--', *map(str, args)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', timeout=timeout)
    if p.returncode:
        print('\n'.join([x for x in p.stdout.split('\n') if x.strip()][-18:]))
        sys.exit('!! Blender עצר עם שגיאה. הסיבה בשורות שלמעלה.')
    return p.stdout.split('\n')


class OneAtATime:
    """שני רינדורים יחד על כרטיס אחד לא מהירים יותר, ולפעמים תוקעים אותו. מערכת ההפעלה משחררת את המנעול גם אם קרסנו."""
    def __enter__(self):
        self.f, said = open(os.path.join(tempfile.gettempdir(), 'blender-song-clip.lock'), 'a+b'), False
        while True:
            try:
                self.f.seek(0)
                if WIN:
                    import msvcrt
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if not said:
                    print('רינדור אחר רץ עכשיו, מחכים לתור.', flush=True)
                    said = True
                time.sleep(1)

    def __exit__(self, *_):
        self.f.close()


# ------------------------------------------------------------------ פרויקט
def config(project):
    p = Path(project).resolve()
    if not (p / 'film.json').exists():
        sys.exit(f'אין film.json בתיקייה {p}. פרויקט חדש: clip.py new')
    return p, json.loads((p / 'film.json').read_text(encoding='utf-8-sig'))


def length(p, c):
    if c.get('length'):
        return float(c['length'])
    s = [x for x in blender(SKILL / 'tools' / 'bl_video.py', ['song', p / c['song']]) if x.startswith('@@ song')]
    c['length'] = round(float(s[0].split()[2]), 3)
    (p / 'film.json').write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding='utf-8')
    return c['length']


def listing(files):
    f = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
    json.dump([str(x) for x in files] if files and not isinstance(files[0], int) else files, f)
    f.close()
    return f.name


def shoot(p, c, out, frames, width, samples, engine=None, device='auto'):
    """רינדור קצר, במכה אחת. מחזיר שניות לתמונה."""
    with OneAtATime():
        lines = blender(p / 'engine' / 'film.py', [p, out, listing(frames), width, samples, engine or '-', device])
    return [float(x.split()[3]) for x in lines if x.startswith('@@ frame')]


def fresh(folder):
    """תיקיית בדיקה ריקה. מוחק רק תמונות שהכלי הזה יצר."""
    folder.mkdir(parents=True, exist_ok=True)
    for f in list(folder.glob('[0-9]*.png')) + list(folder.glob('_[0-9]*.png')):
        f.unlink()
    return folder


def cmd_new(a):
    p = Path(a.project).resolve()
    if (p / 'film.json').exists():
        sys.exit(f'כבר יש פרויקט ב־{p}. לא דורסים.')
    for d in ('scenes', 'song', 'checks'):
        (p / d).mkdir(parents=True, exist_ok=True)
    shutil.copytree(SKILL / 'engine', p / 'engine', dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__'))
    w, h = map(int, a.size.lower().split('x'))
    c = dict(title=a.title, fps=24, size=[w, h], engine='EEVEE', samples=16, song='', times='times.json')
    if a.song:
        src = Path(a.song)
        shutil.copy2(src, p / 'song' / ('song' + src.suffix.lower()))
        c['song'] = 'song/song' + src.suffix.lower()
    (p / 'film.json').write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding='utf-8')
    print('נוצר:', p)
    if a.song:
        print(f'אורך השיר: {length(p, c):.1f} שניות')


def cmd_demo(a):
    """פרויקט מוכן עם הסצנה לדוגמה, כדי לראות שהכול עובד לפני שמשקיעים."""
    p = Path(a.project).resolve()
    if p.exists() and any(p.iterdir()):
        sys.exit(f'התיקייה {p} לא ריקה. לבחור שם אחר.')
    shutil.copytree(SKILL / 'demo', p, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__', '*.wav'))
    shutil.copytree(SKILL / 'engine', p / 'engine', ignore=shutil.ignore_patterns('__pycache__'))
    subprocess.run([sys.executable, '-X', 'utf8', str(p / 'make_song.py')], check=True, stdout=subprocess.DEVNULL)
    print('נוצר:', p)


def cmd_still(a):
    p, c = config(a.project)
    out = fresh(p / 'checks' / 'still')
    fr = [round(t * c['fps']) for t in a.times]
    s = shoot(p, c, out, fr, c['size'][0] if a.full else 960, c['samples'] if a.full else 12, a.engine)
    for f, x in zip(fr, s):
        print(f'{out / f"{f:05d}.png"}   {x:.1f} שניות')


def cmd_look(a):
    p, c = config(a.project)
    out = fresh(p / 'checks' / 'look')
    n = int((a.to - a.start) / a.every + 1e-6)
    fr = sorted({round((a.start + k * a.every) * c['fps']) for k in range(n + 1)})
    if len(fr) > 80:
        sys.exit(f'{len(fr)} תמונות בגיליון אחד זה יותר מדי. לקצר את הטווח או להגדיל את --every')
    shoot(p, c, out, fr, a.width, 8, a.engine)
    sheet = p / 'checks' / f'look {a.start:g}-{a.to:g}.jpg'
    blender(SKILL / 'tools' / 'bl_video.py', ['sheet', listing([out / f'{f:05d}.png' for f in fr]), sheet, a.columns, c['fps']])
    print(sheet)


def span(a, p, c):
    L = length(p, c)
    return max(0.0, a.start or 0.0), min(L, a.to or L)


def cmd_draft(a):
    p, c = config(a.project)
    s0, s1 = span(a, p, c)
    out, step, code = fresh(p / 'checks' / 'draft'), 2 if c['fps'] >= 20 else 1, fingerprint(p)
    fr = list(range(round(s0 * c['fps'] / step) * step, round(s1 * c['fps']), step))
    t = time.time()
    s = shoot(p, c, out, fr, 640, 8, a.engine)
    w, h = 640, round(640 * c['size'][1] / c['size'][0] / 2) * 2
    files = [out / f'{f:05d}.png' for f in fr]
    full = s0 == 0 and s1 == length(p, c)
    video = p / f'draft{"" if full else f" {s0:g}-{s1:g}"}.mp4'
    tool = SKILL / 'tools' / 'bl_video.py'
    blender(tool, ['make', listing(files), p / c['song'] if c['song'] else '-', video, c['fps'] // step, c['fps'], w, h, 'HIGH', s0])
    if full:
        (p / 'checks' / 'draft.json').write_text(json.dumps(dict(code=code)))
    blender(tool, ['scan', listing(files), p / 'checks' / 'scan.json'])
    r = json.loads((p / 'checks' / 'scan.json').read_text())
    say = lambda k: ', '.join(f'{x / c["fps"]:.2f}' for x in r[k][:15]) or 'אין'
    print(f'{video}\n{len(fr)} תמונות ב־{(time.time() - t) / 60:.1f} דקות ({statistics.median(s):.2f} שניות לתמונה קטנה)')
    print('קפיצות (מעבר בין סצנות הוא בסדר):', say('jumps'))
    print('תמונות שחורות:', say('dark'), '| תמונות זהות לקודמת (קפוא):', say('still'))


# ------------------------------------------------------------------ אישורים: קודם זול ואז יקר
SHORT = 15      # קטע עד 15 שניות אפשר לרנדר במלואו בלי אישור


def fingerprint(p):
    """חתימה על מה שרואים בסרט: סצנות, זמנים, ערכה ותמונות בסיס."""
    h = hashlib.sha256()
    for f in sorted([*(p / 'scenes').glob('*.py'), *(p / 'engine').glob('*.py'), p / 'times.json', *(p / 'assets').glob('**/*')]):
        if f.is_file():
            h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()


def approvals(p):
    f = p / 'approved.json'
    return json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}


def cmd_approve(a):
    """רק אחרי שהאדם ראה ואמר כן. לא מאשרים בשמו."""
    p, c = config(a.project)
    ok, now = approvals(p), f'{dt.datetime.now():%Y-%m-%d %H:%M}'
    if a.what == 'storyboard':
        if not (p / 'storyboard.html').exists():
            sys.exit('אין עדיין סטוריבורד. קודם clip.py board, ולהראות אותו.')
        ok['storyboard'] = dict(when=now)
    else:
        mark = p / 'checks' / 'draft.json'
        if not mark.exists() or not (p / 'draft.mp4').exists():
            sys.exit('אין עדיין טיוטה של כל השיר. קודם clip.py draft, ולהראות אותה.')
        code = json.loads(mark.read_text())['code']
        if code != fingerprint(p):
            sys.exit('הסצנות השתנו אחרי הטיוטה. להריץ שוב clip.py draft, ולהראות את החדשה.')
        ok['draft'] = dict(when=now, code=code)
    (p / 'approved.json').write_text(json.dumps(ok, ensure_ascii=False, indent=2), encoding='utf-8')
    print('נרשם:', {'storyboard': 'הסטוריבורד אושר', 'draft': 'הטיוטה אושרה'}[a.what])


def gate(p):
    """מה חסר לפני שמותר להתחיל רינדור כבד."""
    ok, miss = approvals(p), []
    if 'storyboard' not in ok:
        miss.append('סטוריבורד שהאדם אישר (clip.py board, ואז approve storyboard)')
    if 'draft' not in ok:
        miss.append('טיוטה של כל השיר שהאדם אישר (clip.py draft, ואז approve draft)')
    elif ok['draft']['code'] != fingerprint(p):
        miss.append('טיוטה מעודכנת: הסצנות השתנו מאז שאושרה (clip.py draft, ואז approve draft)')
    return miss


def human(sec):
    m = max(1, round(sec / 60))
    h, m = divmod(m, 60)
    hours = {0: '', 1: 'שעה', 2: 'שעתיים'}.get(h, f'{h} שעות')
    mins = '' if not m else 'דקה' if m == 1 else f'{m} דקות'
    return f'{hours} ו־{mins}' if hours and mins[:1].isdigit() else f'{hours} ו{mins}' if hours and mins else hours or mins


def cmd_measure(a):
    """מודד תמונות מלאות מהסרט עצמו, מפוזרות לאורכו, ומכפיל. זה המספר שמותר להגיד לאדם."""
    p, c = config(a.project)
    s0, s1 = span(a, p, c)
    N = round((s1 - s0) * c['fps'])
    out, vals = fresh(p / 'checks' / 'measure'), []
    for k in range(a.points):                                                      # כל נקודה בתהליך נפרד: שתי תמונות, והראשונה (חימום) לא נספרת
        f = round((s0 + (s1 - s0) * (k + 0.5) / a.points) * c['fps'])
        x = shoot(p, c, out, [f, f + 1], c['size'][0], c['samples'], a.engine)
        vals.append(x[-1])
        print(f'שנייה {f / c["fps"]:.1f}: {x[-1]:.1f} שניות לתמונה', flush=True)
    avg = sum(vals) / len(vals)
    mb = statistics.mean(f.stat().st_size for f in out.glob('[0-9]*.png')) / 1e6
    print(f'{N} תמונות × {avg:.1f} שניות = {human(N * avg)}. עם מרווח ביטחון של רבע: {human(N * avg * 1.25)}.')
    print(f'מקום בדיסק: {N * mb / 1000:.1f}GB. פנוי: {shutil.disk_usage(p).free / 1e9:.0f}GB.')


# ------------------------------------------------------------------ הרינדור המלא
def whole(f):
    """PNG שלם נגמר תמיד ב־IEND. קובץ שנקטע באמצע (הפסקת חשמל) נמחק ומרונדר שוב."""
    try:
        with open(f, 'rb') as h:
            h.seek(-12, 2)
            if b'IEND' in h.read():
                return True
        os.remove(f)
    except OSError:
        pass
    return False


def freeze(p, out):
    """הרינדור עובד על עותק של הקוד. כך אפשר להמשיך לשנות סצנות בלי לשבור סרט באמצע."""
    code = out / '_code'
    tmp = out / '_code_new'
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for n in ('film.json', 'times.json'):
        if (p / n).exists():
            shutil.copy2(p / n, tmp / n)
    for n in ('scenes', 'engine', 'assets'):
        if (p / n).exists():
            shutil.copytree(p / n, tmp / n, ignore=shutil.ignore_patterns('__pycache__'))
    shutil.rmtree(code, ignore_errors=True)
    os.replace(tmp, code)
    return code


def awake():
    """המחשב לא נרדם כל עוד הרינדור רץ. המסך כן יכול להיכבות."""
    if WIN:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    elif sys.platform == 'darwin':
        subprocess.Popen(['caffeinate', '-i', '-w', str(os.getpid())])


def when(text):
    if not text:
        return None
    if len(text) <= 5:
        h, m = map(int, text.split(':'))
        t = dt.datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
        return t if t > dt.datetime.now() else t + dt.timedelta(days=1)
    return dt.datetime.fromisoformat(text)


def cmd_render(a):
    p, c = config(a.project)
    s0, s1 = span(a, p, c)
    out = p / 'frames'
    heavy, passed = s1 - s0 > SHORT, out / 'approved.txt'                          # הסימן נכתב רק כשרינדור מלא עבר את הנעילה. קטע קצר לא פותח אותה
    x, y = (float(v) for v in a.redo.split('-')) if a.redo else (0, 0)
    if (heavy and not passed.exists() or y - x > SHORT) and not a.without_draft:
        miss = gate(p)
        if miss:
            sys.exit('הרינדור המלא לא התחיל. הוא לוקח שעות, ולכן קודם צריך:\n- ' + '\n- '.join(miss))
    out.mkdir(exist_ok=True)
    width, samples = c['size'][0], c['samples']
    mark = dict(width=width, samples=samples, engine=a.engine or c['engine'], fps=c['fps'])
    m = out / 'settings.json'
    if m.exists() and json.loads(m.read_text()) != mark and any(out.glob('[0-9]*.png')):
        sys.exit(f'בתיקייה frames יש תמונות בהגדרות אחרות: {m.read_text()}. להחזיר את ההגדרות, או לשנות את שם התיקייה הישנה.')
    m.write_text(json.dumps(mark))
    fr = list(range(round(s0 * c['fps']), round(s1 * c['fps'])))
    code = out / '_code'

    def aside(files):
        old = out / 'old' / time.strftime('%Y-%m-%d %H.%M.%S')
        if files:
            old.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.move(str(f), old / f.name)
        return old

    if not passed.exists() and code.exists() and fingerprint(code) != fingerprint(p):       # תמונות מקטע ניסיון, מלפני שהסצנות השתנו
        stale = list(out.glob('[0-9]*.png'))
        aside(stale)
        shutil.rmtree(code)
        if stale:
            print(f'{len(stale)} תמונות מגרסה קודמת של הסצנות הועברו לתיקייה old.')
    if heavy and not passed.exists():
        passed.write_text(f'{dt.datetime.now():%Y-%m-%d %H:%M}' + (' בלי טיוטה, לבקשת האדם' if a.without_draft else ''), encoding='utf-8')
    if a.redo:
        moved = [out / f'{f:05d}.png' for f in range(round(x * c['fps']), round(y * c['fps']) + 1) if (out / f'{f:05d}.png').exists()]
        old = aside(moved)
        print(f'{len(moved)} תמונות הועברו אל {old}, והקוד המעודכן נכנס לרינדור.')
    if a.redo or not code.exists() or not any(out.glob('[0-9]*.png')):
        code = freeze(p, out)
    stop_file, stop, log = p / 'stop.txt', when(a.stop_at), open(p / 'render.log', 'a', encoding='utf-8')
    if stop_file.exists():
        stop_file.unlink()

    def say(x):
        x = f'{dt.datetime.now():%d.%m %H:%M:%S}  {x}'
        print(x, flush=True)
        log.write(x + '\n'); log.flush()

    awake()
    done = {f for f in fr if whole(out / f'{f:05d}.png')}
    say(f'מתחילים: {len(fr)} תמונות, {len(done)} כבר קיימות' + (f', עד {stop:%d.%m %H:%M}' if stop else ''))
    times, empty, why, told = [], 0, None, 0.0

    def progress(last=False):
        nonlocal told
        left = len(fr) - len(done)
        each = statistics.mean(times[-60:]) if times else 0
        eta = dt.datetime.now() + dt.timedelta(seconds=left * each)
        line = f'{100 * len(done) / len(fr):.0f}%  ({len(done)} מתוך {len(fr)})' + (f'  {each:.1f} שניות לתמונה, סיום בערך ב־{eta:%H:%M %d.%m}' if times and left else '')
        (p / 'progress.txt').write_text(line, encoding='utf-8')
        if last or time.time() - told > 300:
            told = time.time()
            say(line)

    with OneAtATime():
        while len(done) < len(fr) and not why and empty < 4:
            part = [f for f in fr if f not in done][:240]                          # מקטעים: הזיכרון מתנקה, ותקלה עולה מעט
            err = open(p / 'blender.log', 'w+', encoding='utf-8', errors='replace')
            q = subprocess.Popen([find_blender(), '--background', '--factory-startup', '--python-exit-code', '1', '--python', str(code / 'engine' / 'film.py'), '--',
                                  str(code), str(out), listing(part), str(width), str(samples), a.engine or '-', a.device], stdout=err, stderr=subprocess.STDOUT)
            last, got, mark_t = time.time(), 0, None
            patience = lambda: max(60, 12 * statistics.median(times[-60:])) if times else 420
            while q.poll() is None:
                time.sleep(0.5)
                new = [f for f in part if f not in done and (out / f'{f:05d}.png').exists()]
                for f in new:
                    now = os.path.getmtime(out / f'{f:05d}.png')
                    if mark_t:
                        times.append(max(0.01, now - mark_t))
                    mark_t, last, got = now, time.time(), got + 1
                    done.add(f)
                if new:
                    progress()
                if stop and dt.datetime.now() >= stop:
                    why = 'הגיעה השעה שנקבעה'
                elif stop_file.exists():
                    why = 'נמצא stop.txt'
                if why or time.time() - last > patience():
                    q.kill(); q.wait()
                    if not why:
                        say(f'נתקע אחרי {got} תמונות במקטע. מפעיל מחדש מאותה נקודה.')
                    break
            err.close()
            done = {f for f in fr if whole(out / f'{f:05d}.png')}
            empty = 0 if got else empty + 1
            if q.returncode and not got and not why:
                say('שגיאה:\n' + '\n'.join((p / 'blender.log').read_text(encoding='utf-8', errors='replace').strip().split('\n')[-12:]))
    progress(True)
    if why:
        say(f'עצרנו: {why}. הרצה חוזרת של render ממשיכה מכאן.')
    elif len(done) == len(fr):
        say('כל התמונות מוכנות. השלב הבא: clip.py movie')
    else:
        say('ארבעה ניסיונות בלי אף תמונה חדשה. צריך לטפל בשגיאה שלמעלה.')
        sys.exit(1)


def cmd_status(a):
    p, c = config(a.project)
    print((p / 'progress.txt').read_text(encoding='utf-8') if (p / 'progress.txt').exists() else 'הרינדור המלא עוד לא התחיל.')


def cmd_movie(a):
    p, c = config(a.project)
    L, tool = length(p, c), SKILL / 'tools' / 'bl_video.py'
    fr = list(range(0, round(L * c['fps'])))
    files = [p / 'frames' / f'{f:05d}.png' for f in fr]
    miss = [f for f, x in zip(fr, files) if not x.exists()]
    if miss:
        sys.exit(f'חסרות {len(miss)} תמונות, הראשונה בשנייה {miss[0] / c["fps"]:.2f}. להריץ שוב render.')
    (w, h), song = c['size'], (p / c['song'] if c['song'] else '-')
    name = ''.join(x for x in c['title'] if x not in '\\/:*?"<>|').strip() or 'הסרט'
    big, small = p / f'{name}.mp4', p / f'{name} - לטלפון.mp4'
    k = 1280 / max(w, h)
    blender(tool, ['make', listing(files), song, big, c['fps'], c['fps'], w, h, 'PERC_LOSSLESS', 0])
    blender(tool, ['make', listing(files), song, small, c['fps'], c['fps'], round(w * k / 2) * 2, round(h * k / 2) * 2, 'MEDIUM', 0])
    for f in (big, small):
        r = json.loads([x for x in blender(tool, ['probe', f]) if x.startswith('@@ probe')][0][9:])
        ok = r['frames'] == len(fr) and abs(r['frames'] / r['fps'] - L) < 0.1 and (song == '-' or abs(r['sound'] - L) < 0.3)
        print(f'{"תקין" if ok else "!! לא תקין"}: {f}\n   {r["width"]}x{r["height"]}, {r["frames"]} תמונות, {r["frames"] / r["fps"]:.2f} שניות, קול {r["sound"]} שניות, {r["mb"]}MB')


# ------------------------------------------------------------------ תמונות בסיס, דרך Codex
def cmd_picture(a):
    """תמונה אחת מ־Codex, על חשבון מכסת ChatGPT של האדם. רץ בתיקייה זמנית, בלי גישה לפרויקט."""
    p, c = config(a.project)
    target = (p / a.name).resolve()
    if p not in target.parents or target.suffix.lower() != '.png':
        sys.exit('השם צריך להיות קובץ PNG בתוך הפרויקט, למשל board/01.png או assets/sky.png')
    if target.exists():
        sys.exit(f'כבר יש קובץ {target}. לבחור שם חדש, כדי שאפשר יהיה להשוות.')
    words = Path(a.prompt).read_text(encoding='utf-8-sig').strip()
    codex = shutil.which('codex')
    if not codex:
        sys.exit(f'Codex לא מותקן. אפשר גם בלעדיו: להדביק את התיאור ב־ChatGPT, ולשמור את התמונה בשם {target}')
    size = dict(wide='landscape 1536x1024', square='square 1024x1024', tall='portrait 1024x1536')[a.shape]
    ask = f"""Use your built-in image generation tool ($imagegen) to create ONE image and save it into the current working directory as `picture.png`.
Do NOT write code, do NOT ask questions, do NOT run other tools. Generate, save, and reply with the full file path.
Orientation: {size}. Quality: high.
{"Match the art style, palette and light of the attached reference image." if a.like else ""}

{words}

STRICT: no text, no letters, no numbers, no logos, no watermark."""
    home = Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'generated_images'
    began = time.time()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        cmd = [codex, 'exec']
        if a.like:
            shutil.copy2(Path(a.like) if Path(a.like).is_file() else p / a.like, Path(d) / 'reference.png')
            cmd += ['-i', str(Path(d) / 'reference.png')]
        cmd += ['-s', 'workspace-write', '--skip-git-repo-check', '--cd', d]
        try:
            q = subprocess.run(cmd + ['-'], input=ask, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', timeout=600)
            said = q.stdout
        except subprocess.TimeoutExpired:
            said = 'עברו עשר דקות בלי תמונה.'
        got = Path(d) / 'picture.png'
        if not got.exists():                                                       # לפעמים הקובץ נשאר רק במטמון של Codex. לוקחים רק חדש, אף פעם לא ישן
            new = [f for f in home.glob('**/*.png') if f.stat().st_mtime >= began] if home.exists() else []
            got = max(new, key=lambda f: f.stat().st_mtime) if new else None
        if not got:
            print('\n'.join([x for x in said.split('\n') if x.strip()][-8:]))
            sys.exit('לא התקבלה תמונה. אם כתוב usage limit, נגמרה המכסה: מחכים לאיפוס או ממשיכים בלי תמונות. לא מנסים שוב ושוב.')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(got, target)
    book = p / 'pictures.json'
    seen = json.loads(book.read_text(encoding='utf-8')) if book.exists() else []
    seen.append(dict(file=a.name, shape=a.shape, like=a.like, prompt=words))
    book.write_text(json.dumps(seen, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'{target}   {time.time() - began:.0f} שניות')


# ------------------------------------------------------------------ סטוריבורד
def cmd_board(a):
    p, c = config(a.project)
    b = json.loads((p / 'storyboard.json').read_text(encoding='utf-8-sig'))
    from html import escape as e
    t = lambda x: f'{int(x) // 60}:{int(x) % 60:02d}'
    cards = ''
    for i, s in enumerate(b['shots'], 1):
        pic = f'<img src="{e(s["image"])}" alt="{e(s["see"])}">' if s.get('image') and (p / s['image']).exists() else '<div class="empty">עוד אין תמונה</div>'
        rows = ''.join(f'<dt>{n}</dt><dd>{e(s[k])}</dd>' for k, n in (('see', 'מה רואים'), ('words_from', 'ממה עשויות המילים'), ('moves', 'מה זז'), ('camera', 'מצלמה'), ('light', 'אור')) if s.get(k))
        cards += f'<article><div class="pic">{pic}</div><div class="txt"><p class="time"><bdi>{t(s["start"])}–{t(s["end"])}</bdi> · תמונה <bdi>{i}</bdi></p><h2>{"<br>".join(e(x) for x in s.get("lines", [])) or "בלי שירה"}</h2><dl>{rows}</dl></div></article>'
    rules = ''.join(f'<li>{e(x)}</li>' for x in b.get('rules', []))
    html = f'''<!doctype html><html lang="he" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>סטוריבורד: {e(c["title"])}</title><style>
:root{{color-scheme:light}}*{{box-sizing:border-box}}body{{margin:0;background:#f6f3ec;color:#23261f;font:17px/1.6 "Segoe UI",Arial,"Noto Sans Hebrew",sans-serif}}main{{max-width:1080px;margin:auto;padding:40px 20px 80px}}
h1{{font-size:clamp(28px,5vw,44px);line-height:1.2;margin:0 0 8px}}.idea{{font-size:20px;max-width:60ch;margin:0 0 20px}}ul{{margin:0 0 32px;padding-inline-start:22px}}
article{{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:28px;padding:28px 0;border-top:1px solid #d5cfbf}}img,.empty{{width:100%;aspect-ratio:{c["size"][0]}/{c["size"][1]};object-fit:cover;border-radius:10px;display:block}}.empty{{display:grid;place-items:center;background:#e9e3d4;color:#5d5a4d}}
h2{{font-size:22px;line-height:1.35;margin:2px 0 12px}}.time{{margin:0;color:#5d5a4d}}dl{{margin:0;display:grid;grid-template-columns:auto 1fr;gap:4px 14px}}dt{{color:#5d5a4d}}dd{{margin:0}}@media(max-width:720px){{article{{grid-template-columns:1fr;gap:14px}}dl{{grid-template-columns:1fr;gap:0}}dd{{margin-bottom:8px}}}}
</style><main><h1>{e(c["title"])}</h1><p class="idea">{e(b.get("idea", ""))}</p>{f"<ul>{rules}</ul>" if rules else ""}{cards}</main></html>'''
    (p / 'storyboard.html').write_text(html, encoding='utf-8')
    pics = [p / s.get('image', '') for s in b['shots']]
    if all(x.is_file() for x in pics):
        L, fps, h = length(p, c) if c['song'] else b['shots'][-1]['end'], 12, c['size']
        cuts = [0] + [round(s['start'] * fps) for s in b['shots'][1:]] + [round(L * fps)]
        slides = [[str(x), i, max(1, j - i)] for x, i, j in zip(pics, cuts, cuts[1:])]
        f = Path(listing([]))
        f.write_text(json.dumps(slides), encoding='utf-8')
        k = 1280 / max(h)
        blender(SKILL / 'tools' / 'bl_video.py', ['slides', f, p / c['song'] if c['song'] else '-', p / 'storyboard.mp4', fps, round(h[0] * k / 2) * 2, round(h[1] * k / 2) * 2])
        print(p / 'storyboard.mp4')
    gaps = [f'{t(x["end"])}–{t(y["start"])}' for x, y in zip(b['shots'], b['shots'][1:]) if y['start'] - x['end'] > 0.05]
    print(p / 'storyboard.html')
    if gaps:
        print('יש זמן בשיר בלי תמונה:', ', '.join(gaps))


def main():
    A = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    S = A.add_subparsers(dest='cmd', required=True)
    def add(name, fn, span=False):
        x = S.add_parser(name)
        x.add_argument('project')
        x.add_argument('--engine', choices=['EEVEE', 'CYCLES'])
        x.set_defaults(fn=fn)
        if span:
            x.add_argument('--from', dest='start', type=float)
            x.add_argument('--to', type=float)
        return x
    n = add('new', cmd_new); n.add_argument('--title', required=True); n.add_argument('--song'); n.add_argument('--size', default='1920x1080')
    add('demo', cmd_demo)
    add('board', cmd_board)
    n = add('approve', cmd_approve); n.add_argument('what', choices=['storyboard', 'draft'])
    n = add('picture', cmd_picture); n.add_argument('name'); n.add_argument('--prompt', required=True, help='קובץ טקסט עם תיאור התמונה, באנגלית')
    n.add_argument('--shape', choices=['wide', 'square', 'tall'], default='wide'); n.add_argument('--like', help='תמונה קיימת, כדי לשמור על אותו סגנון')
    n = add('still', cmd_still); n.add_argument('times', type=float, nargs='+'); n.add_argument('--full', action='store_true')
    n = add('look', cmd_look); n.add_argument('--from', dest='start', type=float, required=True); n.add_argument('--to', type=float, required=True)
    n.add_argument('--every', type=float, default=0.25); n.add_argument('--columns', type=int, default=4); n.add_argument('--width', type=int, default=640)
    add('draft', cmd_draft, True)
    n = add('measure', cmd_measure, True); n.add_argument('--points', type=int, default=5)
    n = add('render', cmd_render, True); n.add_argument('--stop-at'); n.add_argument('--redo'); n.add_argument('--device', default='auto')
    n.add_argument('--without-draft', action='store_true', help='רק אם האדם ביקש במפורש לדלג על הטיוטה, אחרי ששמע מה זה עלול לעלות')
    add('status', cmd_status)
    add('movie', cmd_movie)
    a = A.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
