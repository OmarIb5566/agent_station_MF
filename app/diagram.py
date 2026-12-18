"""Technical cutaway explainer: one big labeled engineering diagram, a camera that zooms between its components,
animated arrows (sun / heat / cold / water / air), dimension markers, and label cards. Same hand-drawn ink and
characters as illustrate.py, but the structure is the star.

A video = a world (drawn once) + beats. Each beat is one narrated line with a camera and a list of fx.
Worlds live in WORLDS (code-drawn); beats come from a JSON script (data/scripts/*.json, "engine": "diagram").
"""
import json
import math
import random
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import illustrate as I

W, H, FPS, SS = 1080, 1920, 30, 2
INK = I.INK
COL = {"sun": (250, 214, 60), "heat": (255, 120, 50), "cold": (120, 225, 255), "water": (80, 170, 255),
       "air": (255, 235, 140), "white": (255, 255, 255), "yellow": (250, 214, 60), "red": (230, 60, 60)}


def font(size):
    f = ImageFont.truetype("C:/Windows/Fonts/bahnschrift.ttf", size)
    f.set_variation_by_name("Bold SemiCondensed")
    return f


# ------------------------------------------------------------------ world: the yakhchal ----------
G = 1180   # ground line


def _lerp(a, b, t):
    return a + (b - a) * t


