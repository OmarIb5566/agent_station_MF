"""Render a hand-written script (data/scripts/*.json) with the explainer engine and queue it as scheduled.
Run: .venv/Scripts/python.exe data/scripts/render_pack.py data/scripts/01-wombat.json"""
import json, sys, time, sqlite3
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app import render, video, diagram

script = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if script.get("engine") == "diagram":   # deck shot plan reads scenes
    script["scenes"] = [{"narration": b["narration"], "headline": b["headline"], "layout": "cutaway"} for b in script["beats"]]
fmt = {"duration": 60, "category": "science", "hook": "why does", "writing": "funny teacher",
       "visual": "stickman", "voice": "am_michael", "source": "owner script"}
c = sqlite3.connect("data/station.db")
cur = c.execute("INSERT INTO videos (ts, title, caption, format, script, status) VALUES (?,?,?,?,?, 'owner_render')",
                (time.time(), script["title"], script["caption"], json.dumps(fmt), json.dumps(script)))
vid = cur.lastrowid
c.commit()
engine = diagram.render_diagram if script.get("engine") == "diagram" else render.render_explainer
path, secs = engine(script, fmt, video.VIDEOS / f"{vid:04d}")
c.execute("UPDATE videos SET status='scheduled', path=?, duration=? WHERE id=?", (str(path), secs, vid))
c.commit()
print("video", vid, path, round(secs, 1))
