"""Operations control: everything the owner can steer from the dashboard, stored in kv `ops`.

- paused rooms         a factory does no new work (publishing slots still run)
- weights              priority multiplier per factory (how often Ultron picks it)
- override             keep working after the daily quota (per factory or all)
- mode "milestone"     factories ignore the daily quota until their money target is reached
- schedule             working hours; outside them only publishing runs
- daily_task_cap       owner override of the config value
- run_now              one-shot "do one job now" requests (in memory, see engine.state)
"""
import time
from datetime import datetime

from . import db
from .config import CFG
from .rooms import ROOMS, WORKER_ROOMS

CONTROL_ROOMS = WORKER_ROOMS + ["video"]

DEFAULTS = {
    "mode": "normal",                 # normal | milestone
    "metric": "revenue",              # revenue | profit
    "after_milestone": "quota",       # quota (back to the daily quota) | pause (stop that factory)
    "collective_target": 0.0,         # 0 = no collective target
    "targets": {},                    # {room: amount}
    "paused": [],
    "weights": {},                    # {room: 0.5..4}
    "override": {"all": False, "rooms": []},
    "schedule": {"enabled": False, "start": "08:00", "stop": "23:00"},
    "daily_task_cap": None,
}

# How each factory works and what it is connected to (shown in the dashboard).
INFO = {
    "command": {
        "how": "Ultron picks the next factory (weighted by revenue and your priority), writes a brief, then "
               "reviews every draft: code prechecks + LLM pass/fail, max 2 rewrites. Also fact-checks video scripts.",
        "stages": ["assign", "worker drafts", "review", "outbox"],
    },
    "research": {
        "how": "Nova reads public trend pages (read-only) and writes a niche note: who buys, evidence, why "
               "underserved, 5 angles. Notes feed the briefs of the four product factories.",
        "stages": ["brief", "drafting", "Ultron review", "your review"],
    },
    "pod": {
        "how": "Forge writes an original t-shirt/mug design: brief, title, 13 tags, listing. The design image "
               "renders on the night shift (01:00-07:00) with SD 1.5.",
        "stages": ["brief", "drafting", "Ultron review", "image (night)", "your review"],
    },
    "services": {
        "how": "Atlas writes an honest freelance offer: deliverables, delivery time, revisions, what is NOT "
               "included, 3 tiers with [PRICE] placeholders.",
        "stages": ["brief", "drafting", "Ultron review", "your review"],
    },
    "content": {
        "how": "Quill writes a 500-800 word blog draft with a disclosure line and [AFFILIATE] placeholders. "
               "No fake reviews or invented test results.",
        "stages": ["brief", "drafting", "Ultron review", "your review"],
    },
    "assets": {
        "how": "Pixel specs a 2D game asset pack: style, 8-12 assets with sizes, genre, store text. A sample "
               "asset image renders on the night shift.",
        "stages": ["brief", "drafting", "Ultron review", "image (night)", "your review"],
    },
    "video": {
        "how": "Reel turns a Scout idea into a short: names the subject, reads Wikipedia/Perplexity, builds a fact "
               "sheet, writes a shot plan with the video-director skill, Ultron fact-checks line by line and "
               "reviews, then it renders (SD images, voice, camera moves, captions, SFX, music) and waits for "
               "a publish slot (09:00 / 15:00 / 21:00).",
        "stages": ["idea", "research", "script", "fact-check", "review", "images", "scenes", "audio mix",
                   "scheduled", "published"],
    },
    "rnd": {
        "how": "Scout finds trending educational ideas (Perplexity or public pages), shortlists the best 4, and "
               "every 6 hours scores published videos to learn the winning format. Controlled with Factory 5.",
        "stages": ["find ideas", "shortlist", "score videos", "learn format"],
    },
    "ledger": {
        "how": "Money you enter by hand on the review page. No agent can write here. Revenue per factory "
               "drives Ultron's priorities and the milestone targets.",
        "stages": [],
    },
}