def yakhchal():
    """Returns (image at SS, components {name: polygon in world coords}, anchors)."""
    img = Image.new("RGB", (W * SS, H * SS))
    d = ImageDraw.Draw(img)
    for y in range(G):                                       # purple sky gradient
        t = y / G
        d.line([(0, y * SS), (W * SS, y * SS)], fill=(int(_lerp(70, 125, t)), int(_lerp(40, 80, t)), int(_lerp(130, 175, t))), width=SS)
    soil = [(168, 122, 82), (155, 110, 72), (176, 132, 90), (150, 104, 68)]
    for i, (a, b) in enumerate(((G, 1330), (1330, 1480), (1480, 1640), (1640, H))):
        d.rectangle([0, a * SS, W * SS, b * SS], fill=soil[i])
    rnd = random.Random(3)
    for _ in range(900):                                      # soil grain
        x, y = rnd.uniform(0, W), rnd.uniform(G + 8, H)
        d.ellipse([(x - 2) * SS, (y - 2) * SS, (x + 2) * SS, (y + 2) * SS], fill=(125, 88, 58))
    s = I.Shape()
    s.circ(115, 360, 62, COL["sun"], 6, 1)                     # sun
    # shade wall (south side of the pools), brick courses
    s.poly([(150, 640), (205, 640), (205, G), (150, G)], (232, 205, 150), 7, 2)
    for i, y in enumerate(range(680, G, 42)):
        s.line([(150, y), (205, y)], 3, 3 + i, (170, 140, 95), wob=False)
    # freezing basin with low rims and water
    s.poly([(210, 1150), (222, 1150), (222, G), (210, G)], (232, 205, 150), 5, 20)
    s.poly([(468, 1150), (480, 1150), (480, G), (468, G)], (232, 205, 150), 5, 21)
    s.poly([(222, 1160), (468, 1160), (468, G), (222, G)], (110, 190, 240), 4, 22)
    # dome: stepped cone, thick adobe walls, vent at the top
    def edge(x0, x1, y0, y1, steps):
        pts = []
        for i in range(steps + 1):
            t = i / steps
            x, y = _lerp(x0, x1, t), _lerp(y0, y1, t)
            pts.append((x, y))
        return pts
    oL, iL = edge(520, 742, G, 470, 12), edge(588, 748, G, 528, 12)
    oR, iR = edge(1000, 778, G, 470, 12), edge(932, 772, G, 528, 12)
    interior = iL + iR[::-1]
    d2 = ImageDraw.Draw(img)
    d2.polygon([(x * SS, y * SS) for x, y in interior], fill=(170, 210, 238))           # cool air (bottom)
    warm = [p for p in iL if p[1] < 840] + [p for p in iR if p[1] < 840][::-1]
    d2.polygon([(x * SS, y * SS) for x, y in warm], fill=(238, 165, 160))                # warm air (top)
    for o, i_, seed in ((oL, iL, 30), (oR, iR, 40)):
        wall = o + i_[::-1]
        s.poly(wall, (232, 205, 150), 7, seed)
        for k in range(1, 12):                                                          # step courses
            s.line([o[k], i_[k]], 3, seed + k, (170, 140, 95), wob=False)
    # pit under the dome
    s.poly([(588, G), (932, G), (932, 1562), (588, 1562)], (232, 205, 150), 7, 60)
    s.poly([(618, G), (902, G), (902, 1532), (618, 1532)], (72, 52, 92), 5, 61)
    s.poly([(622, 1372), (898, 1372), (898, 1394), (622, 1394)], (205, 185, 95), 4, 62)    # straw cover
    for i, x in enumerate(range(630, 890, 22)):
        s.line([(x, 1374), (x + 12, 1392)], 2, 63 + i, (150, 130, 60), wob=False)
    for r in range(3):                                                                  # ice blocks
        for c in range(4):
            x0, y0 = 626 + c * 68, 1398 + r * 44
            s.poly([(x0, y0), (x0 + 64, y0), (x0 + 64, y0 + 40), (x0, y0 + 40)], (190, 236, 250), 4, 80 + r * 4 + c)
            s.line([(x0 + 8, y0 + 8), (x0 + 22, y0 + 8)], 3, 0, COL["white"], wob=False)
    s.line([(626, 1196), (650, 1196), (650, 1236), (680, 1236), (680, 1276), (710, 1276), (710, 1316),
            (740, 1316), (740, 1356)], 5, 99, (230, 230, 230))                           # stairs down
    # drain + qanat with well shafts
    s.poly([(750, 1562), (770, 1562), (770, 1690), (750, 1690)], (80, 160, 230), 4, 100)
    s.poly([(0, 1690), (790, 1690), (790, 1738), (0, 1738)], (60, 40, 30), 6, 101)
    s.poly([(0, 1702), (790, 1702), (790, 1738), (0, 1738)], (80, 160, 230), 3, 102)
    for k, x in enumerate((60, 330)):
        s.poly([(x, G), (x + 26, G), (x + 26, 1690), (x, 1690)], (60, 40, 30), 5, 103 + k)
    s.line([(390, 1690), (390, G)], 6, 110, (80, 160, 230))                              # feed to the pools
    # presenter + cat stand on the ground (scale reference)
    fig = I.el_figure({"x": 503 / W, "y": (G - I.PIC_TOP) / (I.PIC_BOTTOM - I.PIC_TOP), "size": .24,
                       "pose": "point", "face": "happy"}, 7)
    for sh in (s, fig):
        sh.draw(d, img, 1.0, 9)
    cat = I.Shape()
    I.i_cat(cat, 1035, G - 45, 40, 5)
    cat.draw(d, img, 1.0, 9)
    comps = {
        "shade_wall": [(150, 640), (205, 640), (205, G), (150, G)],
        "basin": [(210, 1148), (480, 1148), (480, G), (210, G)],
        "water": [(222, 1160), (468, 1160), (468, G), (222, G)],
        "dome": oL + oR[::-1],
        "pit": [(588, G), (932, G), (932, 1562), (588, 1562)],
        "ice": [(622, 1372), (898, 1372), (898, 1532), (622, 1532)],
        "qanat": [(0, 1690), (790, 1690), (790, 1738), (0, 1738)],
        "soil": [(0, G), (W, G), (W, H), (0, H)],
        "sun": [(115 + 70 * math.cos(a / 8 * math.tau), 360 + 70 * math.sin(a / 8 * math.tau)) for a in range(8)],
    }
    anchors = {"cat": (1035, G - 95), "vent": (760, 470), "figure": (503, G - 160)}
    return img, comps, anchors


WORLDS = {"yakhchal": yakhchal}


