"""מרנדר תמונות מהסרט. מריצים אותו דרך tools/clip.py, לא ישירות.

blender -b --factory-startup --python-exit-code 1 --python engine/film.py -- <פרויקט> <תיקיית פלט> <תמונות> <רוחב> <דגימות> [מנוע] [התקן]
<תמונות> = קובץ JSON עם רשימת מספרי תמונות. זמן = מספר / fps.

כל קובץ ב־scenes/ הוא קטע מהשיר:
    TIME = (0.0, 12.5)                 מתי הוא מתחיל ונגמר
    LOOK = 'day'                       או 'dusk' / 'night' / מילון
    def build(film): ...               בונה פעם אחת. film.song, film.cam, film.width, film.asset('קובץ.png')
    def update(t, film): ...           מזיז הכול לזמן t, כולל המצלמה. לא זוכר כלום מהתמונה הקודמת
"""
import sys, os, json, time, importlib.util
from pathlib import Path

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(HERE))
import bpy
import kit


class Film:
    def asset(self, name):
        """קובץ מהתיקייה assets של הפרויקט, למשל תמונת בסיס."""
        f = self.project / 'assets' / name
        if not f.exists():
            raise SystemExit(f'!! חסר הקובץ {f}')
        return f


def load_scenes(project):
    out = []
    for i, p in enumerate(sorted((project / 'scenes').glob('*.py'))):
        spec = importlib.util.spec_from_file_location(f'scene_{i}', p)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        out.append(m)
    return out


def main():
    a = sys.argv[sys.argv.index('--') + 1:]
    project, out, frames = Path(a[0]), Path(a[1]), json.loads(Path(a[2]).read_text())
    width, samples = int(a[3]), int(a[4])
    cfg = json.loads((project / 'film.json').read_text(encoding='utf-8-sig'))
    fps, (W, H) = cfg['fps'], cfg['size']
    engine = a[5] if len(a) > 5 and a[5] != '-' else cfg.get('engine', 'EEVEE')
    device = a[6] if len(a) > 6 else 'auto'
    height = round(width * H / W / 2) * 2
    out.mkdir(parents=True, exist_ok=True)
    scenes = load_scenes(project)
    groups = {}
    for f in frames:
        t = f / fps
        hit = [i for i, m in enumerate(scenes) if m.TIME[0] <= t < m.TIME[1]]
        if not hit and t >= max(m.TIME[1] for m in scenes):
            hit = [max(range(len(scenes)), key=lambda i: scenes[i].TIME[1])]
        if not hit:
            raise SystemExit(f'!! אין סצנה לזמן {t:.2f}. לבדוק את TIME בקבצים שב־scenes')
        groups.setdefault(hit[0], []).append(f)
    for i, fs in groups.items():
        m, film, t0 = scenes[i], Film(), time.time()
        film.scene, film.cam = kit.stage(getattr(m, 'LOOK', 'day'), engine, width, height, samples, device)
        film.song, film.width, film.project = kit.Song(project / cfg.get('times', 'times.json')), width, project
        m.build(film)
        s = film.scene.render.image_settings
        s.file_format, s.color_mode, s.color_depth, s.compression = 'PNG', 'RGB', '8', 30
        print(f'@@ build {time.time() - t0:.1f} {Path(m.__file__).stem}', flush=True)
        for f in fs:
            t1 = time.time()
            film.scene.frame_set(f)
            m.update(f / fps, film)
            tmp = out / f'_{f:05d}.png'
            film.scene.render.filepath = str(tmp)
            bpy.ops.render.render(write_still=True)
            os.replace(tmp, out / f'{f:05d}.png')                                  # קובץ בשם הסופי הוא תמיד תמונה שלמה
            print(f'@@ frame {f} {time.time() - t1:.2f}', flush=True)


main()
