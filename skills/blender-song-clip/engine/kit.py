"""ערכת הבנייה של הקליפ. רצה בתוך Blender (5.2 ומעלה).

הכלל שמחזיק הכול: כל תמונה היא פונקציה של הזמן בשיר. אין מצב שנשמר מתמונה לתמונה,
ולכן אפשר לרנדר כל קטע לבד, לעצור, להמשיך, ולתקן שנייה אחת בלי לגעת בשאר.

יחידות: 1 = בערך 15 ס"מ בעולם מוקטן של חפצים. y גדל הרחק מהמצלמה, z למעלה.
"""
import bpy, json, math, os, re, struct, unicodedata
import numpy as np
from pathlib import Path
from mathutils import Matrix, Vector

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
rng = np.random.default_rng
_CACHE = {}


def cached(key, make):
    """חומר או רשת שנבנים פעם אחת ומשותפים להרבה חפצים."""
    if key not in _CACHE:
        _CACHE[key] = make()
    return _CACHE[key]


# ------------------------------------------------------------------ מספרים ותנועה
def clamp(x, a=0.0, b=1.0):
    return min(b, max(a, x))


def ramp(a, b, t):
    """0 לפני a, 1 אחרי b, ומעבר רך ביניהם."""
    x = clamp((t - a) / (b - a))
    return x * x * (3 - 2 * x)


def spring(x, freq=2.2, damp=5.0):
    """הגעה ליעד עם חריגה קטנה והתייצבות. x = הזמן מאז שהתנועה התחילה."""
    return 0.0 if x <= 0 else 1 - math.exp(-damp * x) * math.cos(2 * math.pi * freq * x)


def gust(x, t):
    """משב רוח שנוסע לאורך הנוף, 0 עד 1. אותו משב מזיז דשא, פרחים ועלים."""
    a = np.sin(np.asarray(x) * 0.22 + t * 1.05) * 0.5 + 0.5
    b = np.sin(np.asarray(x) * 0.09 - t * 0.41 + 1.3) * 0.5 + 0.5
    return a ** 3 * (0.35 + 0.65 * b)


def path(keys, t):
    """מסלול חלק דרך נקודות [(זמן, ערך או וקטור), ...], בלי חריגות ובלי קפיצות מהירות."""
    T = np.array([k[0] for k in keys], float)
    Y = np.array([np.atleast_1d(np.asarray(k[1], float)) for k in keys])
    if t <= T[0] or len(T) == 1:
        return Y[0]
    if t >= T[-1]:
        return Y[-1]
    h = np.diff(T)
    d = np.diff(Y, axis=0) / h[:, None]
    m = np.zeros_like(Y)
    if len(T) > 2:
        w1, w2 = (2 * h[1:] + h[:-1])[:, None], (h[1:] + 2 * h[:-1])[:, None]
        ok = d[:-1] * d[1:] > 0
        with np.errstate(divide='ignore', invalid='ignore'):
            m[1:-1] = np.where(ok, (w1 + w2) / (w1 / d[:-1] + w2 / d[1:]), 0)
    i = int(np.searchsorted(T, t) - 1)
    u = (t - T[i]) / h[i]
    a = 2 * u ** 3 - 3 * u * u + 1
    return a * Y[i] + (u ** 3 - 2 * u * u + u) * h[i] * m[i] + (1 - a) * Y[i + 1] + (u ** 3 - u * u) * h[i] * m[i + 1]


def hop(t, hops):
    """קפיצות [(זמן יציאה, זמן נחיתה, ממקום, למקום, גובה)]. מחזיר מקום, מתיחה (1 = רגיל), הטיה.
    יש בזה התכווצות לפני הקפיצה, מתיחה באוויר ומעיכה בנחיתה: זה מה שנותן לחפץ אופי בלי פנים."""
    pos, squash, tilt = np.array(hops[0][2], float), 1.0, 0.0
    for a, b, p0, p1, high in hops:
        p0, p1 = np.array(p0, float), np.array(p1, float)
        if t >= b:
            x = t - b
            pos, squash, tilt = p1, 1 - 0.30 * math.exp(-9 * x) * math.cos(x * 22), 0.0
        elif t >= a:
            u = (t - a) / (b - a)
            if u < 0.16:
                pos, squash = p0, 1 - 0.28 * math.sin(u / 0.16 * math.pi / 2)
            else:
                v = (u - 0.16) / 0.84
                pos = p0 + (p1 - p0) * v
                pos[2] += 4 * high * v * (1 - v)
                squash, tilt = 1 + 0.24 * abs(1 - 2 * v), (p1[0] - p0[0]) * 0.35 * math.sin(v * 2 * math.pi)
            break
        else:
            break
    return pos, squash, tilt


def put(obj, pos, squash=1.0, tilt=0.0, yaw=0.0, size=1.0, pitch=0.0):
    k = 1 / math.sqrt(max(0.3, squash))
    obj.location = tuple(pos)
    obj.scale = (size * k, size * k, size * squash)
    obj.rotation_euler = (pitch, tilt, yaw)


# ------------------------------------------------------------------ צבע וחומר
def lin(c):
    """'#rrggbb' לצבע לינארי."""
    if not isinstance(c, str):
        return tuple(c)
    return tuple((x / 12.92) if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
                 for x in (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)))


