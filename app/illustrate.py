"""Code-drawn explainer scenes (stick-figure style, 3Blue1Brown-like draw-on animation).

The LLM never draws. It writes a small scene spec; this module draws it, so text is always spelled right,
the mascot is the same in every scene and everything animates stroke by stroke.

Scene spec:
  {"headline": "STEERING BY THE STARS", "bg": "night", "color": "yellow",
   "elements": [{"type": "figure", "x": .5, "y": .8, "pose": "point", "face": "confused", "size": 1},
                {"type": "star", "x": .7, "y": .3, "label": "NORTH STAR"}, ...]}
x, y are 0-1 inside the picture area under the headline. Elements appear in list order.
Reel's scripts use LAYOUTS (templates with slots) so the model never places coordinates; see layout().
"""
import math
import random
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1080, 1920, 30
SS = 2                      # supersampling for smooth lines
INK = (24, 24, 24)
HEAD_TOP, PIC_TOP, PIC_BOTTOM = 150, 470, 1820   # headline band, picture area

BGS = {
    "white": ((250, 248, 243), None),
    "sky": ((120, 200, 236), (104, 178, 72)),       # sky + green ground
    "sand": ((214, 182, 128), None),
    "mustard": ((231, 182, 64), None),
    "night": ((22, 44, 102), (40, 90, 160)),        # night + sea
}
COLORS = {"red": (210, 30, 30), "black": INK, "yellow": (250, 214, 60), "blue": (25, 60, 150)}
FILL = {"yellow": (250, 214, 60), "blue": (70, 140, 220), "green": (90, 170, 70), "brown": (140, 90, 50),
        "paper": (238, 222, 180), "white": (255, 255, 255), "grey": (150, 150, 150), "red": (215, 40, 40)}


def font(size, bold=True):
    for name in (["bahnschrift.ttf"] if bold else []) + ["ariblk.ttf", "impact.ttf", "arial.ttf"]:
        try:
            f = ImageFont.truetype(f"C:/Windows/Fonts/{name}", size * SS)
            if name == "bahnschrift.ttf":
                f.set_variation_by_name("Bold SemiCondensed")
            return f
        except (OSError, ValueError):
            continue
    return ImageFont.load_default()


# ---------- hand-drawn strokes ----------
def wobble(pts, seed, amp=2.2):
    """Densify a polyline and add a smooth hand-drawn wobble."""
    rnd = random.Random(seed)
    out = []
    phase = [rnd.uniform(0, 6.3) for _ in range(4)]
    dist = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        seg = math.hypot(x2 - x1, y2 - y1)
        n = max(2, int(seg / 10))
        nx, ny = (-(y2 - y1) / seg, (x2 - x1) / seg) if seg else (0, 0)
        for i in range(n):
            t = i / n
            d = dist + seg * t
            off = amp * (math.sin(d / 37 + phase[0]) + 0.6 * math.sin(d / 13 + phase[1]))
            out.append((x1 + (x2 - x1) * t + nx * off, y1 + (y2 - y1) * t + ny * off))
        dist += seg
    out.append(pts[-1])
    return out


