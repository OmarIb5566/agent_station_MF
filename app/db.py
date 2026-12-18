"""SQLite storage: agents, task queue, events, review items, ledger, token log."""
import json
import sqlite3
import time
from datetime import date

from .config import DB_PATH
from .rooms import ROOMS

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
  name TEXT PRIMARY KEY, role TEXT, room TEXT,
  task TEXT DEFAULT '', status TEXT DEFAULT 'idle', memory TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT, brief TEXT,
  status TEXT DEFAULT 'queued',          -- queued | rewrite | working | review | passed | blocked | failed
  attempts INTEGER DEFAULT 0, output_path TEXT, summary TEXT, review_reason TEXT,
  image_path TEXT, image_prompt TEXT, day TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, agent TEXT, room TEXT, msg TEXT);
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, room TEXT, title TEXT,
  path TEXT, image_path TEXT, status TEXT DEFAULT 'pending', created REAL);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, room TEXT,
  kind TEXT CHECK(kind IN ('revenue','cost')), amount REAL, note TEXT);
CREATE TABLE IF NOT EXISTS tokens (ts REAL, count INTEGER);
CREATE TABLE IF NOT EXISTS ideas (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, title TEXT, angle TEXT, category TEXT,
  why TEXT, source TEXT, score REAL DEFAULT 0, status TEXT DEFAULT 'new');   -- new | shortlisted | used | dropped
CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, idea_id INTEGER, title TEXT, caption TEXT,
  format TEXT, script TEXT, path TEXT, duration REAL,
  status TEXT DEFAULT 'scripting',   -- scripting | rewrite | rendering | scheduled | published | rejected | failed
  attempts INTEGER DEFAULT 0, review_reason TEXT, published_at REAL, posts TEXT DEFAULT '{}',
  stats TEXT DEFAULT '{}', score REAL, scored_at REAL, owner_reason TEXT);
CREATE TABLE IF NOT EXISTS slots (day TEXT, slot TEXT, video_id INTEGER, PRIMARY KEY(day, slot));
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""

MIGRATIONS = [("reviews", "reason", "TEXT"), ("tasks", "image_pending", "INTEGER DEFAULT 0"),
              ("ledger", "review_id", "INTEGER"), ("videos", "owner_verdict", "TEXT")]


def conn():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init():
    with conn() as c:
        c.executescript(SCHEMA)
        for table, col, typ in MIGRATIONS:
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
            if col not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        for room_id, r in ROOMS.items():
            if r["agent"]:
                c.execute("INSERT OR IGNORE INTO agents(name, role, room) VALUES (?,?,?)",
                          (r["agent"], r["role"], room_id))
        # anything left mid-flight by a crash goes back to the queue
        c.execute("UPDATE tasks SET status='queued' WHERE status='working'")
        c.execute("UPDATE videos SET status='scripting' WHERE status='rendering'")
        c.execute("UPDATE agents SET status='idle', task=''")


def today():
    return date.today().isoformat()


def log(agent, room, msg):
    with conn() as c:
        c.execute("INSERT INTO events(ts, agent, room, msg) VALUES (?,?,?,?)",
                  (time.time(), agent, room, msg[:300]))


def set_agent(name, status, task=None):
    with conn() as c:
        if task is None:
            c.execute("UPDATE agents SET status=? WHERE name=?", (status, name))
        else:
            c.execute("UPDATE agents SET status=?, task=? WHERE name=?", (status, task[:120], name))


def remember(name, note, keep=3):
    with conn() as c:
        row = c.execute("SELECT memory FROM agents WHERE name=?", (name,)).fetchone()
        mem = json.loads(row["memory"]) if row else []
        mem = (mem + [note[:160]])[-keep:]
        c.execute("UPDATE agents SET memory=? WHERE name=?", (json.dumps(mem), name))


def memory(name):
    with conn() as c:
        row = c.execute("SELECT memory FROM agents WHERE name=?", (name,)).fetchone()
        return json.loads(row["memory"]) if row else []


def add_task(room, brief):
    now = time.time()
    with conn() as c:
        cur = c.execute("INSERT INTO tasks(room, brief, day, created, updated) VALUES (?,?,?,?,?)",
                        (room, brief, today(), now, now))
        return cur.lastrowid


def next_task(exclude=()):
    """Oldest task waiting for a worker (rewrites first), skipping paused rooms."""
    marks = ",".join("?" * len(exclude))
    skip = f" AND room NOT IN ({marks})" if exclude else ""
    with conn() as c:
        return c.execute(
            f"SELECT * FROM tasks WHERE status IN ('rewrite','queued'){skip} "
            "ORDER BY status='queued', id LIMIT 1", tuple(exclude)).fetchone()


