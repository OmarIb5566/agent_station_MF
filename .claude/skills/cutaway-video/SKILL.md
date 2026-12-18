---
name: cutaway-video
description: Make a technical cutaway explainer video for Agent Station (Reel factory) - a code-drawn, labeled cross-section of a structure or machine, camera zooms between its components, stick figure + sarcastic cat. Use when the owner asks for a cutaway / technical / engineering / science video, gives a topic or a ChatGPT production script for one, or wants a new "world" drawn.
---

# Cutaway video (Agent Station, Reel factory)

Owner-approved exception to the "local LLM only" rule: Claude writes the drawing code + beats for each cutaway video,
because local models (qwen3:8b, gemma4:e4b) failed the benchmark (`data/bench/compare.png`). Everything else stays local
(Kokoro voice, ffmpeg, rendering). Keep each video in a FRESH, focused session: long chats re-read history and burn usage.

Reference implementation (read it, don't reinvent): `app/diagram.py` - `yakhchal()` world + engine, and
`data/scripts/02b-yakhchal-technical.json` (beats). Finished example: `videos/0023/final.mp4`.

## Steps
1. **Facts first.** From the owner's script or Wikipedia: list 4-6 verifiable facts with numbers. Never invent
   measurements; say "about" / "where available" when sources hedge. Put them in the JSON `facts`.
2. **Write the world**: `app/worlds/<topic>.py` with `def world()` (contract below). One continuous cross-section,
   every component visible with clear boundaries, proportions roughly to scale (state the px-per-metre you chose).
3. **Write the beats**: `data/scripts/<NN>-<topic>.json` (schema below). 12-16 beats, 11-18 words each, ~70-75 s.
4. **Preview, look, fix** (cheap, no audio):
   `.venv/Scripts/python.exe data/scripts/preview_diagram.py data/scripts/<file>.json`
   Read `videos/_test/preview_<file>_world.png` (components outlined + named) and `_beats.png` (every beat at t=3.2s).
   Check: labels don't cover what they explain, nothing under the headline bar (y<250) or subtitles (y>1740 on screen),
   arrows point the right way, camera frames the component. Usually 1-2 fix rounds.
5. **Render + queue in the deck** (background, ~1 min per 10 s of video):
   `.venv/Scripts/python.exe data/scripts/render_pack.py data/scripts/<file>.json` -> `videos/<id>/final.mp4`, status scheduled.
6. Send the video to the owner. Minimal words.

## World contract (`app/worlds/<name>.py`)
```python
from PIL import Image, ImageDraw
from app import illustrate as I
from app.diagram import W, H, SS, COL, _lerp   # canvas 1080x1920 logical, drawn at SS=2
def world():
    img = Image.new("RGB", (W * SS, H * SS)); d = ImageDraw.Draw(img)
    # background: paint with d.* at SS scale (multiply coords by SS)
    s = I.Shape()                # hand-drawn ink: s.poly(pts, fill, w, seed) s.circ(x,y,r,fill,w,seed,ry=) s.line(pts,w,seed,color,wob=)
    ...                          # logical coords; y grows DOWN
    s.draw(d, img, 1.0, 9)       # commit the ink
    fig = I.el_figure({"x": X / W, "y": (GROUND - I.PIC_TOP) / (I.PIC_BOTTOM - I.PIC_TOP), "size": .24, "pose": "point"}, 7)
    fig.draw(d, img, 1.0, 9)     # presenter = scale reference; cat: I.i_cat(shape, x, ground - 45, 40, 5)
    comps = {"name": [(x, y), ...]}          # outline polygon per component (labels/highlights aim at these)
    anchors = {"cat": (x, y), "vent": (x, y)}  # points; "cat" is REQUIRED (quips attach to it)
    return img, comps, anchors
```
Style: purple sky gradient, cream/beige materials (`COL`-like tones (232,205,150)), cyan water/ice, yellow sun, warm
pink vs cool blue air, soil strata with grain. Show thickness (walls as two edges + course lines), use cutaway
interiors. No text in the world (labels come from fx). Keep the structure between y=300 and y=1700.

## Beat schema (script JSON)
```json
{"engine": "diagram", "world": "<name>", "title": "...", "caption": "... #tags", "hook_text": "...",
 "facts": ["..."],
 "beats": [{"narration": "one spoken line", "headline": "01  COMPONENT", "cam": [cx, cy, zoom], "sfx": "whoosh|impact|none",
            "fx": [ {"type": "...", "at": seconds, ...} ]}]}
```
- `cam`: world point to centre + zoom (1 = whole canvas, 2.6 = close-up). Camera eases from the previous beat's cam.
- fx types (all take `at` = start time in the beat):
  - `label` title, sub, pos [screen x,y], anchor (comp name | anchor name | [world x,y] | null), color sun/heat/cold/water/air/yellow
  - `arrows` color, paths [[world pts]...], w, fade (true = heat that dies inside a wall)
  - `dim` a, b (world), text, side right|left - dimension marker
  - `highlight` comp, color - pulsing outline
  - `tint` comp, from, to, dur - recolour (water -> ice)
  - `night` - dark overlay + stars; `badge` text - pill top-right (WINTER, CLEAR NIGHT)
  - `quip` text - cat speech bubble (max ~4 words), plays a pop SFX
- `pos` is SCREEN space (1080x1920): keep labels between y=300 and y=1650.

## Story bar (what "good" looks like)
Hook question -> wrong obvious answer -> numbered components (01, 02...) each explained by what it physically does ->
"Wait..." twist -> one big number -> payoff that answers the hook. 3-4 cat quips. A viewer can pause any frame, read
the labels and understand that component. Accuracy notes from the owner's script are hard rules.