def length(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def cut(pts, upto):
    """First `upto` pixels of a polyline."""
    out, done = [pts[0]], 0.0
    for a, b in zip(pts, pts[1:]):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if done + seg >= upto:
            t = (upto - done) / seg if seg else 0
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            return out
        out.append(b)
        done += seg
    return out


def circle_pts(cx, cy, r, start=-90, sweep=360, n=48, ry=None):
    ry = ry or r
    return [(cx + r * math.cos(math.radians(start + sweep * i / n)),
             cy + ry * math.sin(math.radians(start + sweep * i / n))) for i in range(n + 1)]


class Shape:
    """One element = fills (drawn once its outline is half done) + strokes (drawn on) + texts (typed on)."""
    def __init__(self):
        self.fills, self.strokes, self.texts = [], [], []

    def stroke(self, pts, w=7, color=INK, seed=0, wob=True):
        self.strokes.append((wobble(pts, seed) if wob else pts, w, color))

    def fill(self, pts, color):
        self.fills.append((pts, color))

    def text(self, x, y, s, size, color=INK, anchor="mm", angle=0, box=None, flip=False):
        self.texts.append((x, y, s, size, color, anchor, angle, box, flip))

    # shorthands used by the icon library
    def poly(self, pts, fill=None, w=6, seed=0, color=INK):
        if fill:
            self.fill(pts, fill)
        self.stroke(list(pts) + [pts[0]], w, color=color, seed=seed)

    def circ(self, cx, cy, r, fill=None, w=6, seed=0, ry=None, color=INK):
        pts = circle_pts(cx, cy, r, ry=ry, n=max(16, int(r / 4)))
        if fill:
            self.fill(pts, fill)
        self.stroke(pts, w, color=color, seed=seed)

    def line(self, pts, w=6, seed=0, color=INK, wob=True):
        self.stroke(pts, w, color=color, seed=seed, wob=wob)

    def draw(self, d, img, t, T=0.0):
        total = sum(length(p) for p, _, _ in self.strokes) or 1
        if self.fills and (t >= 0.45 or not self.strokes):
            for pts, color in self.fills:
                d.polygon([(x * SS, y * SS) for x, y in pts], fill=color)
        budget = total * min(1, t / 0.8)
        for pts, w, color in self.strokes:
            if budget <= 0:
                break
            L = length(pts)
            part = pts if budget >= L else cut(pts, budget)
            budget -= L
            if len(part) > 1:
                sp = [(x * SS, y * SS) for x, y in part]
                d.line(sp, fill=color, width=w * SS, joint="curve")
                r = w * SS / 2
                for x, y in (sp[0], sp[-1]):
                    d.ellipse([x - r, y - r, x + r, y + r], fill=color)
        tt = max(0, (t - 0.35) / 0.65) if self.strokes else t
        for x, y, s, size, color, anchor, angle, box, flip in self.texts:
            shown = s[:max(0, math.ceil(len(s) * min(1, tt * 1.6)))]
            if shown:
                draw_text(img, x, y, shown, size, color, anchor, angle, box, full=s, flip=flip)


def draw_text(img, x, y, s, size, color, anchor, angle, box, full=None, flip=False):
    f = font(size)
    if not angle and not box:
        ImageDraw.Draw(img).text((x * SS, y * SS), s, font=f, fill=color, anchor=anchor)
        return
    ref = full or s
    l, t, r, b = f.getbbox(ref)
    pad = 14 * SS
    tile = Image.new("RGBA", (r - l + 2 * pad + 40 * SS, b - t + 2 * pad), (0, 0, 0, 0))
    td = ImageDraw.Draw(tile)
    tw, th = tile.size
    if box:   # yellow block arrow with the label inside
        k = 3 * SS
        poly = [(k, k), (tw - 40 * SS, k), (tw - k, th / 2), (tw - 40 * SS, th - k), (k, th - k)]
        if flip:
            poly = [(tw - px_, py_) for px_, py_ in poly]
        td.polygon(poly, fill=box, outline=INK, width=5 * SS)
    td.text((pad - l + (40 * SS if flip and box else 0), pad - t), s, font=f, fill=color)
    rot = tile.rotate(angle, expand=True, resample=Image.BICUBIC)
    img.paste(rot, (int(x * SS - rot.width / 2), int(y * SS - rot.height / 2)), rot)


# ---------- element library ----------
def px(e):
    """Element position in canvas pixels."""
    return e.get("x", .5) * W, PIC_TOP + e.get("y", .5) * (PIC_BOTTOM - PIC_TOP)


def el_figure(e, seed):
    s = Shape()
    x, y = px(e)
    u = 85 * e.get("size", 1)
    head = (x, y - 5.2 * u)
    s.fill(circle_pts(*head, u), FILL["white"])
    s.stroke(circle_pts(*head, u), 7, seed=seed)
    neck, hip, sh = (x, y - 4.2 * u), (x, y - 1.9 * u), (x, y - 3.7 * u)
    s.stroke([neck, hip], 9, seed=seed + 1)
    pose = e.get("pose", "stand")
    legs = {"walk": [(x - 1.1 * u, y), (x + 1.0 * u, y - .05 * u)]}.get(pose, [(x - .8 * u, y), (x + .8 * u, y)])
    for i, foot in enumerate(legs):
        s.stroke([hip, foot], 7, seed=seed + 2 + i)
    arms = {
        "stand": [[sh, (x - 1.1 * u, y - 2.2 * u)], [sh, (x + 1.1 * u, y - 2.2 * u)]],
        "point": [[sh, (x - 1.0 * u, y - 2.3 * u)], [sh, (x + 1.0 * u, y - 4.4 * u), (x + 1.8 * u, y - 5.6 * u)]],
        "think": [[sh, (x - 1.0 * u, y - 2.3 * u)], [sh, (x + 1.1 * u, y - 3.0 * u), (x + .55 * u, y - 4.45 * u)]],
        "cheer": [[sh, (x - 1.2 * u, y - 4.6 * u), (x - 1.6 * u, y - 5.8 * u)],
                  [sh, (x + 1.2 * u, y - 4.6 * u), (x + 1.6 * u, y - 5.8 * u)]],
        "shrug": [[sh, (x - 1.3 * u, y - 3.0 * u), (x - 1.8 * u, y - 4.0 * u)],
                  [sh, (x + 1.3 * u, y - 3.0 * u), (x + 1.8 * u, y - 4.0 * u)]],
        "hold": [[sh, (x - .9 * u, y - 2.9 * u), (x + .2 * u, y - 2.9 * u)],
                 [sh, (x + 1.0 * u, y - 3.0 * u), (x + 1.4 * u, y - 2.9 * u)]],
        "walk": [[sh, (x - 1.0 * u, y - 2.4 * u)], [sh, (x + 1.0 * u, y - 2.5 * u)]],
    }[pose if pose in ("stand", "point", "think", "cheer", "shrug", "hold", "walk") else "stand"]
    for i, a in enumerate(arms):
        s.stroke(a, 7, seed=seed + 5 + i)
    hx, hy = head
    face = e.get("face", "happy")
    eye_dy = -.12 * u
    s.eyes, s.blink = [], (seed % 7) * .37
    for dx in (-.35, .35):
        r = .17 * u if face == "surprised" else .11 * u
        s.fill(circle_pts(hx + dx * u, hy + eye_dy, r, n=16), INK)
        s.eyes.append((hx + dx * u, hy + eye_dy, r))
    mouth = {"happy": circle_pts(hx, hy + .1 * u, .42 * u, start=20, sweep=140, n=14),
             "surprised": circle_pts(hx, hy + .45 * u, .16 * u, n=14),
             "confused": [(hx - .35 * u, hy + .5 * u), (hx - .1 * u, hy + .4 * u), (hx + .12 * u, hy + .52 * u),
                          (hx + .35 * u, hy + .42 * u)],
             "worried": circle_pts(hx, hy + .75 * u, .35 * u, start=-150, sweep=120, n=12)}.get(face)
    if mouth:
        s.stroke(mouth, 5, seed=seed + 9, wob=False)
    hat = e.get("hat")
    if hat == "sailor":
        s.fill([(hx - .9 * u, hy - .6 * u), (hx + .9 * u, hy - .6 * u), (hx + .6 * u, hy - 1.15 * u),
                (hx - .6 * u, hy - 1.15 * u)], FILL["white"])
        s.stroke([(hx - .9 * u, hy - .6 * u), (hx + .9 * u, hy - .6 * u), (hx + .6 * u, hy - 1.15 * u),
                  (hx - .6 * u, hy - 1.15 * u), (hx - .9 * u, hy - .6 * u)], 6, seed=seed + 11)
    elif hat == "wizard":
        tip = [(hx - 1.0 * u, hy - .7 * u), (hx + .1 * u, hy - 2.6 * u), (hx + 1.0 * u, hy - .7 * u)]
        s.fill(tip, FILL["brown"])
        s.stroke(tip + [tip[0]], 6, seed=seed + 11)
    return s


def el_bubble(e, seed):
    s = Shape()
    x, y = px(e)
    txt = e.get("text", "?")
    size = e.get("text_size", 60)
    while size > 36 and font(size).getlength(txt) / SS > W * .62:
        size -= 4
    f = font(size)
    l, t, r, b = f.getbbox(txt)
    rx = e.get("rx") or max(120, (r - l) / SS / 2 + 55)
    ry = e.get("ry") or max(80, (b - t) / SS / 2 + 45)
    x = min(max(x, rx + 25), W - rx - 25)
    pts = circle_pts(x, y, rx, ry=ry, n=60)
    s.fill(pts, FILL["white"])
    s.stroke(pts, 6, seed=seed)
    tx, ty = e.get("tail", [-.6, 1])
    if e.get("kind", "thought") == "thought":
        for i, k in enumerate((1.25, 1.6)):
            cx, cy = x + tx * rx * k, y + ty * ry * k
            c = circle_pts(cx, cy, 22 - i * 8, n=20)
            s.fill(c, FILL["white"])
            s.stroke(c, 5, seed=seed + i + 1)
    else:
        bx, by = x + tx * rx * .5, y + ty * ry * .85
        tail = [(bx - 25, by), (x + tx * rx * 1.25, y + ty * ry * 1.5), (bx + 25, by)]
        s.fill(tail, FILL["white"])
        s.stroke(tail, 6, seed=seed + 3)
    s.text(x, y, txt, size)
    return s


# ---------- icon library: each draws into a box of half-size r centred on (x, y) ----------
def _pts(x, y, r, rel):
    return [(x + a * r, y + b * r) for a, b in rel]


def i_star(s, x, y, r, k):
    s.poly([(x + (r if i % 2 == 0 else r * .45) * math.cos(math.radians(-90 + 36 * i)),
             y + (r if i % 2 == 0 else r * .45) * math.sin(math.radians(-90 + 36 * i))) for i in range(10)],
           FILL["yellow"], 5, k)


def i_sun(s, x, y, r, k):
    for i in range(10):
        a = math.radians(i * 36)
        s.line([(x + .72 * r * math.cos(a), y + .72 * r * math.sin(a)), (x + r * math.cos(a), y + r * math.sin(a))],
               6, k + i, (220, 150, 20), wob=False)
    s.circ(x, y, .58 * r, (250, 196, 50), 5, k, color=(200, 140, 20))


def i_moon(s, x, y, r, k):
    (ox, oy, R1), (ix, iy, R2) = (x, y, .8 * r), (x + .42 * r, y - .12 * r, .68 * r)
    outer = [(ox + R1 * math.cos(math.radians(t)), oy + R1 * math.sin(math.radians(t))) for t in range(0, 360, 6)]
    outer = [q for q in outer if math.hypot(q[0] - ix, q[1] - iy) > R2]
    inner = [(ix + R2 * math.cos(math.radians(t)), iy + R2 * math.sin(math.radians(t))) for t in range(354, -1, -6)]
    inner = [q for q in inner if math.hypot(q[0] - ox, q[1] - oy) < R1]
    s.poly(outer + inner, (245, 235, 190), 5, k)


def i_globe(s, x, y, r, k):
    s.circ(x, y, r, FILL["blue"], 7, k)
    rnd = random.Random(k)
    for cx, cy, cr in ((-.35, -.3, .3), (.3, -.1, .35), (-.15, .4, .25), (.45, .45, .15)):
        blob = [(x + cx * r + cr * r * (1 + .25 * rnd.uniform(-1, 1)) * math.cos(a),
                 y + cy * r + cr * r * (1 + .25 * rnd.uniform(-1, 1)) * math.sin(a))
                for a in [i * 2 * math.pi / 14 for i in range(14)]]
        s.fill(blob, FILL["green"])


def i_map(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-1, -.7), (1, -.7), (1, .7), (-1, .7)]), FILL["paper"], 6, k)
    s.line(_pts(x, y, r, [(-.75, .45), (-.3, 0), (.15, .2), (.6, -.35)]), 5, k + 1, (160, 60, 40))
    s.text(x + .65 * r, y - .38 * r, "X", int(r * .35), color=(200, 30, 30))


def i_boat(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-1, .2), (1, .2), (.7, .65), (-.7, .65)]), FILL["brown"], 6, k)
    s.line(_pts(x, y, r, [(0, .2), (0, -.9)]), 6, k + 1)
    s.poly(_pts(x, y, r, [(.05, -.85), (.75, .05), (.05, .05)]), FILL["white"], 5, k + 2)


def i_mountain(s, x, y, r, k):
    for i, (dx, hh) in enumerate(((-.45, .9), (.35, 1.3))):
        peak = _pts(x, y, r, [(dx - .6, .7), (dx, .7 - hh), (dx + .6, .7)])
        s.poly(peak, (130, 100, 80), 6, k + i)
        s.fill(_pts(x, y, r, [(dx - .18, .7 - hh * .72), (dx, .7 - hh), (dx + .18, .7 - hh * .72)]), FILL["white"])


def i_tree(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.12, .95), (-.12, .2), (.12, .2), (.12, .95)]), FILL["brown"], 5, k)
    s.circ(x, y - .25 * r, .6 * r, FILL["green"], 6, k + 1)


def i_house(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.7, -.05), (.7, -.05), (.7, .8), (-.7, .8)]), (235, 215, 170), 6, k)
    s.poly(_pts(x, y, r, [(-.9, 0), (0, -.8), (.9, 0)]), FILL["red"], 6, k + 1)
    s.poly(_pts(x, y, r, [(-.15, .8), (-.15, .35), (.15, .35), (.15, .8)]), FILL["brown"], 5, k + 2)


def i_pyramid(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-1, .75), (0, -.8), (1, .75)]), (222, 190, 120), 6, k)
    for i in range(1, 4):
        s.line(_pts(x, y, r, [(-1 + i * .25, .75 - i * .39), (1 - i * .25, .75 - i * .39)]), 3, k + i)


