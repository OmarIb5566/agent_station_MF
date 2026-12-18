"""Cheap check of a cutaway script before the full render (no voice, no video).
Usage: .venv/Scripts/python.exe data/scripts/preview_diagram.py data/scripts/<file>.json
Writes videos/_test/preview_<file>_world.png (components outlined + named) and _beats.png (every beat at t=3.2s)."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from PIL import Image, ImageDraw, ImageFont
from app import diagram as D

src = Path(sys.argv[1])
script = json.loads(src.read_text(encoding="utf-8"))
world = D.get_world(script["world"])
img, comps, anchors = world
out = Path("videos/_test"); out.mkdir(parents=True, exist_ok=True)
f = ImageFont.truetype("C:/Windows/Fonts/bahnschrift.ttf", 30)

# 1) world sheet: every component outlined and named, every anchor dotted
w = img.resize((D.W, D.H))
d = ImageDraw.Draw(w)
for i, (name, poly) in enumerate(comps.items()):
    col = [(255, 80, 80), (80, 255, 120), (80, 160, 255), (255, 220, 60), (255, 120, 255), (60, 255, 255)][i % 6]
    d.line(list(poly) + [poly[0]], fill=col, width=4)
    cx, cy = D.comps_center(poly)
    d.text((cx, cy), name, font=f, fill=col, anchor="mm", stroke_width=4, stroke_fill="black")
for name, (x, y) in anchors.items():
    d.ellipse([x - 8, y - 8, x + 8, y + 8], fill="white", outline="black")
    d.text((x + 12, y), name, font=f, fill="white", anchor="lm", stroke_width=4, stroke_fill="black")
w.resize((540, 960)).save(out / f"preview_{src.stem}_world.png")

# 2) beats sheet
beats, prev, tiles = script["beats"], None, []
for b in beats:
    fr = D.draw_frame(world, b, prev or b["cam"], 3.2, 4.5, 0, 4.2)
    tiles.append(fr.resize((270, 480)))
    prev = b["cam"]
cols = 6
sheet = Image.new("RGB", (cols * 270, ((len(tiles) + cols - 1) // cols) * 500), "white")
for i, t in enumerate(tiles):
    x, y = (i % cols) * 270, (i // cols) * 500
    sheet.paste(t, (x, y + 20))
    ImageDraw.Draw(sheet).text((x + 135, y + 10), str(i + 1), font=f, fill="black", anchor="mm")
sheet.save(out / f"preview_{src.stem}_beats.png")
print(out / f"preview_{src.stem}_world.png", out / f"preview_{src.stem}_beats.png")