# Arrows on the station map: (from, to, label)
FLOWS = [
    ("research", "pod", "niche notes"), ("research", "services", "niche notes"),
    ("research", "content", "niche notes"), ("research", "assets", "niche notes"),
    ("rnd", "video", "ideas + winning format"), ("video", "rnd", "views, likes, watch %"),
    ("command", "research", "briefs"), ("command", "pod", "briefs"), ("command", "services", "briefs"),
    ("command", "content", "briefs"), ("command", "assets", "briefs"), ("command", "video", "script review"),
    ("ledger", "command", "revenue weights"),
]


# ---------------- settings ----------------
def settings() -> dict:
    s = dict(DEFAULTS)
    stored = db.kv_get("ops") or {}
    s.update({k: v for k, v in stored.items() if k in DEFAULTS})
    # migrate the earlier quota-override toggle
    old = db.kv_get("cap_override")
    if old and "override" not in stored:
        s["override"] = {"all": bool(old.get("all")), "rooms": list(old.get("rooms", []))}
    return s


def _num(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _hhmm(v, default):
    try:
        h, m = map(int, str(v).split(":"))
        return f"{h:02d}:{m:02d}" if 0 <= h < 24 and 0 <= m < 60 else default
    except ValueError:
        return default


def update(patch: dict) -> dict:
    """Validate and save a partial update from the dashboard. Returns the new settings."""
    s = settings()
    if patch.get("mode") in ("normal", "milestone"):
        s["mode"] = patch["mode"]
    if patch.get("metric") in ("revenue", "profit"):
        s["metric"] = patch["metric"]
    if patch.get("after_milestone") in ("quota", "pause"):
        s["after_milestone"] = patch["after_milestone"]
    if "collective_target" in patch:
        s["collective_target"] = _num(patch["collective_target"], 0, 1e9, 0.0)
    if isinstance(patch.get("targets"), dict):
        s["targets"] = {r: _num(v, 0, 1e9, 0.0) for r, v in patch["targets"].items()
                        if r in CONTROL_ROOMS and _num(v, 0, 1e9, 0.0) > 0}
    if isinstance(patch.get("paused"), list):
        s["paused"] = [r for r in patch["paused"] if r in CONTROL_ROOMS]
    if isinstance(patch.get("weights"), dict):
        s["weights"] = {r: _num(v, 0.25, 4, 1.0) for r, v in patch["weights"].items() if r in WORKER_ROOMS}
    if isinstance(patch.get("override"), dict):
        o = patch["override"]
        s["override"] = {"all": bool(o.get("all")),
                         "rooms": [r for r in o.get("rooms", []) if r in CONTROL_ROOMS]}
    if isinstance(patch.get("schedule"), dict):
        sc = patch["schedule"]
        s["schedule"] = {"enabled": bool(sc.get("enabled")),
                         "start": _hhmm(sc.get("start"), s["schedule"]["start"]),
                         "stop": _hhmm(sc.get("stop"), s["schedule"]["stop"])}
    if "daily_task_cap" in patch:
        v = patch["daily_task_cap"]
        s["daily_task_cap"] = None if v in (None, "", 0) else int(_num(v, 1, 1000, CFG["daily_task_cap"]))
    db.kv_set("ops", s)
    return s


# ---------------- decisions used by the engine ----------------
def cap() -> int:
    return settings()["daily_task_cap"] or CFG["daily_task_cap"]


def in_schedule(s=None) -> bool:
    sc = (s or settings())["schedule"]
    if not sc["enabled"]:
        return True
    now = datetime.now().strftime("%H:%M")
    a, b = sc["start"], sc["stop"]
    return a <= now < b if a < b else (now >= a or now < b)


def money(room=None, metric="revenue") -> float:
    if room is None:
        return db.ledger_totals()[metric]
    return db.revenue_by_room().get(room, {}).get(metric, 0.0)


def milestones(s=None) -> dict:
    """Progress toward every target: {"collective": {...} | None, "rooms": {room: {...}}}."""
    s = s or settings()
    m = s["metric"]
    rev = db.revenue_by_room()
    rooms = {}
    for r, target in s["targets"].items():
        cur = rev.get(r, {}).get(m, 0.0)
        rooms[r] = {"target": target, "current": cur, "reached": cur >= target}
    coll = None
    if s["collective_target"] > 0:
        cur = db.ledger_totals()[m]
        coll = {"target": s["collective_target"], "current": cur, "reached": cur >= s["collective_target"]}
    return {"collective": coll, "rooms": rooms, "metric": m}


def _chasing(room, s, ms) -> bool:
    """In milestone mode: is this factory still working toward a target?"""
    if s["mode"] != "milestone":
        return False
    r = ms["rooms"].get(room)
    if r:
        return not r["reached"]
    c = ms["collective"]
    return bool(c and not c["reached"])


def _done_with_milestone(room, s, ms) -> bool:
    if s["mode"] != "milestone":
        return False
    r = ms["rooms"].get(room)
    if r:
        return r["reached"]
    c = ms["collective"]
    return bool(c and c["reached"])


def paused(room, s=None) -> bool:
    s = s or settings()
    if room in s["paused"]:
        return True
    if s["after_milestone"] == "pause" and _done_with_milestone(room, s, milestones(s)):
        return True
    return False


def forced(room, s=None) -> bool:
    """Ignore the daily quota for this factory (manual override or chasing a milestone)."""
    s = s or settings()
    o = s["override"]
    if o["all"] or room in o["rooms"]:
        return True
    return _chasing(room, s, milestones(s))


def weight(room, s=None) -> float:
    return (s or settings())["weights"].get(room, 1.0)


# ---------------- dashboard summary ----------------
def summary() -> dict:
    s = settings()
    ms = milestones(s)
    return {
        "settings": s, "milestones": ms, "in_schedule": in_schedule(s), "cap": cap(),
        "paused": {r: paused(r, s) for r in CONTROL_ROOMS},
        "forced": {r: forced(r, s) for r in CONTROL_ROOMS},
        "control_rooms": CONTROL_ROOMS, "flows": FLOWS, "info": INFO,
        "today": today_by_room(),
    }


def today_by_room() -> dict:
    """Per factory today: created, passed, failed, in progress, waiting for your review."""
    out = {r: {"created": 0, "passed": 0, "failed": 0, "active": 0, "your_review": 0} for r in ROOMS}
    with db.conn() as c:
        for r in c.execute("SELECT room, status, COUNT(*) n FROM tasks WHERE day=? GROUP BY room, status",
                           (db.today(),)):
            d = out.setdefault(r["room"], {"created": 0, "passed": 0, "failed": 0, "active": 0, "your_review": 0})
            d["created"] += r["n"]
            if r["status"] == "passed":
                d["passed"] += r["n"]
            elif r["status"] in ("failed", "blocked"):
                d["failed"] += r["n"]
            else:
                d["active"] += r["n"]
        for r in c.execute("SELECT room, COUNT(*) n FROM reviews WHERE status='pending' GROUP BY room"):
            out.setdefault(r["room"], {"created": 0, "passed": 0, "failed": 0, "active": 0, "your_review": 0})
            out[r["room"]]["your_review"] = r["n"]
        start = time.mktime(datetime.now().date().timetuple())
        for r in c.execute("SELECT status, COUNT(*) n FROM videos WHERE ts>=? GROUP BY status", (start,)):
            d = out["video"]
            d["created"] += r["n"]
            if r["status"] in ("scheduled", "published"):
                d["passed"] += r["n"]
            elif r["status"] in ("failed", "rejected"):
                d["failed"] += r["n"]
            else:
                d["active"] += r["n"]
        out["video"]["your_review"] = c.execute("SELECT COUNT(*) FROM videos WHERE status='scheduled'").fetchone()[0]
    return out