def i_column(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.35, -.7), (.35, -.7), (.35, .8), (-.35, .8)]), FILL["white"], 6, k)
    s.poly(_pts(x, y, r, [(-.55, -.9), (.55, -.9), (.55, -.7), (-.55, -.7)]), FILL["white"], 5, k + 1)
    s.poly(_pts(x, y, r, [(-.55, .8), (.55, .8), (.55, 1), (-.55, 1)]), FILL["white"], 5, k + 2)
    for dx in (-.12, .12):
        s.line(_pts(x, y, r, [(dx, -.6), (dx, .7)]), 3, k + 3)


def i_book(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(0, -.55), (-.95, -.7), (-.95, .6), (0, .75)]), FILL["white"], 6, k)
    s.poly(_pts(x, y, r, [(0, -.55), (.95, -.7), (.95, .6), (0, .75)]), FILL["white"], 6, k + 1)
    for i in range(3):
        s.line(_pts(x, y, r, [(-.75, -.35 + i * .3), (-.2, -.28 + i * .3)]), 3, k + 2 + i)


def i_scroll(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.65, -.8), (.65, -.8), (.65, .8), (-.65, .8)]), FILL["paper"], 6, k)
    s.circ(x, y - .82 * r, .12 * r, FILL["paper"], 5, k + 1, ry=.12 * r)
    for i in range(4):
        s.line(_pts(x, y, r, [(-.45, -.45 + i * .3), (.45, -.45 + i * .3)]), 3, k + 2 + i)


def i_lightbulb(s, x, y, r, k):
    s.circ(x, y - .2 * r, .6 * r, FILL["yellow"], 6, k)
    s.poly(_pts(x, y, r, [(-.25, .4), (.25, .4), (.25, .75), (-.25, .75)]), FILL["grey"], 5, k + 1)
    for a in (-60, -30, 0, 30, 60):
        t = math.radians(a - 90)
        s.line([(x + .75 * r * math.cos(t), y - .2 * r + .75 * r * math.sin(t)),
                (x + .95 * r * math.cos(t), y - .2 * r + .95 * r * math.sin(t))], 5, k + 2, wob=False)


def i_clock(s, x, y, r, k):
    s.circ(x, y, .9 * r, FILL["white"], 7, k)
    s.line([(x, y), (x, y - .6 * r)], 7, k + 1)
    s.line([(x, y), (x + .4 * r, y + .15 * r)], 7, k + 2)


def i_hourglass(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.55, -.85), (.55, -.85), (0, 0), (.55, .85), (-.55, .85), (0, 0)]), (240, 225, 180), 6, k)
    s.fill(_pts(x, y, r, [(-.35, .75), (.35, .75), (0, .3)]), (220, 170, 70))


def i_coin(s, x, y, r, k):
    s.circ(x, y, .8 * r, (245, 190, 40), 7, k)
    s.text(x, y, "$", int(r * .9), color=(150, 100, 10))


def i_money(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.7, -.2), (.7, -.2), (.85, .8), (-.85, .8)]), (200, 170, 100), 6, k)
    s.poly(_pts(x, y, r, [(-.3, -.2), (-.45, -.65), (.45, -.65), (.3, -.2)]), (200, 170, 100), 5, k + 1)
    s.text(x, y + .32 * r, "$", int(r * .75), color=(90, 60, 10))


def i_brain(s, x, y, r, k):
    s.circ(x, y, .85 * r, (245, 170, 190), 6, k, ry=.65 * r)
    s.line([(x, y - .65 * r), (x, y + .65 * r)], 4, k + 1)
    for dx, dy in ((-.45, -.2), (.45, -.2), (-.4, .25), (.4, .25)):
        s.line(circle_pts(x + dx * r, y + dy * r, .2 * r, start=180, sweep=180, n=8), 4, k + 2)


def i_heart(s, x, y, r, k):
    pts = [(x + .85 * r * (16 * math.sin(t) ** 3) / 16,
            y - .85 * r * (13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)) / 16)
           for t in [i * 2 * math.pi / 40 for i in range(40)]]
    s.poly(pts, FILL["red"], 6, k)


def i_eye(s, x, y, r, k):
    top = circle_pts(x, y + .55 * r, 1.05 * r, start=-150, sweep=120, n=20)
    bot = circle_pts(x, y - .55 * r, 1.05 * r, start=30, sweep=120, n=20)
    s.poly(top + bot, FILL["white"], 6, k)
    s.circ(x, y, .32 * r, FILL["blue"], 5, k + 1)
    s.fill(circle_pts(x, y, .14 * r, n=12), INK)


def i_magnifier(s, x, y, r, k):
    s.circ(x - .15 * r, y - .15 * r, .55 * r, (210, 235, 250), 8, k)
    s.line([(x + .25 * r, y + .25 * r), (x + .85 * r, y + .85 * r)], 14, k + 1, FILL["brown"])


def i_rocket(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(0, -1), (.3, -.5), (.3, .5), (-.3, .5), (-.3, -.5)]), FILL["white"], 6, k)
    s.poly(_pts(x, y, r, [(-.3, .15), (-.6, .65), (-.3, .5)]), FILL["red"], 5, k + 1)
    s.poly(_pts(x, y, r, [(.3, .15), (.6, .65), (.3, .5)]), FILL["red"], 5, k + 2)
    s.poly(_pts(x, y, r, [(-.18, .5), (0, .95), (.18, .5)]), (250, 150, 40), 4, k + 3)
    s.circ(x, y - .25 * r, .13 * r, FILL["blue"], 4, k + 4)


def i_planet(s, x, y, r, k):
    s.circ(x, y, .55 * r, (230, 170, 90), 6, k)
    s.line(circle_pts(x, y, r, ry=.25 * r, start=160, sweep=-320, n=30), 6, k + 1)


def i_satellite(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.25, -.25), (.25, -.25), (.25, .25), (-.25, .25)]), FILL["grey"], 6, k)
    s.poly(_pts(x, y, r, [(-1, -.18), (-.4, -.18), (-.4, .18), (-1, .18)]), FILL["blue"], 5, k + 1)
    s.poly(_pts(x, y, r, [(.4, -.18), (1, -.18), (1, .18), (.4, .18)]), FILL["blue"], 5, k + 2)
    s.line(_pts(x, y, r, [(0, -.25), (0, -.6)]), 5, k + 3)


def i_plane(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-1, 0), (-.8, -.12), (.85, -.12), (1, 0), (.85, .12), (-.8, .12)]), FILL["white"], 6, k)
    s.poly(_pts(x, y, r, [(-.1, -.1), (.3, -.75), (.45, -.75), (.25, -.1)]), FILL["white"], 5, k + 1)
    s.poly(_pts(x, y, r, [(-.1, .1), (.3, .75), (.45, .75), (.25, .1)]), FILL["white"], 5, k + 2)
    s.poly(_pts(x, y, r, [(-.95, -.05), (-.85, -.45), (-.7, -.45), (-.7, -.1)]), FILL["red"], 4, k + 3)


def i_car(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.95, .35), (-.95, 0), (-.5, -.05), (-.3, -.45), (.35, -.45), (.55, -.05), (.95, 0),
                          (.95, .35)]), FILL["red"], 6, k)
    for dx in (-.5, .5):
        s.circ(x + dx * r, y + .38 * r, .2 * r, (60, 60, 60), 5, k + 1)


def i_phone(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.45, -.9), (.45, -.9), (.45, .9), (-.45, .9)]), (50, 50, 50), 6, k)
    s.fill(_pts(x, y, r, [(-.35, -.72), (.35, -.72), (.35, .65), (-.35, .65)]), (120, 200, 240))


def i_computer(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.9, -.7), (.9, -.7), (.9, .4), (-.9, .4)]), (50, 50, 50), 6, k)
    s.fill(_pts(x, y, r, [(-.78, -.58), (.78, -.58), (.78, .28), (-.78, .28)]), (120, 200, 240))
    s.poly(_pts(x, y, r, [(-.2, .4), (.2, .4), (.35, .8), (-.35, .8)]), FILL["grey"], 5, k + 1)


def i_gear(s, x, y, r, k):
    pts = []
    for i in range(32):
        a = i * 2 * math.pi / 32
        rr = r * (.95 if (i // 2) % 2 == 0 else .72)
        pts.append((x + rr * math.cos(a), y + rr * math.sin(a)))
    s.poly(pts, FILL["grey"], 5, k)
    s.circ(x, y, .25 * r, FILL["white"], 5, k + 1)


def i_flask(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.18, -.9), (.18, -.9), (.18, -.25), (.75, .8), (-.75, .8), (-.18, -.25)]), FILL["white"], 6, k)
    s.fill(_pts(x, y, r, [(-.45, .25), (.45, .25), (.7, .75), (-.7, .75)]), (90, 200, 120))


def i_atom(s, x, y, r, k):
    for i, a in enumerate((0, 60, 120)):
        t = math.radians(a)
        pts = [(x + r * math.cos(u) * math.cos(t) - .35 * r * math.sin(u) * math.sin(t),
                y + r * math.cos(u) * math.sin(t) + .35 * r * math.sin(u) * math.cos(t))
               for u in [j * 2 * math.pi / 36 for j in range(37)]]
        s.line(pts, 5, k + i, FILL["blue"])
    s.circ(x, y, .15 * r, FILL["red"], 4, k + 4)


