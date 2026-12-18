"""FastAPI server: dashboard, review queue, ledger, live WebSocket. Binds to 127.0.0.1 only."""
import asyncio
import json
import shutil
import time
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, engine, ops, social, video
from .config import CFG, OUTBOX, READY, ROOT
from .rooms import ROOMS

STATIC = ROOT / "static"


@asynccontextmanager
async def lifespan(app):
    db.init()
    task = asyncio.create_task(engine.loop())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/outbox", StaticFiles(directory=OUTBOX), name="outbox")
app.mount("/ready", StaticFiles(directory=READY), name="ready")


def snapshot():
    with db.conn() as c:
        agents = [dict(r) for r in c.execute("SELECT name, role, room, task, status FROM agents")]
        events = [dict(r) for r in c.execute("SELECT ts, agent, room, msg FROM events ORDER BY id DESC LIMIT 40")]
        pending = c.execute("SELECT COUNT(*) FROM reviews WHERE status='pending'").fetchone()[0]
    return {
        "agents": agents, "events": events, "review_pending": pending,
        "ledger": db.ledger_totals(), "done_today": db.tasks_done_today(),
        "created_today": db.tasks_created_today(), "cap": ops.cap(),
        "model": CFG["model"], "tokens_hour": db.tokens_last_hour(),
        "rooms": {k: v["name"] for k, v in ROOMS.items()},
        "revenue_by_room": db.revenue_by_room(),
        "video": video_summary(),
        "ops": ops.summary(), "current": current_work(),
        "state": engine.state, "ts": time.time(),
    }


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/review")
def review_page():
    return FileResponse(STATIC / "review.html")


@app.get("/deck")
def deck_page():
    return FileResponse(STATIC / "deck.html")


@app.get("/api/state")
def state():
    return snapshot()