def material(name, color='#ffffff', rough=0.5, metal=0.0, glass=0.0, glow=0.0, through=0.0, coat=0.0,
             sheen=0.0, sss=0.0, vary=0.0, vary_scale=8.0, bump=0.0, bump_scale=40.0, by_vertex=False, image=None, ior=1.45):
    """through = אור שעובר דרך עלה או נייר. vary = אי־אחידות בגוון. bump = חספוס. by_vertex = צבע מתוך הרשת."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    T, N, L = m.node_tree, m.node_tree.nodes, m.node_tree.links
    b, col = N['Principled BSDF'], (*lin(color), 1)
    for k, v in (('Base Color', col), ('Roughness', rough), ('Metallic', metal), ('Transmission Weight', glass), ('IOR', ior),
                 ('Coat Weight', coat), ('Sheen Weight', sheen), ('Subsurface Weight', sss), ('Subsurface Scale', 0.05)):
        b.inputs[k].default_value = v
    src, where = None, N.new('ShaderNodeTexCoord').outputs['Object']
    if by_vertex:
        a = N.new('ShaderNodeAttribute')
        a.attribute_name = 'col'
        src = a.outputs['Color']
    if image is not None:
        a = N.new('ShaderNodeTexImage')
        a.image = image
        src = a.outputs['Color']
    if vary:
        n, h, r = N.new('ShaderNodeTexNoise'), N.new('ShaderNodeHueSaturation'), N.new('ShaderNodeMapRange')
        n.inputs['Scale'].default_value, n.inputs['Detail'].default_value = vary_scale, 6
        for i, v in enumerate((0.3, 0.7, 1 - vary, 1 + vary)):
            r.inputs[i + 1].default_value = v
        h.inputs['Color'].default_value = col
        if src:
            L.new(src, h.inputs['Color'])
        L.new(where, n.inputs['Vector']); L.new(n.outputs[0], r.inputs[0]); L.new(r.outputs[0], h.inputs['Value'])
        src = h.outputs[0]
    if bump:
        n, u = N.new('ShaderNodeTexNoise'), N.new('ShaderNodeBump')
        n.inputs['Scale'].default_value, n.inputs['Detail'].default_value = bump_scale, 4
        u.inputs['Strength'].default_value, u.inputs['Distance'].default_value = bump, 0.02
        L.new(where, n.inputs['Vector']); L.new(n.outputs[0], u.inputs['Height']); L.new(u.outputs[0], b.inputs['Normal'])
    if src:
        L.new(src, b.inputs['Base Color'])
    if glow:
        b.inputs['Emission Strength'].default_value = glow
        b.inputs['Emission Color'].default_value = col
        if src:
            L.new(src, b.inputs['Emission Color'])
    if through:
        s, x = N.new('ShaderNodeBsdfTranslucent'), N.new('ShaderNodeMixShader')
        s.inputs[0].default_value, x.inputs[0].default_value = col, through
        if src:
            L.new(src, s.inputs[0])
        L.new(b.outputs[0], x.inputs[1]); L.new(s.outputs[0], x.inputs[2]); L.new(x.outputs[0], N['Material Output'].inputs[0])
    if glass:
        for k, v in (('use_raytrace_refraction', True), ('surface_render_method', 'DITHERED'), ('thickness_mode', 'SLAB')):
            try:
                setattr(m, k, v)
            except (AttributeError, TypeError):
                pass
    return m


def picture(name, rgb):
    """מערך (גובה, רוחב, 3) של צבעים 0–1 כמו על מסך -> תמונה שאפשר להלביש על חפץ. שורה 0 למטה."""
    h, w = rgb.shape[:2]
    im = bpy.data.images.new(name, w, h)
    im.pixels.foreach_set(np.dstack([rgb, np.ones((h, w))]).astype(np.float32).ravel())
    im.pack()
    return im


def load_picture(path, cut=False):
    """תמונה מקובץ. cut=True: הרקע האחיד סביב הדבר נעשה שקוף, לפי הצבע שבשולי התמונה."""
    im = bpy.data.images.load(str(path))
    if not cut:
        im.pack()
        return im
    w, h = im.size
    px = np.empty(w * h * 4, np.float32)
    im.pixels.foreach_get(px)
    px = px.reshape(h, w, 4)
    edge = np.concatenate([px[:4].reshape(-1, 4), px[-4:].reshape(-1, 4), px[:, :4].reshape(-1, 4), px[:, -4:].reshape(-1, 4)])[:, :3]
    key = np.median(edge, 0)
    a = np.clip((np.linalg.norm(px[..., :3] - key, axis=2) - 0.12) / 0.22, 0, 1)
    rgb = np.clip((px[..., :3] - (1 - a[..., None]) * key) / np.maximum(a[..., None], 0.05), 0, 1)     # מנקה את צבע הרקע מהקצוות
    out = bpy.data.images.new(im.name + ' cut', w, h, alpha=True)
    out.pixels.foreach_set(np.dstack([rgb, a * px[..., 3]]).astype(np.float32).ravel())
    out.pack()
    bpy.data.images.remove(im)
    return out


# ------------------------------------------------------------------ צורות
def link(obj, parent=None):
    bpy.context.scene.collection.objects.link(obj)
    if parent:
        obj.parent = parent
    return obj


def empty(name='group', parent=None):
    """ידית: מזיזים אותה, וכל מה שמחובר אליה זז איתה."""
    return link(bpy.data.objects.new(name, None), parent)


def mesh(name, verts, faces, mat=None, smooth=True, uv=None, col=None, parent=None):
    d = bpy.data.meshes.new(name)
    V = np.asarray(verts, np.float32)
    if isinstance(faces, np.ndarray):
        k = faces.shape[1]
        d.vertices.add(len(V)); d.vertices.foreach_set('co', V.ravel())
        d.loops.add(faces.size); d.loops.foreach_set('vertex_index', faces.ravel().astype(np.int32))
        d.polygons.add(len(faces)); d.polygons.foreach_set('loop_start', np.arange(0, faces.size, k, dtype=np.int32))
        d.update(calc_edges=True)
    else:
        d.from_pydata(V.tolist(), [], faces)
    d.polygons.foreach_set('use_smooth', np.full(len(d.polygons), bool(smooth)))
    if uv is not None:
        idx = np.empty(len(d.loops), np.int32)
        d.loops.foreach_get('vertex_index', idx)
        d.uv_layers.new().data.foreach_set('uv', np.asarray(uv, np.float32)[idx].ravel())
    if col is not None:
        a = d.color_attributes.new('col', 'FLOAT_COLOR', 'POINT')
        a.data.foreach_set('color', np.c_[col, np.ones(len(col))].astype(np.float32).ravel())
    if mat:
        d.materials.append(mat)
    return link(bpy.data.objects.new(name, d), parent)


def soften(obj, bevel=0.02, segments=3, subdiv=0):
    """פינות מעוגלות. חפץ בלי עיגול בפינות נראה מיד כמו מחשב."""
    if bevel:
        b = obj.modifiers.new('b', 'BEVEL')
        b.width, b.segments, b.limit_method, b.angle_limit = bevel, segments, 'ANGLE', 0.7
    if subdiv:
        s = obj.modifiers.new('s', 'SUBSURF')
        s.levels = s.render_levels = subdiv
    return obj


def lathe(name, profile, mat, n=64, parent=None, subdiv=1, colors=None):
    """גוף סיבובי מפרופיל [(רדיוס, גובה)]: כד, נר, עפרון, כדור פורח. colors(זווית, גובה 0–1) -> rgb לינארי."""
    p = np.asarray(profile, float)
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    V = np.stack([np.outer(p[:, 0], np.cos(a)), np.outer(p[:, 0], np.sin(a)), np.repeat(p[:, 1:2], n, 1)], -1).reshape(-1, 3)
    i, j = np.arange(len(p) - 1)[:, None] * n, np.arange(n)[None]
    k = (j + 1) % n
    col = None
    if colors:
        z = (p[:, 1] - p[:, 1].min()) / max(1e-6, np.ptp(p[:, 1]))
        col = np.array([colors(x, y) for y in z for x in a])
    o = mesh(name, V, np.stack([i + j, i + k, i + n + k, i + n + j], -1).reshape(-1, 4), mat, col=col, parent=parent)
    return soften(o, 0, subdiv=subdiv) if subdiv else o


def tube(name, points, radius, mat, n=10, parent=None):
    """צינור לאורך נקודות: חבל, גבעול, כבל, ידית. radius מספר, או רשימה לכל נקודה."""
    P = np.asarray(points, float)
    r = np.broadcast_to(np.asarray(radius, float), len(P))
    d = np.gradient(P, axis=0)
    d /= np.linalg.norm(d, axis=1)[:, None] + 1e-9
    u = np.cross(d, [0.0, 0.0, 1.0])
    flat = np.linalg.norm(u, axis=1) < 1e-3
    u[flat] = np.cross(d[flat], [0.0, 1.0, 0.0])
    u /= np.linalg.norm(u, axis=1)[:, None]
    w = np.cross(u, d)
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    V = (P[:, None] + r[:, None, None] * (np.cos(a)[None, :, None] * u[:, None] + np.sin(a)[None, :, None] * w[:, None])).reshape(-1, 3)
    i, j = np.arange(len(P) - 1)[:, None] * n, np.arange(n)[None]
    k = (j + 1) % n
    F = np.stack([i + j, i + k, i + n + k, i + n + j], -1).reshape(-1, 4).tolist()
    return mesh(name, V, F + [list(range(n))[::-1], list(range(len(V) - n, len(V)))], mat, parent=parent)


def slab(name, outline, thick, mat, bevel=0.02, uv=None, parent=None):
    """צורה שטוחה עם עובי, לפי קו מתאר [(x,y)]: קרש, דף, ביסקוויט, מגנט."""
    P = np.asarray(outline, float)
    n = len(P)
    V = np.r_[np.c_[P, np.full(n, -thick / 2)], np.c_[P, np.full(n, thick / 2)]]
    F = [list(range(n))[::-1], list(range(n, 2 * n))] + [[i, (i + 1) % n, n + (i + 1) % n, n + i] for i in range(n)]
    return soften(mesh(name, V, F, mat, smooth=False, uv=None if uv is None else np.r_[uv, uv], parent=parent), bevel)


def box(name, size, mat, bevel=0.03, parent=None):
    x, y, z = (s / 2 for s in size)
    return slab(name, [(-x, -y), (x, -y), (x, y), (-x, y)], z * 2, mat, bevel, parent=parent)


def panel(name, path, width, cut=False, lit=True, power=1.0, parent=None):
    """תמונה שעומדת בעולם כמו תפאורה מנייר, והתחתית שלה בגובה 0. הגובה נקבע לפי התמונה.
    lit=True: האור של הסצנה נופל עליה ויש לה צל. lit=False: תפאורה רחוקה שמאירה את עצמה בעוצמה power, למשל שמיים מצוירים."""
    im = load_picture(path, cut)
    w, h = width, width * im.size[1] / im.size[0]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    N, L = m.node_tree.nodes, m.node_tree.links
    b, t = N['Principled BSDF'], N.new('ShaderNodeTexImage')
    t.image, t.extension = im, 'EXTEND'
    b.inputs['Roughness'].default_value, b.inputs['Specular IOR Level'].default_value = 0.9, 0.2
    if lit:
        L.new(t.outputs['Color'], b.inputs['Base Color'])
    else:
        b.inputs['Base Color'].default_value, b.inputs['Emission Strength'].default_value = (0, 0, 0, 1), power
        b.inputs['Specular IOR Level'].default_value = 0
        L.new(t.outputs['Color'], b.inputs['Emission Color'])
    L.new(t.outputs['Alpha'], b.inputs['Alpha'])
    o = mesh(name, [(-w / 2, 0, 0), (w / 2, 0, 0), (w / 2, 0, h), (-w / 2, 0, h)], [[0, 1, 2, 3]], m, smooth=False, uv=[(0, 0), (1, 0), (1, 1), (0, 1)], parent=parent)
    if not lit:
        o.visible_shadow = False
    return o


def ground(color='#2c3a14', far=30, wide=120, **kw):
    """far = איפה הקרקע נגמרת. מאחוריה צריך לעמוד משהו (גבעות, עצים, קיר), אחרת רואים את הקצה."""
    return mesh('ground', [(-wide, -40, 0), (wide, -40, 0), (wide, far, 0), (-wide, far, 0)], [[0, 1, 2, 3]],
                material('ground', color, rough=1.0, **kw), smooth=False)


# ------------------------------------------------------------------ טבע
class Grass:
    """דשא חי: כל גבעול מתכופף ברוח, וגם מתרחק ממה שנוחת עליו (push = [(x, y, רדיוס, עוצמה)])."""

    def __init__(self, n=90000, area=(-7, 7, -5, 9), height=(0.14, 0.42), width=0.011, seed=1, colors=('#235a16', '#74b02f', '#dbe07a')):
        r = rng(seed)
        self.n = n
        self.p = np.c_[r.uniform(area[0], area[1], n), r.uniform(area[2], area[3], n)]
        clump = np.sin(self.p[:, 0] * 1.7 + np.sin(self.p[:, 1] * 1.3) * 1.2) * 0.5 + 0.5
        self.h = (height[0] + (height[1] - height[0]) * r.beta(2, 2.4, n)) * (0.75 + 0.5 * clump)
        a, b = r.uniform(0, 2 * np.pi, n), r.uniform(0, 2 * np.pi, n)
        self.d = np.c_[np.cos(a), np.sin(a)] * (width * r.uniform(0.7, 1.3, n) * (0.6 + 0.9 * self.h / height[1]))[:, None]
        self.lean = np.c_[np.cos(b), np.sin(b)] * r.uniform(0.05, 0.55, n)[:, None]
        self.phase = r.uniform(0, 6.28, n)
        self.levels = (0, 0.38, 0.72, 1.0)
        i = np.arange(n)[:, None] * 7
        quads, tips = np.concatenate([i + [0, 1, 3, 2], i + [2, 3, 5, 4]]), i + [4, 5, 6]
        c, q = [np.array(lin(x)) for x in colors], r.uniform(-0.18, 0.18, (n, 1))
        shade = lambda f: np.where(f < 0.5, c[0] + (c[1] - c[0]) * (f * 2), c[1] + (c[2] - c[1]) * ((f - 0.5) * 2))
        col = np.stack([shade(np.full((n, 1), 0.02))] * 2 + [shade(0.36 + q)] * 2 + [shade(0.62 + q)] * 2 + [shade(0.86 + q)], 1).reshape(-1, 3)
        d = bpy.data.meshes.new('grass')
        V = self._shape(0.0, ())
        loops = np.concatenate([quads.ravel(), tips.ravel()]).astype(np.int32)
        starts = np.concatenate([np.arange(len(quads)) * 4, len(quads) * 4 + np.arange(n) * 3]).astype(np.int32)
        d.vertices.add(len(V)); d.vertices.foreach_set('co', V.ravel())
        d.loops.add(len(loops)); d.loops.foreach_set('vertex_index', loops)
        d.polygons.add(len(starts)); d.polygons.foreach_set('loop_start', starts)
        d.update(calc_edges=True)
        d.polygons.foreach_set('use_smooth', np.ones(len(starts), bool))
        d.color_attributes.new('col', 'FLOAT_COLOR', 'POINT').data.foreach_set('color', np.c_[col, np.ones(len(col))].astype(np.float32).ravel())
        d.materials.append(material('grass', rough=0.45, through=0.45, by_vertex=True))
        self.obj = link(bpy.data.objects.new('grass', d))

    def _shape(self, t, push):
        x, y = self.p.T
        g = gust(x, t)
        wind = np.c_[0.10 * np.sin(t * 2.1 + x * 1.1 + self.phase * 0.25) - 0.75 * g, 0.09 * np.sin(t * 1.7 + y * 1.3 + self.phase * 0.3)]
        L, h = self.lean + wind, self.h.copy()
        for px, py, radius, power in push:
            v = self.p - [px, py]
            e = np.sqrt((v ** 2).sum(1)) + 1e-4
            k = np.clip(1 - e / radius, 0, 1) ** 1.3 * power
            L = L * (1 - k[:, None] * 0.6) + v / e[:, None] * k[:, None] * 1.5
            h *= 1 - 0.55 * k
        m = np.sqrt((L ** 2).sum(1))
        L, m = L / np.maximum(1, m / 1.15)[:, None], np.minimum(m, 1.15)
        V = np.empty((self.n, 7, 3), np.float32)
        for j, f in enumerate(self.levels):
            c, z = self.p + L * (h * f ** 1.8)[:, None], h * (f - 0.30 * m * m * f * f)
            if j < 3:
                w = self.d * (1 - f * 0.55)
                V[:, 2 * j, :2], V[:, 2 * j + 1, :2] = c - w, c + w
                V[:, 2 * j, 2] = V[:, 2 * j + 1, 2] = z
            else:
                V[:, 6, :2], V[:, 6, 2] = c, z
        return V.reshape(-1, 3)

    def update(self, t, push=()):
        self.obj.data.vertices.foreach_set('co', self._shape(t, push).ravel())
        self.obj.data.update()


class Flowers:
    KINDS = (('#fdf6e6', '#f3b21b'), ('#f27a9b', '#f7d25a'), ('#7a6be0', '#f7d25a'), ('#ff8b3d', '#7a3a12'))

    def __init__(self, n, area, seed=7, kinds=KINDS, size=(0.07, 0.13), height=(0.3, 0.62), avoid=()):
        """avoid = [(x, y, רדיוס)] מקומות שנשארים פנויים, למשל איפה שעומד הגיבור."""
        r, self.all = rng(seed), []
        stem = material('stem', '#4f8a2c', through=0.3)
        while len(self.all) < n:
            x, y = r.uniform(area[0], area[1]), r.uniform(area[2], area[3])
            if any(math.hypot(x - a, y - b) < c for a, b, c in avoid):
                continue
            petal, heart = kinds[r.integers(len(kinds))]
            H, S, root = r.uniform(*height), r.uniform(*size), empty('flower')
            root.location = (x, y, 0)
            u = np.linspace(0, 1, 7)
            bend = r.uniform(-0.27, 0.27, 2)
            P = np.c_[bend[0] * u ** 2, bend[1] * u ** 2, H * u]
            tube('stem', P, 0.007, stem, n=6, parent=root)
            head = empty('head', root)
            head.location, head.rotation_euler = tuple(P[-1]), (r.uniform(0.3, 1.0), r.uniform(-0.4, 0.4), r.uniform(-0.5, 0.5))
            V, F, m = [], [], int(r.integers(7, 13))
            for z in range(m):
                an, k = 2 * np.pi * z / m + r.uniform(-0.08, 0.08), np.linspace(0, 1, 5)
                wide = np.sin(np.pi * (k * 0.86 + 0.10)) * 0.30 * (8 / m) ** 0.6
                rise = 0.22 * k - 0.30 * k ** 3 + r.uniform(-0.03, 0.03)
                d, b0 = np.array([np.cos(an), np.sin(an)]), len(V)
                side = np.array([-d[1], d[0]])
                for ki, wi, zi in zip(k, wide, rise):
                    V += [[*(d * (0.16 + ki) * S + side * wi * S * g), zi * S + (-0.03 * S if g == 0 else 0)] for g in (-1, 0, 1)]
                F += [[b0 + 3 * c + g, b0 + 3 * c + g + 1, b0 + 3 * c + g + 4, b0 + 3 * c + g + 3] for c in range(4) for g in (0, 1)]
            mesh('petals', V, F, cached('petal' + petal, lambda: material('petal', petal, rough=0.55, through=0.45)), parent=head)
            lathe('heart', [(0, 0.10 * S), (0.12 * S, 0.09 * S), (0.2 * S, 0.03 * S), (0.17 * S, -0.05 * S), (0, -0.06 * S)],
                  cached('heart' + heart, lambda: material('heart', heart, rough=0.9, bump=0.6, bump_scale=90)), n=14, parent=head, subdiv=0)
            self.all.append((root, r.uniform(0, 6.28)))

    def update(self, t, push=()):
        for root, ph in self.all:
            x, y = root.location[0], root.location[1]
            a, b = -0.42 * float(gust(x, t)) + 0.10 * math.sin(t * 2.1 + ph), 0.07 * math.sin(t * 1.6 + ph * 2)
            for px, py, radius, power in push:
                dx, dy = x - px, y - py
                q = math.hypot(dx, dy)
                k = clamp(1 - q / (radius * 1.6)) ** 1.3 * power
                a, b = a + dx / (q + 0.01) * k * 0.9, b - dy / (q + 0.01) * k * 0.9
            root.rotation_euler = (b, a, 0)


class Trees:
    """קיר יער רחוק. בפוקוס רדוד הוא נהיה רקע רך של ירוק וכתמי אור, והצמרות זזות ברוח."""

    def __init__(self, n=60000, x=(-20, 20), y=(9, 17), top=9.0, seed=4, trunks=14, colors=('#0f2f12', '#1f5220', '#3f7d28', '#94ab3a')):
        r = rng(seed)
        P = np.c_[r.uniform(*x, n), r.uniform(*y, n), r.uniform(-0.2, top, n)]
        f = np.sin(P[:, 0] * 0.55 + 1.3 * np.sin(P[:, 2] * 0.5 + seed)) * 0.5 + np.sin(P[:, 2] * 0.8 + P[:, 0] * 0.32 + 2 * seed) * 0.35
        crown = top * (0.62 + 0.24 * np.sin(P[:, 0] * 0.42 + seed) + 0.12 * np.sin(P[:, 0] * 1.13))
        P = P[((f > -0.34) | (P[:, 2] < 2.4)) & (P[:, 2] < crown)]
        m = len(P)
        s = r.uniform(0.10, 0.24, (m, 1))
        q = r.normal(size=(m, 3)); q /= np.linalg.norm(q, axis=1)[:, None]
        u = np.cross(q, r.normal(size=(m, 3))); u /= np.linalg.norm(u, axis=1)[:, None]
        w = np.cross(u, q)
        self.p, self.leaf = P, np.stack([-u * s, w * s * 0.6, u * s, -w * s * 0.6], 1).astype(np.float32)
        self.k, self.phase = (np.clip(P[:, 2], 0, 12) / 10.5) ** 1.3, r.uniform(0, 6.28, m)
        k = np.clip(r.normal(0, 0.55, m) + P[:, 2] / top * 2.3 + 0.35, 0, 2.999)
        i, A = k.astype(int), np.array([lin(c) for c in colors])
        e = (k - i)[:, None]
        col = np.repeat(A[i] * (1 - e) + A[np.minimum(i + 1, 3)] * e, 4, 0)
        bark = material('bark', '#3b2a1c', rough=0.95, vary=0.4, vary_scale=5)
        for _ in range(trunks):
            tr = r.uniform(0.12, 0.3)
            lathe('trunk', [(tr * 1.6, 0), (tr * 1.05, 0.6), (tr * 0.7, top * 0.55)], bark, n=10, subdiv=0).location = (r.uniform(*x), r.uniform(y[0] + 0.5, y[1]), 0)
        self.obj = mesh('leaves', (P[:, None] + self.leaf).reshape(-1, 3), np.arange(4 * m).reshape(-1, 4),
                        material('leaf', rough=0.5, through=0.55, by_vertex=True), smooth=False, col=col)

    def update(self, t):
        x, y, _ = self.p.T
        g = gust(x, t)
        c = self.p.copy()
        c[:, 0] += self.k * (-1.15 * g + 0.30 * np.sin(t * 1.25 + x * 0.5 + y * 0.7)) + 0.06 * np.sin(t * 5.2 + self.phase)
        c[:, 1] += self.k * 0.22 * np.sin(t * 1.6 + x * 0.8)
        self.obj.data.vertices.foreach_set('co', (c[:, None] + self.leaf).astype(np.float32).ravel())
        self.obj.data.update()


class Motes:
    """גרגרי אבק או גחליליות שמרחפים באור. מעט מאוד עבודה, והתמונה חיה."""

    def __init__(self, n=40, area=(-4, 4, -2, 4), high=(0.1, 2.8), color='#ffe9ae', glow=5.0, size=(0.006, 0.016), seed=5):
        r, self.all, m = rng(seed), [], material('mote', color, glow=glow)
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=1)
        first = bpy.context.object
        first.data.materials.append(m)
        for k in range(n):
            o = first if k == 0 else link(bpy.data.objects.new('mote', first.data))
            o.scale, o.visible_shadow = (r.uniform(*size),) * 3, False
            self.all.append((o, (r.uniform(area[0], area[1]), r.uniform(area[2], area[3]), r.uniform(*high)), r.uniform(0, 6.28, 3), r.uniform(0.3, 0.8)))

    def update(self, t):
        for o, p, f, v in self.all:
            o.location = (p[0] + 0.5 * math.sin(t * 0.5 * v + f[0]), p[1] + 0.3 * math.sin(t * 0.4 * v + f[1]), p[2] + 0.25 * math.sin(t * 0.7 * v + f[2]))


def cloud(seed=0, size=2.0, color='#ffffff', parent=None):
    """ענן שמנמן: כדורים שמתמזגים לגוף אחד רך."""
    r = rng(seed)
    V, F = [], []
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1)
    ball = bpy.context.object
    bv = np.array([v.co[:] for v in ball.data.vertices]); bf = np.array([p.vertices[:] for p in ball.data.polygons])
    bpy.data.objects.remove(ball)
    for k in range(11):
        u = (k - 5) / 5
        rad = size * (0.34 - 0.17 * abs(u) ** 1.5) * r.uniform(0.85, 1.2)
        F.append(bf + len(V) * len(bv))
        V.append(bv * rad + [u * size * 0.95, r.uniform(-0.12, 0.12) * size, rad * r.uniform(0.35, 0.95)])
    o = mesh('cloud', np.concatenate(V), np.concatenate(F), cached('cloud' + color, lambda: material('cloud', color, rough=1.0, through=0.35, glow=0.12)), parent=parent)
    q = o.modifiers.new('r', 'REMESH')
    q.mode, q.voxel_size, q.use_smooth_shade = 'VOXEL', size * 0.035, True
    s = o.modifiers.new('s', 'SMOOTH')
    s.factor, s.iterations = 0.8, 14
    return o


def hills(n=3, y=30.0, high=3.2, colors=('#8fbf5a', '#7fb27a', '#9cc4b4'), seed=3, width=70.0):
    """גבעות רחוקות, כל רכס רחוק ובהיר יותר. נותן עומק לשמיים."""
    r = rng(seed)
    for k in range(n):
        X, D = np.meshgrid(np.linspace(-width, width, 120), np.linspace(0, 1, 14))
        ph = r.uniform(0, 6.28, 3)
        top = high * (1 + 0.45 * k) * (0.55 + 0.25 * np.sin(X * 0.09 + ph[0]) + 0.14 * np.sin(X * 0.21 + ph[1]) + 0.05 * np.sin(X * 0.5 + ph[2]))
        V = np.stack([X, y + 14 * k + D * 9, top * np.sin(D * np.pi / 2) - 0.3], -1).reshape(-1, 3)
        i, j = np.meshgrid(np.arange(13), np.arange(119), indexing='ij')
        a = i * 120 + j
        mesh('hill', V, np.stack([a, a + 1, a + 121, a + 120], -1).reshape(-1, 4), material('hill', colors[k % len(colors)], rough=1.0, vary=0.12, vary_scale=0.6))


# ------------------------------------------------------------------ מילים בעברית
HEBREW = re.compile('[\u0590-\u05FF]')
LTR_RUN = re.compile(r"[A-Za-z0-9]+(?:[.,:/'%+-][A-Za-z0-9]+)*%?")
MIRROR = str.maketrans('()[]{}<>', ')(][}{><')


def advances(ttf):
    """רוחב כל אות מתוך קובץ הגופן (TTF). Blender לא מסדר עברית מימין לשמאל, אז אנחנו מסדרים."""
    d = open(ttf, 'rb').read()
    n = struct.unpack('>H', d[4:6])[0]
    T = {d[12 + 16 * i:16 + 16 * i].decode('latin1'): struct.unpack('>I', d[20 + 16 * i:24 + 16 * i])[0] for i in range(n)}
    em = struct.unpack('>H', d[T['head'] + 18:T['head'] + 20])[0]
    nh = struct.unpack('>H', d[T['hhea'] + 34:T['hhea'] + 36])[0]
    c, m = T['cmap'], {}
    for i in range(struct.unpack('>H', d[c + 2:c + 4])[0]):
        o = c + struct.unpack('>I', d[c + 8 + 8 * i:c + 12 + 8 * i])[0]
        if struct.unpack('>H', d[o:o + 2])[0] != 4:
            continue
        s = struct.unpack('>H', d[o + 6:o + 8])[0] // 2
        read = lambda k, f='>%dH': struct.unpack(f % s, d[o + k:o + k + 2 * s])
        E, S, D, Q, q0 = read(14), read(16 + 2 * s), read(16 + 4 * s, '>%dh'), read(16 + 6 * s), o + 16 + 6 * s
        for j in range(s):
            for ch in range(S[j], E[j] + 1):
                if ch == 65535:
                    continue
                if Q[j] == 0:
                    g = (ch + D[j]) & 65535
                else:
                    a = q0 + 2 * j + Q[j] + 2 * (ch - S[j])
                    g = struct.unpack('>H', d[a:a + 2])[0]
                    g = (g + D[j]) & 65535 if g else 0
                if g:
                    m[ch] = g
    h = T['hmtx']
    return {chr(k): struct.unpack('>H', d[h + 4 * min(v, nh - 1):h + 4 * min(v, nh - 1) + 2])[0] / em for k, v in m.items()}


def placing_order(word):
    """האותיות בסדר ההנחה מימין לשמאל. מספרים ולועזית בתוך מילה נשארים קריאים משמאל לימין."""
    word = ''.join(ch for ch in unicodedata.normalize('NFD', word) if not unicodedata.combining(ch))   # בלי ניקוד: הגופן לא ממקם אותו נכון
    out, i = [], 0
    for m in LTR_RUN.finditer(word):
        out += word[i:m.start()].translate(MIRROR)
        out += reversed(m.group())
        i = m.end()
    return out + list(word[i:].translate(MIRROR))


def _glyph_shape(ch, font, depth):
    """אות בגודל 1 בשתי שכבות: חזית, ומאחוריה מתאר עבה יותר, כמו מדבקה. כך היא נקראת על כל רקע."""
    def one(extrude, bevel, offset, dz, wire=False):
        cu = bpy.data.curves.new('g', 'FONT')
        cu.font, cu.body, cu.size, cu.align_x = font, ch, 1.0, 'CENTER'
        cu.extrude, cu.bevel_depth, cu.bevel_resolution, cu.resolution_u, cu.offset = extrude, bevel, 2, 5, offset
        if wire:
            cu.fill_mode = 'NONE'
        o = bpy.data.objects.new('g', cu)
        me = o.to_mesh()
        V = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get('co', V)
        F = [tuple(p.vertices) for p in (me.edges if wire else me.polygons)]
        o.to_mesh_clear()
        bpy.data.objects.remove(o); bpy.data.curves.remove(cu)
        return V.reshape(-1, 3) + [0, 0, dz], F

    def near(V, far):
        """Blender מוציא לפעמים קוץ ארוך מפינה חדה. נקודה שהתרחקה מקו המתאר של האות חוזרת אליו."""
        a, b = line[pairs[:, 0]], line[pairs[:, 1]]
        d, q = b - a, V[:, None, :2] - a
        k = np.clip((q * d).sum(2) / np.maximum((d * d).sum(1), 1e-12), 0, 1)
        gap = q - k[..., None] * d
        r = np.linalg.norm(gap, axis=2)
        best = r.argmin(1)
        i = np.arange(len(V))
        r, gap = r[i, best], gap[i, best]
        out = r > far
        V[out, :2] -= gap[out] * (1 - far / r[out])[:, None]
        return V
    line, pairs = one(0, 0, 0, 0, wire=True)
    line, pairs = line[:, :2], np.array(pairs).reshape(-1, 2)
    V1, F1 = one(depth, 0.028, 0.0, depth + 0.015)
    V2, F2 = one(depth, 0.035, 0.030, -depth + 0.015)
    if len(pairs):
        V1, V2 = near(V1, 0.029), near(V2, 0.067)
    if not len(V1):
        raise ValueError(f'האות {ch!r} לא נמצאת בגופן')
    return np.r_[V1, V2], F1 + [tuple(i + len(V1) for i in f) for f in F2], len(F1)


class Words:
    """שורה מהשיר, אות אות, שקופצת לתמונה ברגע שהיא מושרת.

    rows = [[(מילה, זמן, צבע או None), ...], ...]   שורות על המסך.
    screen=(x, y)  צמוד למצלמה. x ו־y מ־1- עד 1, (0,0) במרכז. size = גובה האות ביחס לגובה המסך.
    world=(x, y, z), yaw  עומד בתוך העולם. size ביחידות של העולם.
    out = מתי האותיות עפות. None = נשארות.
    """

    def __init__(self, rows, screen=None, world=None, yaw=0.0, size=0.13, out=None, color='#fff4dc', rim='#1d3a1a',
                 font=None, depth=0.06, leading=1.2, max_width=None, style='pop', glow=0.30):
        font_path = str(font or HERE / 'fonts' / 'Fredoka-600.ttf')
        adv = cached(('adv', font_path), lambda: advances(font_path))
        face = cached(('font', font_path), lambda: bpy.data.fonts.load(font_path))
        self.screen, self.world, self.yaw, self.out, self.style = screen, world, yaw, out, style
        self.size, self.root, self.letters, self.shown = size, empty('words'), [], None
        space, laid = adv.get(' ', 0.25) * 1.1, []
        for row in rows:
            ltr = not any(HEBREW.search(w[0]) for w in row)                     # שורה כולה בלועזית: סדר המילים מתהפך
            laid.append([(placing_order(w[0]), w[1], w[2] if len(w) > 2 and w[2] else color) for w in (row[::-1] if ltr else row)])
        missing = {ch for r in laid for w in r for ch in w[0] if ch not in adv}
        if missing:
            raise ValueError(f'התווים האלה חסרים בגופן: {sorted(missing)}. להחליף גופן או תו.')
        widths = [sum(sum(adv[c] for c in w[0]) for w in r) + space * (len(r) - 1) for r in laid]
        self.fit = min(1.0, (max_width or (1.62 * 16 / 9 / 2 * 2 if screen is not None else 1e9)) / (max(widths) * size * (2 if screen is not None else 1)))
        n = 0
        for ri, r in enumerate(laid):
            x = widths[ri] / 2
            for w, tw, c in r:
                for q, ch in enumerate(w):
                    x -= adv[ch]
                    o = link(bpy.data.objects.new('letter', self._mesh(ch, c, rim, face, depth, glow)), self.root)
                    o.hide_render = o.hide_viewport = True
                    self.letters.append((o, x + adv[ch] / 2, -ri * leading, tw + q * 0.03, n))
                    n += 1
                x -= space
        self.first = min(l[3] for l in self.letters)
        self.rows = len(laid)
        self.leading = leading

    @staticmethod
    def _mesh(ch, color, rim, face, depth, glow):
        def make():
            V, F, front = cached(('shape', ch, face.name, depth), lambda: _glyph_shape(ch, face, depth))
            me = bpy.data.meshes.new('letter')
            me.from_pydata(V.tolist(), [], F)
            idx = np.ones(len(F), np.int32)
            idx[:front] = 0
            me.polygons.foreach_set('material_index', idx)
            me.materials.append(cached(('ink', color, glow), lambda: material('ink', color, rough=0.32, coat=0.35, glow=glow)))
            me.materials.append(cached(('rim', rim), lambda: material('rim', rim, rough=0.45, coat=0.2)))
            me.update()
            return me
        return cached(('letter', ch, color, rim, face.name, depth, glow), make)

    def update(self, t, cam=None):
        life = 0.55 + 0.012 * len(self.letters)
        active = self.first - 0.3 < t < (self.out + life if self.out is not None else 1e9)
        if not active:
            if self.shown is not False:
                for l in self.letters:
                    l[0].hide_render = l[0].hide_viewport = True
                self.shown = False
            return
        self.shown = True
        if self.screen is not None:                                                # יושב על מישור הפוקוס, ולכן תמיד חד
            c, d = cam.data, cam.data.dof.focus_distance * 0.97
            half_w = d * c.sensor_width / 2 / c.lens
            half_h = half_w * bpy.context.scene.render.resolution_y / bpy.context.scene.render.resolution_x
            k = 2 * half_h * self.size * self.fit
            self.root.matrix_world = cam.matrix_world @ Matrix.Translation((self.screen[0] * half_w, self.screen[1] * half_h, -d)) @ Matrix.Scale(k, 4)
        else:
            self.root.matrix_world = Matrix.Translation(self.world) @ Matrix.Rotation(self.yaw, 4, 'Z') @ Matrix.Rotation(math.pi / 2, 4, 'X') @ Matrix.Scale(self.size * self.fit, 4)
        for o, x, y, tw, k in self.letters:
            q = t - tw + 0.09
            u = (t - self.out - k * 0.010) / 0.5 if self.out is not None else -1
            o.hide_render = o.hide_viewport = not (q > 0 and u < 1)
            if o.hide_render:
                continue
            if self.style == 'pop':                                                # קופצת מלמטה, נמעכת ומתייצבת
                up = (1 - min(1, q / 0.20)) ** 2 * -1.4 + (0.20 * math.exp(-6 * q) * math.sin(q * 13) if q > 0.12 else 0)
                g = min(1.0, q * 8) * (1 + 0.22 * math.exp(-8 * q) * math.sin(q * 18))
                sx, rot = 1 + 0.22 * math.exp(-7 * q) * math.sin(q * 17), 0.30 * math.exp(-5 * q) * math.sin(q * 12 + k)
            else:                                                                  # 'soft': עולה לאט ונחה. לשירים שקטים
                up, g, sx, rot = -0.35 * math.exp(-5 * q), ramp(0, 0.35, q), 1.0, 0.0
            up += 0.03 * math.sin(t * 2.6 + k * 0.55)
            dx = 0.0
            if u > 0:                                                              # עפה ברוח
                dx, up, rot, g = -u * u * 1.6, up + 1.1 * u * u, rot + u * 1.4 * math.sin(k * 1.3), g * (1 - ramp(0, 1, u))
            g = max(g, 1e-3)
            o.scale = (sx * g, g / max(0.7, sx), g)
            o.rotation_euler = (0, 0.10 * math.sin(t * 1.7 + k * 0.4) if self.style == 'pop' else 0, rot)
            o.location = (x + dx, y + up, 0)


# ------------------------------------------------------------------ במה, אור ומצלמה
LOOKS = {
    'day':   dict(sun=(8.0, '#ffe2b0', 0.02, (-1.02, 0.62)), fill=(170, '#fff0d8'), sky=((0.0, (1.6, 1.15, 0.55)), (0.14, (1.0, 0.95, 0.70)), (0.55, (0.30, 0.52, 0.85))), sky_power=0.75, ev=0.30),
    'dusk':  dict(sun=(5.0, '#ff9a55', 0.03, (-1.32, 0.75)), fill=(150, '#ffd9c0'), sky=((0.0, (1.5, 0.55, 0.25)), (0.12, (1.1, 0.55, 0.42)), (0.60, (0.14, 0.16, 0.42))), sky_power=0.70, ev=0.35),
    'night': dict(sun=(1.1, '#a9c4ff', 0.03, (-0.85, -0.70)), fill=(26, '#ffc98a'), sky=((0.0, (0.05, 0.08, 0.17)), (0.20, (0.03, 0.05, 0.12)), (0.70, (0.008, 0.014, 0.045))), sky_power=0.90, ev=0.85),
}


def pick_device(want='auto'):
    """בוחר על מה Cycles רץ. want: auto, CPU, או סוג (OPTIX, CUDA, HIP, METAL, ONEAPI).
    כרטיס נפרד עובד לבד, וגם מנקה את הרעש: בלי זה כל תמונה מחכה למעבד. גרפיקה מובנית עובדת יחד עם המעבד, כי לבד היא איטית ממנו."""
    prefs, cycles = bpy.context.preferences.addons['cycles'].preferences, bpy.context.scene.cycles
    options = []
    for kind in ('OPTIX', 'CUDA', 'HIP', 'METAL', 'ONEAPI') if want == 'auto' else (want,) if want != 'CPU' else ():
        try:
            prefs.compute_device_type = kind
            prefs.refresh_devices()
        except TypeError:
            continue
        names = [d.name for d in prefs.devices if d.type == kind]
        options += [(kind, n) for n in names]
    options.sort(key=lambda o: built_in(o[1]))                                     # כרטיס נפרד קודם. הסדר בתוך כל קבוצה נשמר
    if not options:
        cycles.device = 'CPU'
        return 'CPU'
    kind, name = options[0]
    weak = built_in(name)
    prefs.compute_device_type = kind
    prefs.refresh_devices()
    for d in prefs.devices:
        d.use = (d.type == kind and built_in(d.name) == weak) or (d.type == 'CPU' and weak)
    cycles.device, cycles.denoising_use_gpu = 'GPU', not weak
    return f'{kind}: {name}' + (' + CPU' if weak else '')


def built_in(name):
    """גרפיקה מובנית של Intel או AMD, להבדיל מכרטיס נפרד. במק הכרטיס המובנה חזק, ולא נספר כאן."""
    return bool(re.search(r'Intel|Radeon\(TM\) Graphics|Radeon Graphics|Radeon \d{3}M', name)) and not re.search(r'Arc.*\b[AB]\d{2,3}', name)


def stage(look='day', engine='EEVEE', width=1920, height=1080, samples=16, device='auto', **change):
    """במה ריקה עם אור, שמיים ומצלמה. look: day / dusk / night, או מילון. change דורס ערכים מתוך LOOKS."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _CACHE.clear()
    s, k = bpy.context.scene, {**(LOOKS[look] if isinstance(look, str) else look), **change}
    s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage = width, height, 100
    s.render.use_persistent_data = True
    if engine.upper() == 'CYCLES':
        s.render.engine = 'CYCLES'
        c = s.cycles
        print('@@ device', pick_device(device), flush=True)
        c.samples, c.use_denoising, c.denoiser, c.use_adaptive_sampling, c.adaptive_threshold = samples, True, 'OPENIMAGEDENOISE', True, 0.03
        c.max_bounces, c.diffuse_bounces, c.glossy_bounces, c.transmission_bounces = 6, 3, 2, 6
        c.caustics_reflective = c.caustics_refractive = False
        c.sample_clamp_indirect = 4.0
    else:
        s.render.engine = 'BLENDER_EEVEE'
        s.eevee.taa_render_samples = samples
        for a, v in (('use_raytracing', True), ('use_shadows', True), ('shadow_ray_count', 1), ('shadow_step_count', 4), ('use_fast_gi', True), ('fast_gi_distance', 2.0)):
            try:
                setattr(s.eevee, a, v)
            except AttributeError as e:
                print('@@ setting', a, e, flush=True)
    s.view_settings.view_transform, s.view_settings.exposure = 'Khronos PBR Neutral', k['ev']
    w = bpy.data.worlds.new('sky')
    s.world, w.use_nodes = w, True
    T = w.node_tree
    g, x, r = T.nodes.new('ShaderNodeTexCoord'), T.nodes.new('ShaderNodeSeparateXYZ'), T.nodes.new('ShaderNodeValToRGB')
    stops = r.color_ramp.elements
    while len(stops) < len(k['sky']):
        stops.new(0.5)
    for e, (pos, col) in zip(stops, k['sky']):
        e.position, e.color = pos, (*col, 1)
    T.links.new(g.outputs['Generated'], x.inputs[0]); T.links.new(x.outputs[2], r.inputs[0]); T.links.new(r.outputs[0], T.nodes['Background'].inputs[0])
    T.nodes['Background'].inputs[1].default_value = k['sky_power']
    energy, color, soft, (pitch, turn) = k['sun']
    L = bpy.data.lights.new('sun', 'SUN')
    L.energy, L.angle, L.color = energy, soft, lin(color)
    link(bpy.data.objects.new('sun', L)).rotation_euler = (pitch, 0, turn)          # מאחור: אור נגדי הוא מה שנותן זוהר בקצוות
    A = bpy.data.lights.new('fill', 'AREA')
    A.energy, A.size, A.color = k['fill'][0], 5, lin(k['fill'][1])
    a = link(bpy.data.objects.new('fill', A))
    a.location, a.rotation_euler = (-2.2, -6.5, 4.6), (0.95, 0, -0.33)
    c = bpy.data.cameras.new('camera')
    c.sensor_width, c.dof.use_dof = 36, True
    cam = link(bpy.data.objects.new('camera', c))
    cam.rotation_mode, s.camera = 'QUATERNION', cam
    return s, cam