def i_fire(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(0, -1), (.35, -.4), (.55, -.6), (.7, .2), (.45, .8), (-.45, .8), (-.7, .2), (-.45, -.3),
                          (-.2, -.1)]), (245, 110, 30), 6, k)
    s.fill(_pts(x, y, r, [(0, -.2), (.3, .3), (.2, .75), (-.2, .75), (-.3, .3)]), FILL["yellow"])


def i_drop(s, x, y, r, k):
    pts = [(x, y - r)] + circle_pts(x, y + .25 * r, .6 * r, start=-30, sweep=240, n=24)
    s.poly(pts, FILL["blue"], 6, k)


def i_lightning(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(.15, -1), (-.55, .1), (-.05, .1), (-.2, 1), (.55, -.2), (.05, -.2)]), FILL["yellow"], 6, k)


def i_cloud(s, x, y, r, k):
    pts = (circle_pts(x - .5 * r, y + .1 * r, .4 * r, start=90, sweep=180, n=12)
           + circle_pts(x, y - .2 * r, .5 * r, start=180, sweep=180, n=14)
           + circle_pts(x + .5 * r, y + .1 * r, .4 * r, start=-90, sweep=180, n=12))
    s.poly(pts, FILL["white"], 6, k)


def i_fish(s, x, y, r, k):
    body = circle_pts(x - .1 * r, y, .7 * r, ry=.42 * r, n=30)
    s.poly(body, (250, 150, 60), 6, k)
    s.poly(_pts(x, y, r, [(.55, 0), (1, -.4), (1, .4)]), (250, 150, 60), 5, k + 1)
    s.fill(circle_pts(x - .5 * r, y - .1 * r, .07 * r, n=10), INK)


def i_bird(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.75, .05), (-1, -.25), (-.95, .2)]), (90, 160, 230), 4, k)
    s.circ(x - .05 * r, y + .05 * r, .6 * r, (90, 160, 230), 6, k + 1, ry=.42 * r)
    s.circ(x + .5 * r, y - .3 * r, .3 * r, (90, 160, 230), 5, k + 2)
    s.poly(_pts(x, y, r, [(.78, -.35), (1.05, -.25), (.78, -.18)]), FILL["yellow"], 4, k + 3)
    s.fill(circle_pts(x + .58 * r, y - .36 * r, .06 * r, n=10), INK)
    s.line(circle_pts(x - .1 * r, y - .05 * r, .35 * r, start=200, sweep=-160, n=12), 5, k + 4)


def i_bone(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.6, -.15), (.6, -.15), (.6, .15), (-.6, .15)]), FILL["white"], 6, k)
    for dx in (-.75, .75):
        for dy in (-.2, .2):
            s.circ(x + dx * r, y + dy * r, .2 * r, FILL["white"], 5, k + 1)


def i_crown(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.9, .6), (-.9, -.4), (-.45, .05), (0, -.6), (.45, .05), (.9, -.4), (.9, .6)]),
           FILL["yellow"], 6, k)


def i_sword(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.1, .35), (-.1, -.85), (0, -1), (.1, -.85), (.1, .35)]), (210, 215, 225), 5, k)
    s.line(_pts(x, y, r, [(-.4, .38), (.4, .38)]), 10, k + 1, FILL["brown"])
    s.line(_pts(x, y, r, [(0, .4), (0, .9)]), 10, k + 2, FILL["brown"])


def i_shield(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.75, -.8), (.75, -.8), (.75, .1), (0, .95), (-.75, .1)]), FILL["blue"], 6, k)
    s.line(_pts(x, y, r, [(0, -.8), (0, .9)]), 5, k + 1, FILL["yellow"])


def i_trophy(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.6, -.8), (.6, -.8), (.45, -.1), (0, .2), (-.45, -.1)]), FILL["yellow"], 6, k)
    s.poly(_pts(x, y, r, [(-.1, .2), (.1, .2), (.15, .55), (-.15, .55)]), FILL["yellow"], 5, k + 1)
    s.poly(_pts(x, y, r, [(-.45, .55), (.45, .55), (.45, .85), (-.45, .85)]), FILL["brown"], 5, k + 2)


def i_chart(s, x, y, r, k):
    s.line(_pts(x, y, r, [(-.9, -.9), (-.9, .85), (.95, .85)]), 6, k)
    for i, h in enumerate((.35, .6, .9, 1.35)):
        x0 = -.7 + i * .42
        s.poly(_pts(x, y, r, [(x0, .85), (x0, .85 - h), (x0 + .28, .85 - h), (x0 + .28, .85)]),
               (FILL["green"] if i == 3 else FILL["blue"]), 5, k + 1 + i)


def i_calendar(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.8, -.7), (.8, -.7), (.8, .85), (-.8, .85)]), FILL["white"], 6, k)
    s.fill(_pts(x, y, r, [(-.8, -.7), (.8, -.7), (.8, -.35), (-.8, -.35)]), FILL["red"])
    for i in range(3):
        for j in range(3):
            s.fill(circle_pts(x + (-.45 + j * .45) * r, y + (-.05 + i * .3) * r, .07 * r, n=8), INK)


def i_key(s, x, y, r, k):
    s.circ(x - .5 * r, y, .35 * r, FILL["yellow"], 6, k)
    s.line(_pts(x, y, r, [(-.15, 0), (.9, 0), (.9, .3)]), 8, k + 1)
    s.line(_pts(x, y, r, [(.6, 0), (.6, .25)]), 8, k + 2)


def i_lock(s, x, y, r, k):
    s.line(circle_pts(x, y - .15 * r, .4 * r, start=180, sweep=180, n=16), 9, k)
    s.poly(_pts(x, y, r, [(-.65, -.15), (.65, -.15), (.65, .85), (-.65, .85)]), FILL["yellow"], 6, k + 1)
    s.fill(circle_pts(x, y + .3 * r, .1 * r, n=10), INK)


def i_battery(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.9, -.45), (.75, -.45), (.75, .45), (-.9, .45)]), FILL["white"], 6, k)
    s.fill(_pts(x, y, r, [(-.8, -.35), (.2, -.35), (.2, .35), (-.8, .35)]), FILL["green"])
    s.poly(_pts(x, y, r, [(.75, -.18), (.95, -.18), (.95, .18), (.75, .18)]), INK, 4, k + 1)


def i_magnet(s, x, y, r, k):
    outer = circle_pts(x, y, .8 * r, start=180, sweep=180, n=20)
    s.line([(x - .8 * r, y + .7 * r)] + outer + [(x + .8 * r, y + .7 * r)], 26, k, FILL["red"])
    s.line([(x - .8 * r, y + .5 * r), (x - .8 * r, y + .8 * r)], 26, k + 1, FILL["grey"], wob=False)
    s.line([(x + .8 * r, y + .5 * r), (x + .8 * r, y + .8 * r)], 26, k + 2, FILL["grey"], wob=False)


def i_flag(s, x, y, r, k):
    s.line(_pts(x, y, r, [(-.6, .95), (-.6, -.9)]), 7, k)
    s.poly(_pts(x, y, r, [(-.6, -.9), (.8, -.6), (-.6, -.25)]), FILL["red"], 5, k + 1)


def i_compass(s, x, y, r, k):
    s.circ(x, y, .9 * r, FILL["white"], 7, k)
    s.poly(_pts(x, y, r, [(0, -.75), (.15, 0), (-.15, 0)]), FILL["red"], 4, k + 1)
    s.poly(_pts(x, y, r, [(0, .75), (.15, 0), (-.15, 0)]), FILL["grey"], 4, k + 2)


def i_telescope(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.9, .15), (.7, -.65), (.85, -.35), (-.75, .45)]), FILL["blue"], 6, k)
    s.line(_pts(x, y, r, [(-.05, .1), (-.5, .95)]), 6, k + 1)
    s.line(_pts(x, y, r, [(-.05, .1), (.4, .95)]), 6, k + 2)


def i_ruler(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-1, -.25), (1, -.25), (1, .25), (-1, .25)]), FILL["yellow"], 6, k)
    for i in range(9):
        s.line(_pts(x, y, r, [(-.8 + i * .2, -.25), (-.8 + i * .2, -.25 + (.25 if i % 2 else .15))]), 3, k + 1 + i, wob=False)


def i_envelope(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.9, -.55), (.9, -.55), (.9, .6), (-.9, .6)]), FILL["white"], 6, k)
    s.line(_pts(x, y, r, [(-.9, -.55), (0, .1), (.9, -.55)]), 5, k + 1)


def i_note(s, x, y, r, k):
    s.circ(x - .35 * r, y + .55 * r, .25 * r, INK, 4, k, ry=.18 * r)
    s.line(_pts(x, y, r, [(-.13, .55), (-.13, -.8), (.5, -.55)]), 8, k + 1)


def i_camera(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.9, -.45), (.9, -.45), (.9, .6), (-.9, .6)]), (60, 60, 60), 6, k)
    s.poly(_pts(x, y, r, [(-.3, -.45), (-.2, -.7), (.2, -.7), (.3, -.45)]), (60, 60, 60), 5, k + 1)
    s.circ(x, y + .07 * r, .35 * r, (120, 200, 240), 6, k + 2)