def get_world(name):
    """Built-in world, or app/worlds/<name>.py -> world()."""
    if name in WORLDS:
        return WORLDS[name]()
    import importlib
    return importlib.import_module(f"app.worlds.{name}").world()


# ------------------------------------------------------------------ camera ----------
def ease(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def view(cam):
    """cam (cx, cy, z) -> clamped (x0, y0, z) of the world window."""
    cx, cy, z = cam
    z = max(1.0, z)
    w, h = W / z, H / z
    x0 = min(max(cx - w / 2, 0), W - w)
    y0 = min(max(cy - h / 2, 0), H - h)
    return x0, y0, z


def to_screen(v, p):
    x0, y0, z = v
    return ((p[0] - x0) * z, (p[1] - y0) * z)


# ------------------------------------------------------------------ fx (screen-space overlays) ----------
def dashed_arrow(d, pts, color, t, width=9, speed=140, dash=34, gap=20, head=True, fade_end=False):
    segs = list(zip(pts, pts[1:]))
    total = sum(math.dist(a, b) for a, b in segs) or 1
    off = (t * speed) % (dash + gap)
    pos = -dash + off
    while pos < total:
        a, b = max(0, pos), min(total, pos + dash)
        if b > a:
            alpha = 1 - (a / total) ** 3 if fade_end else 1
            col = tuple(int(c * alpha + 60 * (1 - alpha)) for c in color)
            d.line([point_at(segs, a), point_at(segs, b)], fill=col, width=width)
        pos += dash + gap
    if head and not fade_end:
        (x1, y1), (x2, y2) = pts[-2], pts[-1]
        ang = math.atan2(y2 - y1, x2 - x1)
        L = width * 2.6
        d.polygon([(x2, y2), (x2 - L * math.cos(ang - .45), y2 - L * math.sin(ang - .45)),
                   (x2 - L * math.cos(ang + .45), y2 - L * math.sin(ang + .45))], fill=color, outline=INK)


def point_at(segs, dist):
    for a, b in segs:
        L = math.dist(a, b)
        if dist <= L:
            t = dist / L if L else 0
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        dist -= L
    return segs[-1][1]


def label_card(d, title, sub, box_xy, anchor, p, color):
    """Component label: bold title + smaller technical subtitle, leader line to the component."""
    if p <= 0:
        return
    ft, fs = font(54), font(34)
    tw = max(ft.getlength(title), fs.getlength(sub) if sub else 0) + 44
    th = 74 + (44 if sub else 0)
    x, y = box_xy
    x = min(max(x, 20 + tw / 2), W - 20 - tw / 2)
    k = ease(p * 2.5)
    if anchor:
        ax, ay = anchor
        ex = x - tw / 2 if ax < x - tw / 2 else (x + tw / 2 if ax > x + tw / 2 else ax)
        ey = y - th / 2 if ay < y - th / 2 else (y + th / 2 if ay > y + th / 2 else ay)
        lx, ly = _lerp(ex, ax, k), _lerp(ey, ay, k)
        d.line([(ex, ey), (lx, ly)], fill=INK, width=9)
        d.line([(ex, ey), (lx, ly)], fill=color, width=5)
        if k >= 1:
            d.ellipse([ax - 12, ay - 12, ax + 12, ay + 12], fill=color, outline=INK, width=4)
    sc = .6 + .4 * ease(p * 4)
    bw, bh = tw * sc, th * sc
    d.rounded_rectangle([x - bw / 2, y - bh / 2, x + bw / 2, y + bh / 2], radius=16, fill=(28, 16, 48),
                        outline=color, width=5)
    if sc > .95:
        d.text((x, y - th / 2 + 40), title, font=ft, fill=color, anchor="mm")
        if sub:
            n = int(len(sub) * min(1, max(0, (p - .15) * 3)))
            d.text((x, y + th / 2 - 34), sub[:n], font=fs, fill=(240, 235, 250), anchor="mm")


def dim_marker(d, a, b, text, p, side="right"):
    if p <= 0:
        return
    k = ease(p * 2)
    bx, by = _lerp(a[0], b[0], k), _lerp(a[1], b[1], k)
    d.line([a, (bx, by)], fill=COL["white"], width=5)
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    for (x, y), s in ((a, 1), ((bx, by), -1)):
        nx, ny = -math.sin(ang) * 18, math.cos(ang) * 18
        d.line([(x - nx, y - ny), (x + nx, y + ny)], fill=COL["white"], width=5)
    if k >= 1:
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        f = font(46)
        d.text((mx + 34, my) if side == "right" else (mx - 34, my), text, font=f, fill=COL["white"],
               anchor="lm" if side == "right" else "rm", stroke_width=6, stroke_fill=INK)


def quip(d, anchor, text, p):
    if p <= 0:
        return
    f = font(44)
    tw = f.getlength(text) + 50
    x, y = anchor
    bx = min(max(x - tw / 2 - 60, 20), W - tw - 20)
    by = y - 150
    sc = ease(p * 4)
    d.rounded_rectangle([bx, by, bx + tw * sc, by + 80 * sc], radius=30, fill=COL["white"], outline=INK, width=5)
    if sc >= 1:
        d.polygon([(x - 25, by + 78), (x + 5, by + 78), (x - 5, y - 20)], fill=COL["white"], outline=INK)
        d.line([(x - 23, by + 78), (x + 3, by + 78)], fill=COL["white"], width=6)
        d.text((bx + tw / 2, by + 40), text, font=f, fill=INK, anchor="mm")


def badge(d, text, p):
    if p <= 0:
        return
    f = font(48)
    tw = f.getlength(text) + 50
    x = W - 30 - tw
    d.rounded_rectangle([x, 300, x + tw, 380], radius=40, fill=COL["yellow"], outline=INK, width=5)
    d.text((x + tw / 2, 340), text, font=f, fill=INK, anchor="mm")


def outline(d, pts, color, p, t):
    if p <= 0:
        return
    w = 7 + 3 * math.sin(t * 6)
    d.line(list(pts) + [pts[0]], fill=color, width=int(w), joint="curve")


def subtitle(d, text, lead, speech, t, y=1795):
    chunks = I.sub_chunks(text)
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
    f = font(76)
    x = W / 2 - f.getlength(" ".join(c)) / 2
    for j, w in enumerate(c):
        d.text((x, y), w, font=f, fill=COL["yellow"] if n + j == wi else COL["white"], anchor="lm",
               stroke_width=7, stroke_fill=INK)
        x += f.getlength(w + " ")


# ------------------------------------------------------------------ one beat ----------
def draw_frame(world, beat, cam0, t, seconds, lead, speech):
    """One frame of a beat at time t (also used by the preview tool)."""
    img, comps, anchors = world
    cam1 = beat["cam"]
    fx = beat.get("fx", [])
    k = ease(t / 0.8)
    cam = [_lerp(a, b, k) for a, b in zip(cam0, cam1)]
    cam[2] *= 1 + 0.025 * t / max(seconds, 1)                     # slow push-in keeps it alive
    v = view(cam)
    x0, y0, z = v
    frame = img.crop((int(x0 * SS), int(y0 * SS), int((x0 + W / z) * SS), int((y0 + H / z) * SS))
                     ).resize((W, H), Image.BILINEAR)
    d = ImageDraw.Draw(frame, "RGBA")
    S = lambda p: to_screen(v, p)
    for j, f in enumerate(fx):
        p = (t - f.get("at", 0.3 + 0.45 * j)) / 1.0
        kind = f["type"]
        if p <= 0:
            continue
        if kind == "night":
            d.rectangle([0, 0, W, H], fill=(10, 10, 50, int(110 * min(1, p * 2))))
            rnd = random.Random(1)
            for _ in range(40):
                sx, sy = S((rnd.uniform(0, W), rnd.uniform(0, G - 200)))
                d.ellipse([sx - 3, sy - 3, sx + 3, sy + 3], fill=(255, 245, 200, 220))
        elif kind == "tint":
            c0, c1 = f["from"], f["to"]
            c = tuple(int(_lerp(a, b, ease(p / max(.1, f.get("dur", 2))))) for a, b in zip(c0, c1))
            d.polygon([S(q) for q in comps[f["comp"]]], fill=c, outline=INK)
        elif kind == "highlight":
            outline(d, [S(q) for q in comps[f["comp"]]], COL[f.get("color", "yellow")], p, t)
        elif kind == "arrows":
            for path in f["paths"]:
                dashed_arrow(d, [S(q) for q in path], COL[f.get("color", "sun")], t, width=int(f.get("w", 9)),
                             fade_end=f.get("fade", False))
        elif kind == "dim":
            dim_marker(d, S(f["a"]), S(f["b"]), f["text"], p, f.get("side", "right"))
        elif kind == "badge":
            badge(d, f["text"], p)
    for j, f in enumerate(fx):                                       # cards + quips on top
        p = (t - f.get("at", 0.3 + 0.45 * j)) / 1.0
        if f["type"] == "label":
            anc = f.get("anchor")
            if isinstance(anc, list):
                a = S(anc)
            elif anc in comps:
                a = S(comps_center(comps[anc]))
            else:
                a = S(anchors[anc]) if anc in anchors else None
            label_card(d, f["title"], f.get("sub", ""), f["pos"], a, p, COL[f.get("color", "yellow")])
        elif f["type"] == "quip":
            quip(d, S(anchors["cat"]), f["text"], p)
    head = beat.get("headline", "")
    if head:
        d.rectangle([0, 0, W, 250], fill=(20, 10, 40, 170))
        shown = head[:math.ceil(len(head) * min(1, t / .25))]
        d.text((W / 2, 150), shown, font=font(96), fill=COL["white"], anchor="mm", stroke_width=6, stroke_fill=INK)
    subtitle(d, beat["narration"], lead, speech, t)
    return frame


def render_beat(world, beat, prev_cam, out, seconds, lead, speech, ffmpeg):
    img, comps, anchors = world
    cam0, cam1 = prev_cam or beat["cam"], beat["cam"]
    fx = beat.get("fx", [])
    proc = subprocess.Popen([ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                             "-crf", "20", str(out)], stdin=subprocess.PIPE)
    for n in range(int(seconds * FPS)):
        frame = draw_frame(world, beat, cam0, n / FPS, seconds, lead, speech)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    proc.wait()
    q = next((f for f in fx if f["type"] == "quip"), None)
    return (q.get("at", 0) if q else None)


def comps_center(poly):
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return (sum(xs) / len(xs), sum(ys) / len(ys))


def render_diagram(script, fmt, folder: Path, progress=None):
    from . import render
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "script.json").write_text(json.dumps(script, indent=2), encoding="utf-8")
    world = get_world(script["world"])
    ff = render.ffmpeg_exe()
    beats, starts, parts, t, prev = script["beats"], [], [], 0.0, None
    report = progress or (lambda *a: None)
    for i, b in enumerate(beats):
        report("scenes", i, len(beats))
        speech = render.tts(b["narration"], fmt["voice"], folder / f"s{i}.wav")
        lead = 0.12 if i == 0 else 0.0
        dur = lead + speech + (0.8 if i == len(beats) - 1 else 0.25)
        b["sfx"] = b.get("sfx", "impact" if i == 0 else "none")
        qt = render_beat(world, b, prev, folder / f"scene_{i}.mp4", dur, lead, speech, ff)
        if qt is not None:
            b["gag_t"], b["gag_sfx"] = qt, "pop"
        prev = b["cam"]
        starts.append(t)
        t += dur
        parts.append(f"file 'scene_{i}.mp4'")
    (folder / "list.txt").write_text("\n".join(parts), encoding="utf-8")
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
                    "-c", "copy", "video.mp4"], check=True, capture_output=True, cwd=folder)
    mix = render.mix_audio(beats, starts, t, folder, script.get("title", ""))
    final = folder / "final.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", "video.mp4", "-i", mix.name, "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "160k",
                    "-ar", str(render.SR), "-shortest", "-movflags", "+faststart", final.name],
                   check=True, capture_output=True, cwd=folder)
    return final, t