def lamp(pos, power=40, color='#ffc27a', size=0.25):
    """נורה בתוך התמונה: מנורת לילה, נר, מסך. מקור אור שרואים אותו עושה חצי מהעבודה."""
    L = bpy.data.lights.new('lamp', 'POINT')
    L.energy, L.color, L.shadow_soft_size = power, lin(color), size
    o = link(bpy.data.objects.new('lamp', L))
    o.location = pos
    return o


def aim(cam, pos, look, lens=34, focus=None, fstop=0.20, roll=0.0):
    """focus = נקודה בעולם שחייבת להיות חדה, או מרחק. ברירת מחדל: לאן שמסתכלים."""
    p, q = Vector(pos), Vector(look)
    f = (Vector(focus) - p).length if hasattr(focus, '__len__') else (focus or (q - p).length)
    rot = (q - p).to_track_quat('-Z', 'Y')
    if roll:
        rot = rot @ Matrix.Rotation(roll, 3, 'Z').to_quaternion()
    cam.location, cam.rotation_quaternion = p, rot
    cam.data.lens, cam.data.dof.focus_distance, cam.data.dof.aperture_fstop = lens, f, fstop
    cam.matrix_world = Matrix.LocRotScale(p, rot, None)


class Song:
    """הזמנים של השיר מתוך times.json: {"lines":[{"text","start","end","words"?}]}."""

    def __init__(self, file):
        self.lines = json.loads(Path(file).read_text(encoding='utf-8-sig'))['lines'] if Path(file).exists() else []
        for l in self.lines:
            if not l.get('words'):                                                 # אין זמן לכל מילה: מחלקים לפי אורך המילים
                W = l['text'].split()
                n = np.cumsum([0] + [len(w) + 1.5 for w in W])
                span = (l['end'] - l['start']) * 0.92
                l['words'] = [{'w': w, 's': l['start'] + span * n[i] / n[-1], 'e': l['start'] + span * n[i + 1] / n[-1]} for i, w in enumerate(W)]

    def start(self, i): return self.lines[i]['start']
    def end(self, i): return self.lines[i]['end']
    def word(self, i, j): return self.lines[i]['words'][j]['s']

    def rows(self, i, split=None, color=None):
        """שורה i מוכנה ל־Words. split=[2,3] שובר לשתי שורות על המסך. color={מספר מילה: '#צבע'}."""
        W = [(w['w'], w['s'], (color or {}).get(j)) for j, w in enumerate(self.lines[i]['words'])]
        split = split or [len(W)]
        if sum(split) != len(W):
            raise ValueError(f'שורה {i}: split={split} אבל יש בה {len(W)} מילים')
        out, k = [], 0
        for n in split:
            out.append(W[k:k + n])
            k += n
        return out

    def until(self, i, gap=0.45, linger=0.6):
        """מתי השורה מתחילה לעוף: חצי שנייה לפני הבאה, כדי שלא יתנגשו, אבל לא לפני שסיימו לשיר אותה."""
        e = self.lines[i]['end']
        return min(e + linger, max(e - 0.10, self.lines[i + 1]['start'] - gap)) if i + 1 < len(self.lines) else e + linger