def i_egg(s, x, y, r, k):
    s.circ(x, y + .1 * r, .6 * r, (250, 245, 230), 6, k, ry=.8 * r)


def i_germ(s, x, y, r, k):
    for i in range(8):
        a = i * math.pi / 4
        s.line([(x + .5 * r * math.cos(a), y + .5 * r * math.sin(a)), (x + .85 * r * math.cos(a), y + .85 * r * math.sin(a))],
               5, k + i)
    s.circ(x, y, .55 * r, (120, 200, 90), 6, k + 9)
    s.fill(circle_pts(x - .2 * r, y - .1 * r, .08 * r, n=10), INK)
    s.fill(circle_pts(x + .2 * r, y - .1 * r, .08 * r, n=10), INK)


def i_tooth(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.6, -.6), (-.3, -.8), (0, -.65), (.3, -.8), (.6, -.6), (.55, 0), (.35, .85), (.15, .85),
                          (0, .2), (-.15, .85), (-.35, .85), (-.55, 0)]), FILL["white"], 6, k)


def i_apple(s, x, y, r, k):
    s.circ(x, y + .1 * r, .75 * r, FILL["red"], 6, k)
    s.line(_pts(x, y, r, [(0, -.6), (.1, -.95)]), 6, k + 1, FILL["brown"])
    s.poly(_pts(x, y, r, [(.1, -.8), (.5, -.95), (.3, -.65)]), FILL["green"], 4, k + 2)


def i_footprint(s, x, y, r, k):
    s.circ(x, y + .2 * r, .35 * r, (120, 90, 60), 5, k, ry=.55 * r)
    for i, (dx, dy) in enumerate(((-.3, -.55), (-.1, -.7), (.12, -.7), (.32, -.6))):
        s.circ(x + dx * r, y + dy * r, .1 * r, (120, 90, 60), 4, k + 1 + i)


def i_wheel(s, x, y, r, k):
    s.circ(x, y, .9 * r, None, 12, k)
    for i in range(6):
        a = i * math.pi / 3
        s.line([(x, y), (x + .85 * r * math.cos(a), y + .85 * r * math.sin(a))], 5, k + 1 + i)


def i_question(s, x, y, r, k):
    s.text(x, y, "?", int(r * 1.6), color=FILL["red"])


def i_exclamation(s, x, y, r, k):
    s.text(x, y, "!", int(r * 1.6), color=FILL["red"])


def i_person(s, x, y, r, k):
    s.circ(x, y - .55 * r, .3 * r, FILL["white"], 5, k)
    s.line(_pts(x, y, r, [(0, -.25), (0, .35)]), 6, k + 1)
    s.line(_pts(x, y, r, [(-.35, .9), (0, .35), (.35, .9)]), 6, k + 2)
    s.line(_pts(x, y, r, [(-.4, .1), (0, -.1), (.4, .1)]), 6, k + 3)


def i_city(s, x, y, r, k):
    for i, (dx, h) in enumerate(((-.7, 1.0), (-.2, 1.6), (.3, 1.2), (.75, .8))):
        s.poly(_pts(x, y, r, [(dx - .22, .9), (dx - .22, .9 - h), (dx + .22, .9 - h), (dx + .22, .9)]),
               (170, 180, 200), 5, k + i)


def i_card(s, x, y, r, k, word=""):
    """Fallback: a paper card with the word on it."""
    s.poly(_pts(x, y, r, [(-1, -.5), (1, -.5), (1, .5), (-1, .5)]), FILL["white"], 6, k)
    size = int(r * .45)
    while size > 14 and font(size).getlength(word.upper()) / SS > 1.75 * r:
        size -= 2
    s.text(x, y, word.upper(), size)


def i_wombat(s, x, y, r, k):
    br = (150, 115, 85)
    s.circ(x, y + .15 * r, .85 * r, br, 6, k, ry=.55 * r)                      # body
    for dx in (-.55, -.2, .25, .6):
        s.line([(x + dx * r, y + .55 * r), (x + dx * r, y + .8 * r)], 9, k + 1)  # legs
    s.circ(x - 1.0 * r, y - .05 * r, .36 * r, br, 6, k + 2, ry=.3 * r)           # head
    s.poly(_pts(x, y, r, [(-.92, -.3), (-.85, -.55), (-.74, -.28)]), br, 4, k + 3)  # ear
    s.fill(circle_pts(x - 1.1 * r, y - .1 * r, .06 * r, n=10), INK)               # eye
    s.circ(x - 1.33 * r, y + 0 * r, .09 * r, INK, 3, k + 4)                       # nose


def i_poop(s, x, y, r, k):
    br = (120, 80, 45)
    s.poly(_pts(x, y, r, [(-.5, -.2), (0, -.45), (.5, -.2), (0, .05)]), (160, 110, 65), 6, k)   # top
    s.poly(_pts(x, y, r, [(-.5, -.2), (0, .05), (0, .6), (-.5, .35)]), br, 6, k + 1)            # left
    s.poly(_pts(x, y, r, [(.5, -.2), (0, .05), (0, .6), (.5, .35)]), (95, 62, 35), 6, k + 2)    # right


def i_ball(s, x, y, r, k):
    s.circ(x, y, .75 * r, FILL["red"], 6, k)
    s.line([(x - .75 * r, y), (x - .3 * r, y - .12 * r), (x + .3 * r, y - .12 * r), (x + .75 * r, y)], 6, k + 1)


def i_ice(s, x, y, r, k):
    ic = (190, 230, 250)
    s.poly(_pts(x, y, r, [(-.55, -.25), (0, -.5), (.55, -.25), (0, 0)]), (225, 245, 255), 6, k)
    s.poly(_pts(x, y, r, [(-.55, -.25), (0, 0), (0, .6), (-.55, .35)]), ic, 6, k + 1)
    s.poly(_pts(x, y, r, [(.55, -.25), (0, 0), (0, .6), (.55, .35)]), (160, 210, 240), 6, k + 2)
    s.line(_pts(x, y, r, [(-.4, .05), (-.25, -.05)]), 5, k + 3, FILL["white"], wob=False)


def i_dome(s, x, y, r, k):
    sand = (225, 190, 130)
    s.poly(_pts(x, y, r, [(-.75, .7), (-.3, -.85), (0, -.95), (.3, -.85), (.75, .7)]), sand, 7, k)   # tall cone
    s.poly(_pts(x, y, r, [(-.95, .7), (-.95, .3), (-.75, .3), (-.75, .7)]), sand, 5, k + 1)
    s.circ(x, y + .5 * r, .16 * r, INK, 4, k + 2, ry=.2 * r)                                       # door
    for i in range(3):
        s.line(_pts(x, y, r, [(-.6 + .1 * i, .3 - .4 * i), (.6 - .1 * i, .3 - .4 * i)]), 3, k + 3 + i, wob=True)


def i_spoon(s, x, y, r, k):
    s.line(_pts(x, y, r, [(.0, -.2), (.85, .7)]), 16, k, (170, 170, 180))
    s.circ(x - .2 * r, y - .4 * r, .38 * r, (200, 200, 210), 6, k + 1, ry=.28 * r)


def i_scale(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.7, .15), (.7, .15), (.6, .7), (-.6, .7)]), FILL["grey"], 6, k)
    s.line(_pts(x, y, r, [(-.8, 0), (.8, 0)]), 10, k + 1)
    s.circ(x, y + .42 * r, .2 * r, FILL["white"], 4, k + 2)
    s.line(_pts(x, y, r, [(0, .42), (.12, .32)]), 4, k + 3, FILL["red"], wob=False)


def i_shrimp(s, x, y, r, k):
    cols = [(240, 90, 60), (250, 150, 50), (90, 190, 120), (70, 140, 220)]
    for i, (dx, dy) in enumerate(((-.55, .25), (-.25, .05), (.05, -.05), (.35, .0))):
        s.circ(x + dx * r, y + dy * r, .24 * r, cols[i], 5, k + i)
    s.circ(x + .65 * r, y + .05 * r, .22 * r, (70, 140, 220), 5, k + 4)                            # head
    s.fill(circle_pts(x + .72 * r, y - .05 * r, .06 * r, n=10), INK)
    s.line(_pts(x, y, r, [(.6, -.15), (.75, -.75), (.95, -.8)]), 5, k + 5)                         # antenna
    s.line(_pts(x, y, r, [(.6, .25), (.9, .35)]), 8, k + 6, (240, 90, 60))                         # club arm
    s.circ(x + 1.0 * r, y + .35 * r, .13 * r, FILL["red"], 5, k + 7)                               # the club
    s.poly(_pts(x, y, r, [(-.75, .3), (-1.0, .1), (-1.0, .55)]), cols[0], 5, k + 8)                # tail


