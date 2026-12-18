"""Benchmark: can a local LLM write the drawing code for a cutaway world?
Usage: python data/bench/run_world.py <model> [runs]   -> data/bench/<model>_<n>.py/.png + scores"""
import json, math, re, sys, time, urllib.request, multiprocessing as mp
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from PIL import Image, ImageDraw
from app import illustrate as I

B = Path(__file__).parent
REQUIRED = ["sun", "shade_wall", "basin", "water", "dome", "pit", "ice", "qanat", "soil"]
COL = {"clay": (232,205,150), "clay_dark": (170,140,95), "water": (110,190,240), "ice": (190,236,250),
       "straw": (205,185,95), "dark": (72,52,92), "tunnel": (60,40,30), "sun": (250,214,60),
       "warm_air": (238,165,160), "cool_air": (170,210,238), "grey": (150,150,150), "white": (255,255,255)}
W, H, G, SS = 1080, 1920, 1180, 2


def ask(model, prompt):
    body = {"model": model, "prompt": prompt, "stream": False, "think": False,
            "options": {"num_ctx": 8192, "temperature": 0.3, "num_predict": 4000}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())["response"]


def extract(text):
    m = re.search(r"```(?:python)?\n(.*?)```", text, re.S)
    code = m.group(1) if m else text
    return code[code.find("def draw"):] if "def draw" in code else code


def canvas():
    img = Image.new("RGB", (W * SS, H * SS))
    d = ImageDraw.Draw(img)
    for y in range(G):
        t = y / G
        d.line([(0, y * SS), (W * SS, y * SS)], fill=(int(70 + 55 * t), int(40 + 40 * t), int(130 + 45 * t)), width=SS)
    d.rectangle([0, G * SS, W * SS, H * SS], fill=(165, 120, 80))
    return img, d


def _run(code, q):
    try:
        img, d = canvas()
        s = I.Shape()
        col = lambda c: COL.get(c, c) if isinstance(c, str) else (tuple(c) if c else None)
        api = {"COL": COL, "math": math, "range": range, "len": len, "min": min, "max": max, "abs": abs,
               "int": int, "float": float, "enumerate": enumerate, "zip": zip, "list": list, "round": round,
               "poly": lambda pts, fill=None, *a, **k: s.poly([tuple(p) for p in pts], col(fill), 6, len(s.strokes)),
               "rect": lambda x0, y0, x1, y1, fill=None, *a, **k: s.poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], col(fill), 6, len(s.strokes)),
               "circ": lambda x, y, r, fill=None, *a, **k: s.circ(x, y, r, col(fill), 6, len(s.strokes)),
               "line": lambda pts, w=6, color=None, *a, **k: s.line([tuple(p) for p in pts], w, len(s.strokes), col(color) or I.INK)}
        g = {"__builtins__": {}, **api}
        exec(code, g)
        comps = g["draw"]()
        s.draw(d, img, 1.0, 9)
        img.resize((W, H)).save(q["png"])
        q["comps"] = {k: [list(map(float, p)) for p in v] for k, v in comps.items()}
        q["shapes"] = len(s.strokes)
    except Exception as e:
        q["error"] = f"{type(e).__name__}: {e}"[:300]


def run_code(code, png):
    with mp.Manager() as m:
        q = m.dict({"png": str(png)})
        p = mp.Process(target=_run, args=(code, q))
        p.start(); p.join(60)
        if p.is_alive():
            p.kill(); return {"error": "timeout"}
        return dict(q)


def score(res):
    if "error" in res:
        return {"runs": False, "error": res["error"]}
    c = res.get("comps", {})
    have = [k for k in REQUIRED if k in c]
    def box(k):
        xs, ys = [p[0] for p in c[k]], [p[1] for p in c[k]]
        return min(xs), min(ys), max(xs), max(ys)
    checks = {}
    try:
        checks["dome_above_ground"] = box("dome")[3] <= G + 5 and box("dome")[1] < G - 300
        checks["pit_below_dome"] = box("pit")[1] >= G - 5 and abs((box("pit")[0] + box("pit")[2]) / 2 - (box("dome")[0] + box("dome")[2]) / 2) < 120
        checks["ice_inside_pit"] = box("ice")[0] >= box("pit")[0] - 5 and box("ice")[2] <= box("pit")[2] + 5 and box("ice")[3] <= box("pit")[3] + 5
        checks["wall_left_of_basin"] = box("shade_wall")[2] <= box("basin")[0] + 10
        checks["qanat_underground"] = box("qanat")[1] > G
        checks["in_frame"] = all(0 <= p[0] <= W and 250 <= p[1] <= H for k in have for p in c[k] if k != "soil")
    except Exception as e:
        checks["geometry"] = False
    return {"runs": True, "components": f"{len(have)}/{len(REQUIRED)}", "missing": [k for k in REQUIRED if k not in c],
            "checks": checks, "shapes_drawn": res.get("shapes", 0)}


if __name__ == "__main__":
    model, runs = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 2
    prompt = (B / "world_prompt.txt").read_text(encoding="utf-8")
    tag = model.replace(":", "_")
    for n in range(runs):
        t0 = time.time()
        out = ask(model, prompt)
        code = extract(out)
        (B / f"{tag}_{n}.py").write_text(code, encoding="utf-8")
        res = run_code(code, B / f"{tag}_{n}.png")
        sc = score(res)
        sc["seconds"] = round(time.time() - t0)
        (B / f"{tag}_{n}.json").write_text(json.dumps(sc, indent=1), encoding="utf-8")
        print(model, n, json.dumps(sc))