@app.websocket("/ws")
async def ws(sock: WebSocket):
    await sock.accept()
    try:
        while True:
            await sock.send_json(snapshot())
            engine.changed.clear()
            try:
                await asyncio.wait_for(engine.changed.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass
    except (WebSocketDisconnect, RuntimeError):
        pass


# ---------- operations (management controls) ----------
TASK_STAGE = {"queued": 0, "rewrite": 1, "working": 1, "review": 2, "passed": 3}
VIDEO_STAGE = {"scripting": 2, "rewrite": 2, "rendering": 5, "scheduled": 8, "published": 9}


def current_work():
    """What each factory is doing right now, as a stage index into ops.INFO[room]["stages"]."""
    out = {}
    with db.conn() as c:
        for r in c.execute("SELECT id, room, brief, status, attempts, image_pending FROM tasks "
                           "WHERE status IN ('queued','rewrite','working','review') ORDER BY id"):
            if r["room"] in out:
                continue
            out[r["room"]] = {"id": r["id"], "label": r["brief"][:90], "status": r["status"],
                              "stage": TASK_STAGE.get(r["status"], 0), "attempts": r["attempts"]}
        v = c.execute("SELECT id, title, status, attempts FROM videos WHERE status IN "
                      "('scripting','rewrite','rendering') ORDER BY id LIMIT 1").fetchone()
    if v:
        out["video"] = {"id": v["id"], "label": v["title"], "status": v["status"],
                        "stage": VIDEO_STAGE.get(v["status"], 0), "attempts": v["attempts"]}
    live = engine.state["progress"].get("video")
    if live:
        stages = ops.INFO["video"]["stages"]
        w = out.setdefault("video", {"id": live["id"], "label": "", "status": live["stage"], "attempts": 0})
        w["stage"] = stages.index(live["stage"]) if live["stage"] in stages else w.get("stage", 0)
        w["detail"] = live["stage"] + (f" {live['done'] + 1}/{live['total']}" if live.get("total") else "")
        w["frac"] = (live["done"] / live["total"]) if live.get("total") else None
    return out


class OpsPatch(BaseModel):
    mode: str | None = None
    metric: str | None = None
    after_milestone: str | None = None
    collective_target: float | None = None
    targets: dict | None = None
    paused: list | None = None
    weights: dict | None = None
    override: dict | None = None
    schedule: dict | None = None
    daily_task_cap: int | None = None
    note: str | None = Field(default=None, max_length=120)   # what changed, for the event log


@app.get("/api/ops")
def ops_get():
    return ops.summary()


@app.post("/api/ops")
def ops_set(body: OpsPatch):
    patch = body.model_dump(exclude_none=True, exclude={"note"})
    if "daily_task_cap" in body.model_fields_set and body.daily_task_cap is None:
        patch["daily_task_cap"] = None
    ops.update(patch)
    db.log("you", "command", f"operations: {body.note or ', '.join(patch) or 'saved'}")
    engine.notify()
    return ops.summary()


@app.post("/api/room/{room}/run")
def run_now(room: str):
    if room not in ops.CONTROL_ROOMS:
        raise HTTPException(400, "this station can't be started by hand")
    if room not in engine.state["run_now"]:
        engine.state["run_now"].append(room)
    engine.notify()
    return {"queued": engine.state["run_now"]}


@app.get("/api/room/{room}")
def room_detail(room: str):
    """Everything about one factory for the detail drawer."""
    if room not in ROOMS:
        raise HTTPException(404)
    r = ROOMS[room]
    summ = ops.summary()
    with db.conn() as c:
        events = [dict(e) for e in c.execute(
            "SELECT ts, agent, msg FROM events WHERE room=? ORDER BY id DESC LIMIT 25", (room,))]
        if room == "video":
            recent = [dict(x) for x in c.execute(
                "SELECT id, title, status, duration, review_reason AS note, ts FROM videos ORDER BY id DESC LIMIT 8")]
        elif room == "rnd":
            recent = [dict(x) for x in c.execute(
                "SELECT id, title, status, score, category AS note, ts FROM ideas ORDER BY id DESC LIMIT 12")]
        elif room == "command":
            recent = [dict(x) for x in c.execute(
                "SELECT r.id, r.title, r.status, r.room AS note, r.created AS ts FROM reviews r "
                "ORDER BY r.id DESC LIMIT 8")]
        elif room == "ledger":
            recent = [dict(x) for x in c.execute(
                "SELECT id, note AS title, kind AS status, amount, room AS note, ts FROM ledger ORDER BY id DESC LIMIT 10")]
        else:
            recent = [dict(x) for x in c.execute(
                "SELECT id, title, status, reason AS note, created AS ts FROM reviews WHERE room=? "
                "ORDER BY id DESC LIMIT 8", (room,))]
        totals = {k: v for k, v in c.execute(
            "SELECT status, COUNT(*) FROM tasks WHERE room=? GROUP BY status", (room,)).fetchall()}
        approved = c.execute("SELECT COUNT(*) FROM reviews WHERE room=? AND status='approved'", (room,)).fetchone()[0]
        rejected = c.execute("SELECT COUNT(*) FROM reviews WHERE room=? AND status='rejected'", (room,)).fetchone()[0]
    agent = None
    if r.get("agent"):
        with db.conn() as c:
            a = c.execute("SELECT name, role, status, task, memory FROM agents WHERE name=?", (r["agent"],)).fetchone()
            agent = dict(a) if a else None
    flows_in = [(a, lbl) for a, b, lbl in ops.FLOWS if b == room]
    flows_out = [(b, lbl) for a, b, lbl in ops.FLOWS if a == room]
    return {
        "id": room, "name": r["name"], "agent": agent, "info": ops.INFO.get(room, {}),
        "flows_in": flows_in, "flows_out": flows_out,
        "controllable": room in ops.CONTROL_ROOMS,
        "paused": summ["paused"].get(room, False), "forced": summ["forced"].get(room, False),
        "manual_pause": room in summ["settings"]["paused"],
        "manual_override": summ["settings"]["override"]["all"] or room in summ["settings"]["override"]["rooms"],
        "weight": summ["settings"]["weights"].get(room, 1.0),
        "milestone": summ["milestones"]["rooms"].get(room), "metric": summ["milestones"]["metric"],
        "money": db.revenue_by_room().get(room, {"revenue": 0, "cost": 0, "profit": 0}),
        "today": summ["today"].get(room, {}), "all_time": {"tasks": totals, "approved": approved, "rejected": rejected},
        "current": current_work().get(room), "recent": recent, "events": events,
        "queued_run": room in engine.state["run_now"],
        "video": video_summary() if room in ("video", "rnd") else None,
    }


@app.post("/api/pause")
def pause():
    engine.state["paused"] = not engine.state["paused"]
    engine.notify()
    return {"paused": engine.state["paused"]}


# ---------- review queue ----------
@app.get("/api/reviews")
def reviews(status: str = "pending"):
    with db.conn() as c:
        rows = c.execute("SELECT * FROM reviews WHERE status=? ORDER BY id DESC LIMIT 200", (status,))
        return [dict(r) for r in rows]


def _item(rid):
    with db.conn() as c:
        row = c.execute("SELECT * FROM reviews WHERE id=?", (rid,)).fetchone()
    if not row:
        raise HTTPException(404)
    return dict(row)


@app.get("/api/review/{rid}")
def review_item(rid: int):
    item = _item(rid)
    path = ROOT / item["path"]
    item["content"] = path.read_text(encoding="utf-8") if path.exists() else ""
    with db.conn() as c:
        t = c.execute("SELECT brief, summary, attempts, review_reason, image_prompt, created, updated "
                      "FROM tasks WHERE id=?", (item["task_id"],)).fetchone()
    item["task"] = dict(t) if t else {}
    item["deliverable"] = ROOMS.get(item["room"], {}).get("deliverable", "")
    return item


# ---------- review deck: one room at a time, built for a big backlog ----------
DECK_ROOMS = [k for k, r in ROOMS.items() if r.get("worker")]


@app.get("/api/deck")
def deck_summary():
    with db.conn() as c:
        rows = c.execute("SELECT room, status, COUNT(*) n FROM reviews GROUP BY room, status").fetchall()
        vrows = c.execute("SELECT COALESCE(owner_verdict, status) s, COUNT(*) n FROM videos "
                          "WHERE status IN ('scheduled','published','rejected') GROUP BY s").fetchall()
    counts = {k: {"pending": 0, "approved": 0, "rejected": 0, "archived": 0} for k in DECK_ROOMS}
    for r in rows:
        if r["room"] in counts:
            counts[r["room"]][r["status"]] = r["n"]
    v = {r["s"]: r["n"] for r in vrows}
    counts["video"] = {"pending": v.get("scheduled", 0), "approved": v.get("approved", 0),
                       "rejected": v.get("rejected", 0), "archived": v.get("published", 0)}
    return {
        "rooms": [{"id": k, "name": ROOMS[k]["name"], "agent": ROOMS[k]["agent"], "counts": counts[k],
                   "taste": db.taste(k, CFG["taste_examples"])} for k in DECK_ROOMS + ["video"]],
        "taste_examples": CFG["taste_examples"],
    }


@app.get("/api/deck/{room}")
def deck_list(room: str, status: str = "pending", order: str = "newest", q: str = "",
              limit: int = 60, offset: int = 0):
    if room not in DECK_ROOMS:
        raise HTTPException(404)
    sort = {"newest": "r.id DESC", "oldest": "r.id ASC", "random": "RANDOM()"}.get(order, "r.id DESC")
    where, args = "r.room=? AND r.status=?", [room, status]
    if q.strip():
        where += " AND (r.title LIKE ? OR t.brief LIKE ? OR t.summary LIKE ?)"
        args += [f"%{q.strip()}%"] * 3
    with db.conn() as c:
        total = c.execute(f"SELECT COUNT(*) FROM reviews r LEFT JOIN tasks t ON t.id=r.task_id WHERE {where}",
                          args).fetchone()[0]
        rows = c.execute(f"SELECT r.id, r.title, r.created, r.reason, r.image_path, t.summary, t.attempts "
                         f"FROM reviews r LEFT JOIN tasks t ON t.id=r.task_id WHERE {where} ORDER BY {sort} "
                         f"LIMIT ? OFFSET ?", args + [max(1, min(limit, 200)), max(0, offset)]).fetchall()
    return {"total": total, "items": [dict(r) for r in rows]}


class Archive(BaseModel):
    keep: int = Field(default=20, ge=0, le=10_000)


@app.post("/api/deck/{room}/archive")
def deck_archive(room: str, body: Archive):
    """Set aside the old pending backlog (status 'archived'). Files stay in outbox; it teaches Ultron nothing."""
    if room not in DECK_ROOMS:
        raise HTTPException(404)
    with db.conn() as c:
        keep = [r["id"] for r in c.execute("SELECT id FROM reviews WHERE room=? AND status='pending' "
                                           "ORDER BY id DESC LIMIT ?", (room, body.keep))]
        marks = ",".join("?" * len(keep)) or "NULL"
        n = c.execute(f"UPDATE reviews SET status='archived' WHERE room=? AND status='pending' "
                      f"AND id NOT IN ({marks})", [room] + keep).rowcount
    db.log("you", room, f"archived {n} old drafts (kept newest {body.keep})")
    engine.notify()
    return {"ok": True, "archived": n}


@app.post("/api/deck/{room}/unarchive")
def deck_unarchive(room: str):
    if room not in DECK_ROOMS:
        raise HTTPException(404)
    with db.conn() as c:
        n = c.execute("UPDATE reviews SET status='pending' WHERE room=? AND status='archived'", (room,)).rowcount
    engine.notify()
    return {"ok": True, "restored": n}


class Edit(BaseModel):
    content: str = Field(max_length=200_000)


@app.post("/api/review/{rid}/edit")
def edit(rid: int, body: Edit):
    item = _item(rid)
    if item["status"] != "pending":
        raise HTTPException(400, "only pending items can be edited")
    (ROOT / item["path"]).write_text(body.content, encoding="utf-8")
    db.log("you", item["room"], f"edited review item {rid}")
    return {"ok": True}


def _move(item, base, copy):
    dest = base / item["room"]
    dest.mkdir(parents=True, exist_ok=True)
    new = {}
    for key in ("path", "image_path"):
        if item[key] and (ROOT / item[key]).exists():
            target = dest / (ROOT / item[key]).name
            (shutil.copy2 if copy else shutil.move)(str(ROOT / item[key]), str(target))
            new[key] = str(target.relative_to(ROOT).as_posix())
    return new


class Decision(BaseModel):
    reason: str = Field(default="", max_length=300)


@app.post("/api/review/{rid}/{action}")
def decide(rid: int, action: str, body: Decision | None = None):
    reason = (body.reason if body else "").strip()
    if action not in ("approve", "reject"):
        raise HTTPException(400)
    item = _item(rid)
    if item["status"] not in ("pending", "archived"):
        raise HTTPException(400, "already decided")
    if action == "approve":
        new = _move(item, READY, copy=True)   # outbox keeps the original, ready_to_publish gets a copy
        status = "approved"
    else:
        new = _move(item, OUTBOX / "_rejected", copy=False)
        status = "rejected"
    with db.conn() as c:
        c.execute("UPDATE reviews SET status=?, reason=?, path=COALESCE(?, path), "
                  "image_path=COALESCE(?, image_path) WHERE id=?",
                  (status, reason or None, new.get("path") if action == "reject" else None,
                   new.get("image_path") if action == "reject" else None, rid))
    db.log("you", item["room"], f"{status} review item {rid}" + (f": {reason}" if reason else ""))
    engine.notify()
    return {"ok": True, "status": status}


# ---------- ledger (only you write here, agents have no code path to it) ----------
class Entry(BaseModel):
    room: str
    kind: str = Field(pattern="^(revenue|cost)$")
    amount: float = Field(ge=0, le=1_000_000)
    note: str = Field(default="", max_length=200)
    review_id: int | None = None


@app.get("/api/ledger")
def ledger():
    with db.conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM ledger ORDER BY id DESC LIMIT 200")]
    return {"entries": rows, "totals": db.ledger_totals()}


@app.post("/api/ledger")
def add_entry(e: Entry):
    if e.room not in ROOMS:
        raise HTTPException(400, "unknown room")
    with db.conn() as c:
        c.execute("INSERT INTO ledger(ts, room, kind, amount, note, review_id) VALUES (?,?,?,?,?,?)",
                  (time.time(), e.room, e.kind, e.amount, e.note, e.review_id))
    engine.notify()
    return {"ok": True}



# ---------- video factory ----------
def video_summary():
    with db.conn() as c:
        counts = {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM videos GROUP BY status")}
        ideas = c.execute("SELECT COUNT(*) FROM ideas WHERE status='shortlisted'").fetchone()[0]
    now = time.time()
    upcoming = [t for _, _, t in video._slot_times() if t > now]
    return {
        "counts": counts, "ideas": ideas, "best": video.best_format(),
        "locked": db.kv_get("locked_format") is not None,
        "scored": len(video.scored_videos()),
        "next_slot": min(upcoming) if upcoming else None,
        "connected": social.connected(CFG["platforms"]),
        "paused": bool(CFG["publishing_paused"] or db.kv_get("publishing_paused", False)),
    }


@app.get("/api/videos")
def videos(status: str = "scheduled"):
    with db.conn() as c:
        rows = c.execute("SELECT id, ts, title, caption, format, duration, status, review_reason, posts, stats, "
                         "score, published_at FROM videos WHERE status=? ORDER BY id DESC LIMIT 100", (status,))
        return [dict(r) for r in rows]


@app.get("/api/deck_videos")
def deck_videos(status: str = "pending"):
    where = {"pending": "status='scheduled' AND owner_verdict IS NULL",
             "approved": "owner_verdict='approved'",
             "rejected": "(status='rejected' OR owner_verdict='rejected')",
             "archived": "status='published'"}.get(status, "status='scheduled'")
    with db.conn() as c:
        rows = c.execute(f"SELECT id, ts, title, duration, status, owner_reason, owner_verdict FROM videos "
                         f"WHERE {where} ORDER BY id DESC LIMIT 100").fetchall()
    return {"total": len(rows), "items": [dict(r) for r in rows]}


@app.get("/api/deck_video/{vid}")
def deck_video(vid: int):
    with db.conn() as c:
        row = c.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
    if not row:
        raise HTTPException(404)
    v = dict(row)
    for k in ("script", "format", "stats", "posts"):
        try:
            v[k] = json.loads(v[k]) if v[k] else {}
        except (TypeError, ValueError):
            v[k] = {}
    v["facts"] = db.kv_get(f"facts:{vid}", {})
    v["has_file"] = bool(v["path"] and Path(v["path"]).exists())
    return v


@app.post("/api/video/{vid}/approve")
def video_approve(vid: int, body: Decision | None = None):
    reason = (body.reason if body else "").strip()
    with db.conn() as c:
        if not c.execute("SELECT 1 FROM videos WHERE id=?", (vid,)).fetchone():
            raise HTTPException(404)
        c.execute("UPDATE videos SET owner_verdict='approved', owner_reason=? WHERE id=?", (reason or None, vid))
    db.log("you", "video", f"approved video #{vid}" + (f": {reason}" if reason else ""))
    engine.notify()
    return {"ok": True}


@app.get("/api/video/{vid}/file")
def video_file(vid: int):
    with db.conn() as c:
        row = c.execute("SELECT path FROM videos WHERE id=?", (vid,)).fetchone()
    if not row or not row["path"] or not Path(row["path"]).exists():
        raise HTTPException(404)
    return FileResponse(row["path"], media_type="video/mp4")


@app.post("/api/video/{vid}/reject")
def video_reject(vid: int, body: Decision | None = None):
    reason = (body.reason if body else "").strip()
    with db.conn() as c:
        row = c.execute("SELECT status FROM videos WHERE id=?", (vid,)).fetchone()
        if not row or row["status"] != "scheduled":
            raise HTTPException(400, "only scheduled videos can be pulled")
        c.execute("UPDATE videos SET status='rejected', owner_verdict='rejected', owner_reason=? WHERE id=?",
                  (reason or None, vid))
    db.log("you", "video", f"pulled video #{vid}" + (f": {reason}" if reason else ""))
    engine.notify()
    return {"ok": True}


@app.post("/api/publishing")
def toggle_publishing():
    db.kv_set("publishing_paused", not db.kv_get("publishing_paused", False))
    engine.notify()
    return {"paused": db.kv_get("publishing_paused")}