def i_bubble(s, x, y, r, k):
    for i, (dx, dy, rr) in enumerate(((-.3, .2, .38), (.35, -.1, .28), (.1, -.55, .18), (.45, .45, .15))):
        s.circ(x + dx * r, y + dy * r, rr * r, (215, 235, 250), 5, k + i)
        s.line([(x + (dx - rr * .45) * r, y + (dy - rr * .3) * r), (x + (dx - rr * .2) * r, y + (dy - rr * .55) * r)],
               4, k + 4 + i, FILL["white"], wob=False)


def i_snowflake(s, x, y, r, k):
    for i in range(3):
        a = i * math.pi / 3
        s.line([(x - .8 * r * math.cos(a), y - .8 * r * math.sin(a)), (x + .8 * r * math.cos(a), y + .8 * r * math.sin(a))],
               8, k + i, FILL["blue"])


def i_fridge(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.45, -.9), (.45, -.9), (.45, .85), (-.45, .85)]), FILL["white"], 7, k)
    s.line(_pts(x, y, r, [(-.45, -.25), (.45, -.25)]), 6, k + 1)
    s.line(_pts(x, y, r, [(.3, -.7), (.3, -.45)]), 7, k + 2)
    s.line(_pts(x, y, r, [(.3, -.05), (.3, .3)]), 7, k + 3)


def i_eclipse(s, x, y, r, k):
    s.circ(x, y, .75 * r, FILL["yellow"], 6, k)
    s.circ(x + .12 * r, y - .05 * r, .68 * r, INK, 5, k + 1)


def i_spiral(s, x, y, r, k):
    pts = [(x + (.06 + .028 * i) * r * math.cos(i * .35), y + (.06 + .028 * i) * r * math.sin(i * .35)) for i in range(30)]
    s.line(pts, 8, k)
    for i in range(6, 30, 6):
        s.circ(pts[i][0], pts[i][1], .06 * r, FILL["yellow"], 3, k + 1 + i)


def i_rock(s, x, y, r, k):
    s.poly(_pts(x, y, r, [(-.8, .5), (-.6, -.1), (-.1, -.45), (.5, -.3), (.85, .5)]), FILL["grey"], 7, k)


def i_intestine(s, x, y, r, k):
    pts = [(x + (-.85 + .06 * i) * r, y + (.35 * math.sin(i * .42) - .05) * r) for i in range(29)]
    s.line(pts, 34, k, (235, 150, 150))
    s.line(pts, 8, k + 1, wob=False)


ICONS = {n[2:]: f for n, f in globals().items() if n.startswith("i_") and callable(f)}
SYNONYMS = {
    "ice cube": "ice", "yakhchal": "dome", "ice house": "dome", "teaspoon": "spoon", "weight": "scale", "mantis shrimp": "shrimp", "bubbles": "bubble", "cold": "snowflake", "winter": "snowflake", "freezer": "fridge", "refrigerator": "fridge", "stone": "rock", "punch": "shrimp",
    "gut": "intestine", "intestines": "intestine", "dropping": "poop", "droppings": "poop", "cube": "poop",
    "earth": "globe", "world": "globe", "planet earth": "globe", "ship": "boat", "sailboat": "boat",
    "money": "coin", "cash": "coin", "dollar": "coin", "gold": "coin", "price": "coin", "bag": "money",
    "idea": "lightbulb", "bulb": "lightbulb", "time": "clock", "watch": "clock", "water": "drop",
    "rain": "cloud", "weather": "cloud", "storm": "lightning", "electricity": "lightning", "energy": "lightning",
    "power": "lightning", "science": "flask", "chemistry": "flask", "experiment": "flask", "history": "scroll",
    "document": "scroll", "paper": "scroll", "papyrus": "scroll", "letter": "envelope", "mail": "envelope",
    "love": "heart", "health": "heart", "search": "magnifier", "research": "magnifier", "study": "magnifier",
    "space": "rocket", "internet": "computer", "laptop": "computer", "screen": "computer", "king": "crown",
    "queen": "crown", "war": "sword", "battle": "sword", "army": "shield", "win": "trophy", "prize": "trophy",
    "growth": "chart", "data": "chart", "graph": "chart", "statistics": "chart", "day": "calendar",
    "year": "calendar", "date": "calendar", "secret": "lock", "security": "lock", "music": "note",
    "song": "note", "photo": "camera", "picture": "camera", "bacteria": "germ", "virus": "germ",
    "disease": "germ", "microbe": "germ", "food": "apple", "fruit": "apple", "walk": "footprint",
    "travel": "footprint", "step": "footprint", "mind": "brain", "thinking": "brain", "memory": "brain",
    "see": "eye", "vision": "eye", "sight": "eye", "mountains": "mountain", "hill": "mountain",
    "forest": "tree", "plant": "tree", "home": "house", "building": "city", "town": "city", "egypt": "pyramid",
    "greece": "column", "rome": "column", "temple": "column", "ancient": "column", "car": "car", "train": "car",
    "airplane": "plane", "flight": "plane", "gps": "satellite", "signal": "satellite", "machine": "gear",
    "engine": "gear", "work": "gear", "invention": "gear", "animal": "bird", "sea": "fish", "ocean": "fish",
    "hot": "fire", "heat": "fire", "volcano": "fire", "navigation": "compass", "direction": "compass",
    "astronomy": "telescope", "measure": "ruler", "distance": "ruler", "geometry": "ruler", "people": "person",
    "human": "person", "man": "person", "woman": "person", "night": "moon", "light": "sun", "battery": "battery",
    "planet": "planet", "saturn": "planet", "mars": "planet", "atom": "atom", "physics": "atom", "phone": "phone",
    "book": "book", "learning": "book", "school": "book", "skeleton": "bone", "dinosaur": "bone", "stick": "ruler", "pole": "ruler",
    "shadow": "sun", "sky": "sun", "stars": "star", "continent": "globe", "ocean map": "map",
}


def resolve_prop(name):
    """Map any word the model gives to an icon name, or ('card', word) when nothing fits."""
    n = str(name or "").strip().lower().replace("_", " ")
    if not n:
        return "question", ""
    if n in ICONS:
        return n, ""
    if n in SYNONYMS:
        return SYNONYMS[n], ""
    for w in n.split():
        w2 = w.rstrip("s")
        for cand in (w, w2):
            if cand in ICONS:
                return cand, ""
            if cand in SYNONYMS:
                return SYNONYMS[cand], ""
    return "card", n.split()[-1][:12] if n.split() else n[:12]


def draw_prop(s, name, x, y, r, seed):
    icon, word = resolve_prop(name)
    if icon == "card":
        i_card(s, x, y, r, seed, word)
    else:
        ICONS[icon](s, x, y, r, seed)


# ---------- elements ----------
def el_prop(e, seed):
    s = Shape()
    x, y = px(e)
    r = e.get("r", 150)
    draw_prop(s, e.get("name"), x, y, r, seed)
    if e.get("label"):
        s.text(x, y + r + 50, str(e["label"]).upper(), e.get("text_size", 52))
    return s


def el_xmark(e, seed):
    s = Shape()
    x, y = px(e)
    r = e.get("r", 150) * .95
    s.line([(x - r, y - r), (x + r, y + r)], 16, seed, FILL["red"])
    s.line([(x + r, y - r), (x - r, y + r)], 16, seed + 1, FILL["red"])
    return s


def el_tag(e, seed):
    """Yellow block-arrow label pointing at something."""
    s = Shape()
    x, y = px(e)
    s.text(x, y, str(e.get("text", "")).upper(), e.get("text_size", 58), angle=e.get("angle", 0),
           box=FILL["yellow"], flip=e.get("flip", False))
    return s


def el_label(e, seed):
    s = Shape()
    x, y = px(e)
    s.text(x, y, str(e.get("text", "")).upper(), e.get("text_size", 52), COLORS.get(e.get("color", "black"), INK),
           angle=e.get("angle", 0))
    return s


def el_arrow(e, seed):
    s = Shape()
    x1, y1 = px(e)
    x2, y2 = px({"x": e.get("x2", .5), "y": e.get("y2", .5)})
    color = COLORS.get(e.get("color", "black"), INK)
    s.line([(x1, y1), (x2, y2)], 8, seed, color)
    a = math.atan2(y2 - y1, x2 - x1)
    for da in (2.6, -2.6):
        s.line([(x2 + 34 * math.cos(a + da), y2 + 34 * math.sin(a + da)), (x2, y2)], 8, seed + 1, color, wob=False)
    return s


def el_bigtext(e, seed):
    s = Shape()
    x, y = px(e)
    txt = str(e.get("text", "")).upper()
    size = e.get("text_size", 170)
    while size > 60 and font(size).getlength(txt) / SS > W - 120:
        size -= 10
    s.text(x, y, txt, size, COLORS.get(e.get("color", "red"), INK))
    return s


ELEMENTS = {"figure": el_figure, "bubble": el_bubble, "prop": el_prop, "xmark": el_xmark, "tag": el_tag,
            "label": el_label, "arrow": el_arrow, "bigtext": el_bigtext}