def update_task(task_id, **fields):
    fields["updated"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE tasks SET {cols} WHERE id=?", (*fields.values(), task_id))


def get_task(task_id):
    with conn() as c:
        return c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()


def tasks_created_today():
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM tasks WHERE day=?", (today(),)).fetchone()[0]


def videos_started_today():
    start = time.mktime(date.today().timetuple())
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM videos WHERE ts>=?", (start,)).fetchone()[0]


def tasks_done_today():
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM tasks WHERE day=? AND status='passed'",
                         (today(),)).fetchone()[0]


def latest_research(n=2):
    with conn() as c:
        rows = c.execute("SELECT summary FROM tasks WHERE room='research' AND status='passed' "
                         "ORDER BY id DESC LIMIT ?", (n,)).fetchall()
        return [r["summary"] for r in rows]


def add_review(task_id, room, title, path, image_path):
    with conn() as c:
        c.execute("INSERT INTO reviews(task_id, room, title, path, image_path, created) "
                  "VALUES (?,?,?,?,?,?)", (task_id, room, title, path, image_path, time.time()))


def add_tokens(n):
    with conn() as c:
        c.execute("INSERT INTO tokens VALUES (?,?)", (time.time(), n))


def tokens_last_hour():
    with conn() as c:
        return c.execute("SELECT COALESCE(SUM(count),0) FROM tokens WHERE ts>?",
                         (time.time() - 3600,)).fetchone()[0]


def ledger_totals():
    with conn() as c:
        rows = c.execute("SELECT kind, COALESCE(SUM(amount),0) s FROM ledger GROUP BY kind").fetchall()
    t = {r["kind"]: r["s"] for r in rows}
    rev, cost = t.get("revenue", 0.0), t.get("cost", 0.0)
    return {"revenue": rev, "cost": cost, "profit": rev - cost}


def pending_review():
    with conn() as c:
        row = c.execute("SELECT id FROM tasks WHERE status='review' ORDER BY id LIMIT 1").fetchone()
        return row["id"] if row else None


def requeue_stuck():
    with conn() as c:
        c.execute("UPDATE tasks SET status='queued' WHERE status='working'")


OUTAGE_MARKS = ("URLError", "10061", "RemoteDisconnected", "ConnectionRefused", "ConnectionReset", "LLMDown")


def requeue_outage_blocked() -> int:
    """Tasks that were blocked only because Ollama was down go back in the queue."""
    cond = " OR ".join("summary LIKE ?" for _ in OUTAGE_MARKS)
    with conn() as c:
        return c.execute(f"UPDATE tasks SET status='queued' WHERE status='blocked' AND ({cond})",
                         tuple(f"%{m}%" for m in OUTAGE_MARKS)).rowcount


# ---------- small key/value store ----------
def kv_get(k, default=None):
    with conn() as c:
        row = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(row["v"]) if row else default


def kv_set(k, v):
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, json.dumps(v)))


# ---------- idea 1: owner taste ----------
def taste(room, n=5):
    """Your recent decisions in a room, as a short text for prompts: the draft title (or the task summary when
    the title is just a section label like 'Niche Name') plus your reason, so approvals carry a signal too."""
    def line(r):
        what = (r["what"] or "")[:110]
        return f"{what} ({r['reason']})" if r["reason"] else what
    q = ("SELECT CASE WHEN lower(r.title) IN ('niche name','pack name','product name','title','service name',"
         "'post title','name','') OR r.title IS NULL THEN t.summary ELSE r.title END what, r.reason FROM reviews r "
         "LEFT JOIN tasks t ON t.id=r.task_id WHERE r.room=? AND r.status=? ORDER BY r.id DESC LIMIT ?")
    with conn() as c:
        good = [line(r) for r in c.execute(q, (room, "approved", n))]
        bad = [line(r) for r in c.execute(q, (room, "rejected", n))]
        if room == "video":
            vq = ("SELECT title what, owner_reason reason FROM videos WHERE owner_verdict=? "
                  "ORDER BY id DESC LIMIT ?")
            good += [line(r) for r in c.execute(vq, ("approved", n))]
            bad += [line(r) for r in c.execute(vq, ("rejected", n))]
            bad += [line(r) for r in c.execute(
                "SELECT title what, owner_reason reason FROM videos WHERE status='rejected' AND owner_reason "
                "IS NOT NULL AND owner_verdict IS NULL ORDER BY id DESC LIMIT ?", (n,))]
    parts = []
    if good:
        parts.append("Owner APPROVED: " + "; ".join(good[:n]))
    if bad:
        parts.append("Owner REJECTED: " + "; ".join(bad[:n]))
    return "\n".join(parts)


# ---------- idea 2: revenue per room ----------
def revenue_by_room():
    with conn() as c:
        rows = c.execute("SELECT room, kind, SUM(amount) s FROM ledger GROUP BY room, kind").fetchall()
    out = {}
    for r in rows:
        d = out.setdefault(r["room"], {"revenue": 0.0, "cost": 0.0})
        d[r["kind"]] = r["s"]
    for d in out.values():
        d["profit"] = d["revenue"] - d["cost"]
    return out