# ---------- layouts: the only thing the script model chooses ----------
LAYOUTS = {
    "talk": "figure says a short line in a speech bubble. slots: say (max 4 words), face",
    "think": "figure wonders, thought bubble shows a prop. slots: prop, face",
    "figure_with": "figure next to a big prop with a tag pointing at it. slots: prop, tag, face",
    "labeled": "one big prop with 2-3 tags pointing at it. slots: prop, tags (list of 2-3 words/short phrases)",
    "crossed_out": "2-3 props crossed out in red (what did NOT exist / is wrong). slots: props (list)",
    "steps": "3 props connected by arrows, each with a label. slots: props (list of 3), labels (list of 3)",
    "versus": "two props side by side with labels. slots: props (list of 2), labels (list of 2)",
    "big_number": "a huge number or word with a surprised figure. slots: text (max 12 chars)",
}
FACES = ["happy", "surprised", "confused", "worried"]


def _list(v, n):
    if isinstance(v, str):
        v = [p.strip() for p in v.replace(";", ",").split(",") if p.strip()]
    return [str(x) for x in (v or [])][:n]


def layout(sc):
    """Scene from Reel's script -> element list for the renderer."""
    kind = sc.get("layout", "figure_with")
    face = sc.get("face") if sc.get("face") in FACES else "happy"
    props = _list(sc.get("props") or sc.get("prop"), 3) or ["question"]
    if kind == "talk":
        return [{"type": "figure", "x": .33, "y": .97, "pose": "point", "face": face, "size": 1.35},
                {"type": "bubble", "kind": "speech", "x": .66, "y": .2, "text": " ".join(str(sc.get("say", "?")).upper().split()[:4])[:22],
                 "text_size": 80, "tail": [-.6, 1]}]
    if kind == "think":
        return [{"type": "figure", "x": .32, "y": .97, "pose": "think", "face": face or "confused", "size": 1.35},
                {"type": "bubble", "kind": "thought", "x": .64, "y": .22, "text": " ", "rx": 290, "ry": 240,
                 "tail": [-.6, 1]},
                {"type": "prop", "name": props[0], "x": .64, "y": .22, "r": 170}]
    if kind == "labeled":
        tags = _list(sc.get("tags") or sc.get("labels"), 3)
        spots = [{"x": .27, "y": .17, "angle": -30}, {"x": .72, "y": .86, "angle": -30, "flip": True},
                 {"x": .74, "y": .17, "angle": 30, "flip": True}]
        return [{"type": "prop", "name": props[0], "x": .5, "y": .52, "r": 320}] + \
               [{"type": "tag", "text": t, **spots[i]} for i, t in enumerate(tags)]
    if kind == "crossed_out":
        n = len(props)
        xs = {1: [.5], 2: [.3, .7], 3: [.18, .5, .82]}[n]
        out = []
        for i, p in enumerate(props):
            out.append({"type": "prop", "name": p, "x": xs[i], "y": .2, "r": 140 if n == 3 else 190})
        for i in range(n):
            out.append({"type": "xmark", "x": xs[i], "y": .2, "r": 140 if n == 3 else 190})
        out.append({"type": "figure", "x": .5, "y": .98, "pose": "shrug", "face": face if face != "happy" else "worried",
                    "size": 1.15})
        return out
    if kind == "steps":
        labels = _list(sc.get("labels") or sc.get("tags"), 3)
        props = (props + ["question"] * 3)[:3]
        pos = [(.27, .13), (.72, .44), (.3, .76)]
        out = []
        for i, p in enumerate(props):
            out.append({"type": "prop", "name": p, "x": pos[i][0], "y": pos[i][1], "r": 150, "text_size": 60,
                        "label": labels[i] if i < len(labels) else ""})
            if i < 2:
                a, b = pos[i], pos[i + 1]
                out.append({"type": "arrow", "x": a[0] + (b[0] - a[0]) * .3, "y": a[1] + (b[1] - a[1]) * .25,
                            "x2": a[0] + (b[0] - a[0]) * .7, "y2": a[1] + (b[1] - a[1]) * .72, "color": "red"})
        return out
    if kind == "versus":
        labels = _list(sc.get("labels") or sc.get("tags"), 2)
        props = (props + ["question"])[:2]
        return [{"type": "prop", "name": props[0], "x": .25, "y": .3, "r": 195, "text_size": 60,
                 "label": labels[0] if labels else ""},
                {"type": "bigtext", "text": "VS", "x": .5, "y": .3, "text_size": 110, "color": "red"},
                {"type": "prop", "name": props[1], "x": .75, "y": .3, "r": 195, "text_size": 60,
                 "label": labels[1] if len(labels) > 1 else ""},
                {"type": "figure", "x": .5, "y": .98, "pose": "think", "face": "confused", "size": 1.0}]
    if kind == "big_number":
        return [{"type": "bigtext", "text": str(sc.get("text", "?"))[:12], "x": .5, "y": .22, "color": "red",
                 "text_size": 230},
                {"type": "figure", "x": .5, "y": .98, "pose": "cheer", "face": "surprised", "size": 1.35}]
    # figure_with (default)
    out = [{"type": "figure", "x": .24, "y": .97, "pose": "point", "face": face, "size": 1.2},
           {"type": "prop", "name": props[0], "x": .66, "y": .45, "r": 260}]
    if sc.get("tag"):
        out.append({"type": "tag", "text": str(sc["tag"])[:18], "x": .6, "y": .1, "angle": -25})
    return out


# ---------- scene + video ----------
def background(scene):
    top, ground = BGS.get(scene.get("bg", "white"), BGS["white"])
    img = Image.new("RGB", (W * SS, H * SS), top)
    if ground:
        d = ImageDraw.Draw(img)
        gy = int(PIC_TOP + scene.get("ground", .82) * (PIC_BOTTOM - PIC_TOP))
        d.rectangle([0, gy * SS, W * SS, H * SS], fill=ground)
    if scene.get("bg") == "night":
        d = ImageDraw.Draw(img)
        rnd = random.Random(7)
        for _ in range(26):
            sx, sy = rnd.uniform(30, W - 30), rnd.uniform(PIC_TOP, PIC_TOP + 600)
            d.ellipse([(sx - 3) * SS, (sy - 3) * SS, (sx + 3) * SS, (sy + 3) * SS], fill=(255, 240, 180))
    return img


def build(scene):
    return [ELEMENTS[e["type"]](e, i * 17 + 3) for i, e in enumerate(scene.get("elements", []))
            if e.get("type") in ELEMENTS]


def frame(scene, shapes, base, t, step=0.55, draw_time=0.8):
    img = base.copy()
    d = ImageDraw.Draw(img)
    head = scene.get("headline", "")
    if head:
        bg = scene.get("bg", "white")
        hc = COLORS.get(scene.get("color") or {"white": "red", "night": "yellow"}.get(bg, "black"), INK)
        lines = wrap(head, 64, W - 120)
        for i, line in enumerate(lines):
            shown = line if t > .18 else line[:math.ceil(len(line) * t / .18)]
            ImageDraw.Draw(img).text((W / 2 * SS, (HEAD_TOP + 40 + i * 120) * SS), shown, font=font(100), fill=hc,
                                     anchor="mm")
    for i, sh in enumerate(shapes):
        p = (t - (0.15 + i * step)) / draw_time
        if p > 0:
            sh.draw(d, img, min(1, p), t - (0.15 + i * step))
            if p >= 1 and getattr(sh, "eyes", None) and (t + sh.blink) % 2.6 < 0.13:
                for ex, ey, er in sh.eyes:
                    d.ellipse([(ex - er * 1.7) * SS, (ey - er * 1.7) * SS, (ex + er * 1.7) * SS, (ey + er * 1.7) * SS],
                              fill=FILL["white"])
                    d.line([((ex - er * 1.5) * SS, ey * SS), ((ex + er * 1.5) * SS, ey * SS)], fill=INK, width=5 * SS)
    sub = scene.get("sub")
    if sub:
        draw_subtitle(d, *sub, t)
    return img.resize((W, H), Image.LANCZOS)


SUB_Y = 1700


def sub_chunks(text, size=80, width=W - 140):
    """Narration -> short caption chunks (max 4 words, one line)."""
    f, out, cur = font(size), [], []
    for w in text.split():
        test = " ".join(cur + [w])
        if cur and (len(cur) >= 4 or f.getlength(test) / SS > width):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out


def draw_subtitle(d, text, lead, speech, t):
    """Burned-in captions: the chunk being spoken, current word in yellow (timed by word length)."""
    chunks = sub_chunks(text)
    words = [w for c in chunks for w in c]
    if not words or t < lead:
        return
    weights = [len(w) + 2 for w in words]
    pos = min(1, (t - lead) / max(.1, speech)) * sum(weights)
    wi, acc = len(words) - 1, 0
    for i, wgt in enumerate(weights):
        acc += wgt
        if pos < acc:
            wi = i
            break
    n = 0
    for c in chunks:
        if wi < n + len(c):
            break
        n += len(c)
    f = font(80)
    line = " ".join(c)
    x = W / 2 * SS - f.getlength(line) / 2
    for j, w in enumerate(c):
        d.text((x, SUB_Y * SS), w, font=f, fill=FILL["yellow"] if n + j == wi else (255, 255, 255), anchor="lm",
               stroke_width=7 * SS, stroke_fill=INK)
        x += f.getlength(w + " ")


def wrap(text, size, width):
    f = font(size)
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if f.getlength(test) / SS * 1.55 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = test
    return lines + [cur] if cur else lines


def render_scene(scene, out: Path, seconds=4.0, ffmpeg="ffmpeg", step=None):
    """Silent mp4 of one scene: elements draw on one after another during the first ~60%, then hold."""
    shapes = build(scene)
    if step is None:
        step = max(0.2, min(0.55, (seconds * 0.6 - 1.1) / max(1, len(shapes))))
    base = background(scene)
    n = int(seconds * FPS)
    proc = subprocess.Popen([ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                             "-crf", "20", str(out)], stdin=subprocess.PIPE)
    for i in range(n):
        proc.stdin.write(frame(scene, shapes, base, i / FPS, step=step).tobytes())
    proc.stdin.close()
    proc.wait()
    gag_i = next((i for i, e in enumerate(scene.get("elements", [])) if e.get("type") == "gag"), None)
    return out, (0.15 + gag_i * step if gag_i is not None else None)



# ---------- gags: silly animated beats (the script picks one, code draws it) ----------
def i_cat(s, x, y, r, k):
    s.circ(x, y + .45 * r, .55 * r, FILL["white"], 6, k, ry=.45 * r)
    s.line([(x + .5 * r, y + .6 * r), (x + .95 * r, y + .2 * r), (x + .85 * r, y - .1 * r)], 6, k + 1)
    s.poly(_pts(x, y, r, [(-.5, -.35), (-.42, -.85), (-.12, -.55)]), FILL["white"], 5, k + 2)
    s.poly(_pts(x, y, r, [(.5, -.35), (.42, -.85), (.12, -.55)]), FILL["white"], 5, k + 3)
    s.circ(x, y - .25 * r, .5 * r, FILL["white"], 6, k + 4, ry=.42 * r)
    for dx in (-.2, .2):
        s.fill(circle_pts(x + dx * r, y - .3 * r, .07 * r, n=10), INK)
    for dy in (-.18, -.08):
        s.line([(x - .35 * r, y + dy * r), (x - .85 * r, y + (dy - .05) * r)], 3, k + 5, wob=False)
        s.line([(x + .35 * r, y + dy * r), (x + .85 * r, y + (dy - .05) * r)], 3, k + 6, wob=False)


ICONS["cat"] = i_cat
GAG_SFX = {"bonk": "bonk", "sweat": "slide", "shock": "boing", "sparkle": "twinkle", "mindblown": "impact",
           "sidekick": "pop", "zzz": "slide"}
GAG_LIST = list(GAG_SFX)


class Gag:
    """Animated silly beat. Positions come from the scene's figure (head) or its main prop."""
    def __init__(self, e, seed):
        self.kind, self.e, self.seed = e.get("gag"), e, seed
        self.hx, self.hy, self.u = e.get("hx", W * .3), e.get("hy", 1100), e.get("u", 100)
        self.prop = e.get("prop") or "apple"
        self.quip = str(e.get("quip") or "SURE...").upper()[:18]
        self.static = Shape()
        if self.kind == "sidekick":
            cx, cy = W * .83, PIC_BOTTOM - 140
            i_cat(self.static, cx, cy, 140, seed)
            b = {"type": "bubble", "kind": "speech", "text": self.quip, "text_size": 54, "tail": [.3, 1]}
            bub = el_bubble({**b, "x": (cx - 120) / W, "y": (cy - 330 - PIC_TOP) / (PIC_BOTTOM - PIC_TOP)}, seed + 3)
            self.static.fills += bub.fills
            self.static.strokes += bub.strokes
            self.static.texts += bub.texts

    def draw(self, d, img, p, T):
        k, hx, hy, u = self.kind, self.hx, self.hy, self.u
        if k == "sidekick":
            return self.static.draw(d, img, p, T)
        if k == "bonk":
            fall = min(1, T / .35)
            y = (PIC_TOP - 100) + (hy - 1.35 * u - (PIC_TOP - 100)) * fall ** 2
            if fall >= 1:
                y -= abs(math.sin((T - .35) * 9)) * 30 * math.exp(-(T - .35) * 4)
            sh = Shape()
            draw_prop(sh, self.prop, hx, y, .55 * u, self.seed)
            sh.draw(d, img, 1)
            if fall >= 1:
                ring = Shape()
                for j in range(3):
                    a = T * 5 + j * 2.1
                    i_star(ring, hx + 1.3 * u * math.cos(a), hy - 1.1 * u + .35 * u * math.sin(a), .22 * u, self.seed + j)
                ring.text(hx + 1.9 * u, hy - 2.2 * u, "BONK!", 64, color=FILL["red"], angle=12)
                ring.draw(d, img, 1)
        elif k == "sweat":
            sh = Shape()
            for j in range(2):
                ph = ((T * .9 + j * .5) % 1)
                i_drop(sh, hx + (1.2 + .3 * j) * u, hy - .6 * u + ph * 1.1 * u, .32 * u, self.seed + j)
            sh.draw(d, img, 1)
        elif k == "shock":
            sh = Shape()
            rnd = random.Random(int(T * 12))
            for j in range(10):
                a = j * math.pi / 5 + rnd.uniform(-.1, .1)
                r1, r2 = 1.3 * u, (1.75 + rnd.uniform(0, .25)) * u
                sh.line([(hx + r1 * math.cos(a), hy + r1 * math.sin(a)), (hx + r2 * math.cos(a), hy + r2 * math.sin(a))],
                        6, self.seed + j, wob=False)
            sh.text(hx + 1.6 * u, hy - 1.9 * u, "!!", 90, color=FILL["red"])
            sh.draw(d, img, 1)
        elif k == "sparkle":
            sh = Shape()
            tx, ty = self.e.get("tx", W * .66), self.e.get("ty", 1000)
            for j, (dx, dy) in enumerate(((-1, -1), (1, -.6), (-.8, .9), (1.1, .8))):
                sc_ = .5 + .5 * abs(math.sin(T * 4 + j))
                i_star(sh, tx + dx * 230, ty + dy * 200, 34 * sc_, self.seed + j)
            sh.draw(d, img, 1)
        elif k == "zzz":
            for j in range(3):
                ph = (T * .6 + j / 3) % 1
                draw_text(img, hx + (1 + ph * 1.2) * u, hy - (1 + ph * 2) * u, "Z", int(40 + ph * 40), (60, 60, 160),
                          "mm", 0, None)
        elif k == "mindblown":
            sh = Shape()
            pulse = 1 + .08 * math.sin(T * 14)
            pts = [(hx + (1.9 if j % 2 == 0 else 1.3) * u * pulse * math.cos(j * math.pi / 8),
                    hy + (1.9 if j % 2 == 0 else 1.3) * u * pulse * math.sin(j * math.pi / 8)) for j in range(16)]
            sh.poly(pts, FILL["yellow"], 5, self.seed)
            sh.draw(d, img, 1)
            draw_text(img, hx + 1.8 * u, hy - 2.1 * u, "BOOM!", 70, FILL["red"], "mm", -10, None)


def el_gag(e, seed):
    return Gag(e, seed)


ELEMENTS["gag"] = el_gag


def add_gag(sc, elements):
    """Attach the scene's gag to its figure (or main prop). Gags behind a head are drawn after it."""
    g = str(sc.get("gag") or "").strip().lower()
    if g not in GAG_SFX:
        return elements
    fig = next((e for e in elements if e["type"] == "figure"), None)
    prop = next((e for e in elements if e["type"] == "prop"), None)
    e = {"type": "gag", "gag": g, "quip": sc.get("quip"), "prop": sc.get("gag_prop") or (prop or {}).get("name")}
    if fig:
        x, y = px(fig)
        u = 85 * fig.get("size", 1)
        e.update(hx=x, hy=y - 5.2 * u, u=u)
    elif g not in ("sidekick", "sparkle"):
        e["gag"] = "sidekick"
    if prop:
        e["tx"], e["ty"] = px(prop)
    elif g == "sparkle" and fig:
        e["tx"], e["ty"] = e["hx"], e["hy"]
    if g == "mindblown":   # burst goes behind the figure
        i = elements.index(fig)
        return elements[:i] + [e] + elements[i:]
    return elements + [e]


NIGHT_PROPS = {"star", "moon"}
BG_CYCLE = ["white", "sky", "sand", "white", "mustard", "sky", "sand"]


def scene_spec(sc, i):
    """Reel's scene (narration, headline, layout + slots) -> drawable spec with a background."""
    bg = sc.get("bg") if sc.get("bg") in BGS else None
    if not bg:
        props = {resolve_prop(p)[0] for p in _list(sc.get("props") or sc.get("prop"), 3)}
        bg = "night" if props & NIGHT_PROPS else ("mustard" if sc.get("layout") == "talk" and i else BG_CYCLE[i % len(BG_CYCLE)])
    return {"headline": str(sc.get("headline", "")).upper(), "bg": bg, "ground": .84,
            "elements": add_gag(sc, layout(sc))}
