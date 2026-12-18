"""The agent loop: Ultron assigns, a worker writes, Ultron reviews. One model call at a time."""
import asyncio
import re
import shutil
import traceback

import time
from datetime import datetime

from . import comfy, db, llm, ops, video, web
from .config import CFG, DATA, OUTBOX, READY, ROOT
from .rooms import ROOMS, RULES, WORKER_ROOMS

DRAFTS = DATA / "drafts"

state = {"paused": False, "directing": None, "image_busy": False, "llm_ok": False,
         "comfy_ok": False, "note": "", "run_now": [], "progress": {}}
changed = asyncio.Event()


def notify():
    changed.set()


def event(agent, room, msg):
    db.log(agent, room, msg)
    notify()


async def ask(system, user, num_predict=None, temperature=0.7):
    """One LLM call in a thread so the web server stays responsive."""
    text, tokens = await asyncio.to_thread(llm.chat, system, user, num_predict, temperature)
    db.add_tokens(tokens)
    return text


def slug(s, n=40):
    s = re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")
    return (s[:n].strip("-") or "item")


LABELS = {"niche name", "pack name", "product name", "title", "service name", "post title", "name", "summary"}


def draft_title(content, fallback):
    """Title for the review queue. Skips section labels like '## Niche Name' and uses the line under them."""
    lines = [l.strip() for l in content.strip().splitlines() if l.strip()]
    for i, line in enumerate(lines[:6]):
        text = line.lstrip("#").strip().strip("*").strip()
        if text.lower().rstrip(":") in LABELS:
            if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                return lines[i + 1].strip("*# ").strip()[:100]
            continue
        if text:
            return text[:100]
    return (fallback or "")[:100]


# ---------- Ultron: assign ----------
async def ultron_assign(room_id):
    room = ROOMS[room_id]
    state["directing"] = room_id
    db.set_agent("Ultron", "assigning", f"Brief for {room['name']}")
    notify()
    recent = "; ".join(db.memory(room["agent"])) or "none"
    research = " | ".join(db.latest_research()) or "none yet"
    taste = db.taste(room_id, CFG["taste_examples"])
    user = (f"Room: {room['name']}. Job: {room['task_hint']}.\n"
            f"Recent work here (do not repeat): {recent}\n"
            + (f"{taste}\nAim for what the owner approved, avoid what they rejected.\n" if taste else "")
            + f"Latest research notes: {research}\n"
            f"The brief MUST be for exactly this product type: {room['task_hint']}. "
            "Use a research note only if it fits that product type, otherwise pick a fresh theme. "
            'Write ONE specific task brief, max 40 words. JSON: {"brief":"..."}')
    brief = room["task_hint"]
    try:
        obj = llm.parse_json(await ask("You are Ultron, manager of an online business station. "
                                       "Reply with JSON only.", user))
        if isinstance(obj.get("brief"), str) and len(obj["brief"]) > 10:
            brief = obj["brief"].strip()[:400]
    except Exception as e:
        event("Ultron", room_id, f"brief fallback ({type(e).__name__})")
    tid = db.add_task(room_id, brief)
    db.set_agent("Ultron", "directing", f"#{tid} -> {room['name']}")
    event("Ultron", room_id, f"assigned #{tid} to {room['agent']}: {brief[:90]}")


# ---------- Worker ----------
def validate(obj, needs_image):
    """Strict check of the worker reply. Returns cleaned dict or raises ValueError."""
    if obj.get("status") not in ("done", "blocked"):
        raise ValueError("status must be done or blocked")
    if not isinstance(obj.get("summary"), str) or not obj["summary"].strip():
        raise ValueError("summary missing")
    if obj["status"] == "done":
        if not isinstance(obj.get("output_path"), str):
            raise ValueError("output_path missing")
        content = obj.get("content")
        if not isinstance(content, str) or len(content.strip()) < 200:
            raise ValueError("content missing or too short")
        if needs_image and not isinstance(obj.get("image_prompt"), str):
            obj["image_prompt"] = ""
    return obj


async def run_worker(task):
    room_id, room = task["room"], ROOMS[task["room"]]
    agent = room["agent"]
    attempt = task["attempts"] + 1
    db.update_task(task["id"], status="working", attempts=attempt)
    db.set_agent(agent, "working", f"#{task['id']} {task['brief']}")
    event(agent, room_id, f"started #{task['id']} (attempt {attempt})")

    context = ""
    if room_id == "research":
        lines = [f"- {u}: {await asyncio.to_thread(web.fetch_text, u)}" for u in CFG["research_sources"]]
        context = "Public source excerpts:\n" + "\n".join(lines)
    rewrite = (f"Your last version was REJECTED by Ultron: {task['review_reason']}. Fix that.\n"
               if task["status"] == "rewrite" and task["review_reason"] else "")
    img = ',"image_prompt":"short visual prompt"' if room["images"] else ""
    schema = ('{"status":"done|blocked","output_path":"short-name.md","summary":"one line",'
              f'"content":"full markdown"{img}}}')
    system = f"You are {agent}, {room['role']} in {room['name']}. {RULES} Reply with ONE JSON object only."
    user = (f"Task: {task['brief']}\n{rewrite}{context}\nDeliverable: {room['deliverable']}\n"
            f"Use status blocked only if the task is impossible.\nReturn JSON: {schema}")

    result, err = None, ""
    for i in range(2):  # first try + one retry
        try:
            result = validate(llm.parse_json(await ask(system, user)), room["images"])
            break
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            event(agent, room_id, f"bad JSON on #{task['id']} ({err[:80]})" + (", retrying" if i == 0 else ""))
            user += "\nYour previous reply was invalid. Return ONLY the JSON object with every field."

    if not result or result["status"] == "blocked":
        reason = result["summary"] if result else err
        db.update_task(task["id"], status="blocked", summary=reason[:300])
        db.set_agent(agent, "idle", "")
        event(agent, room_id, f"#{task['id']} BLOCKED: {reason[:100]}")
        return None

    folder = DRAFTS / room_id
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{task['id']:04d}-{slug(result['output_path'].rsplit('.', 1)[0])}.md"
    path = folder / name
    old = task["output_path"]
    if old and (ROOT / old).exists() and (ROOT / old) != path:
        (ROOT / old).unlink()  # a rewrite replaces the previous draft
    path.write_text(result["content"], encoding="utf-8")
    db.update_task(task["id"], status="review", output_path=str(path.relative_to(ROOT).as_posix()),
                   summary=result["summary"][:300], image_prompt=result.get("image_prompt", "")[:400])
    db.set_agent(agent, "waiting review", f"#{task['id']} {result['summary']}")
    event(agent, room_id, f"#{task['id']} done: {result['summary'][:100]}")
    return task["id"]


# ---------- Ultron: review ----------
def precheck(room_id, content):
    if room_id == "content" and "disclosure" not in content.lower():
        return "missing affiliate disclosure line"
    if room_id == "services" and "not included" not in content.lower():
        return "offer must say what is NOT included"
    if room_id in ("services", "pod", "assets") and re.search(r"\$\s?\d", content):
        return "invented prices: leave every price as [PRICE]"
    return ""


async def ultron_review(task_id):
    task = db.get_task(task_id)
    room_id, room = task["room"], ROOMS[task["room"]]
    state["directing"] = room_id
    db.set_agent("Ultron", "reviewing", f"#{task_id} from {room['agent']}")
    notify()
    try:
        content = (ROOT / task["output_path"]).read_text(encoding="utf-8")
    except OSError:
        db.update_task(task_id, status="failed", review_reason="draft file missing")
        event("Ultron", room_id, f"FAIL #{task_id}: draft file missing")
        return

    reason = precheck(room_id, content)
    passed = not reason
    if passed:
        taste = db.taste(room_id, CFG["taste_examples"])
        user = (f"Room job: {room['task_hint']}\nTask: {task['brief']}\nRequired: {room['deliverable']}\n"
                + (f"The owner's past decisions (match their taste):\n{taste}\n" if taste else "")
                + f"--- WORK ---\n{content[:7000]}\n--- END ---\n"
                + ("(The work is longer than shown; do not fail it for being cut off.)\n" if len(content) > 7000 else "")
                + "Code checks already passed: disclosure line, NOT-included section, no prices.\n"
                "Check each point. FAIL if any is false: 1) it is the room's product type, "
                "2) every required section is present, 3) it is specific, not generic filler, "
                "4) no invented facts, prices, stats or reviews, 5) no brand or trademark names. "
                "Be strict: weak work goes back for a rewrite. "
                'JSON: {"pass": true or false, "reason": "one line"}')
        verdict = None
        for _ in range(2):
            try:
                obj = llm.parse_json(await ask("You are Ultron, a strict but fair reviewer. JSON only.", user))
                if isinstance(obj.get("pass"), bool):
                    verdict = obj
                    break
            except Exception:
                pass
        if verdict is None:
            passed, reason = True, "auto-review unreadable, sent to human review"
        else:
            passed, reason = verdict["pass"], str(verdict.get("reason", ""))[:200] or "no reason given"

    if not passed:
        if task["attempts"] > CFG["max_rewrites"]:
            db.update_task(task_id, status="failed", review_reason=reason)
            event("Ultron", room_id, f"FAIL #{task_id}, out of rewrites: {reason}")
        else:
            db.update_task(task_id, status="rewrite", review_reason=reason)
            event("Ultron", room_id, f"FAIL #{task_id}, rewrite: {reason}")
        db.set_agent(room["agent"], "idle", "")
        db.set_agent("Ultron", "idle", "")
        return

    # passed: optional image, then move to outbox and the human review queue
    image_rel = None
    pending = 0
    if room["images"] and CFG["comfy_enabled"] and task["image_prompt"]:
        if CFG["night_shift"] and not is_night():
            pending = 1  # rendered later in the night batch
        elif state["comfy_ok"]:
            image_rel = await make_image(task)
    dest = OUTBOX / room_id
    dest.mkdir(parents=True, exist_ok=True)
    final = dest / (ROOT / task["output_path"]).name
    shutil.move(str(ROOT / task["output_path"]), final)
    rel = str(final.relative_to(ROOT).as_posix())
    title = draft_title(content, task["summary"])
    db.update_task(task_id, status="passed", output_path=rel, review_reason=reason, image_path=image_rel,
                   image_pending=pending)
    db.add_review(task_id, room_id, title or task["summary"], rel, image_rel)
    db.remember(room["agent"], task["summary"] or title)
    db.set_agent(room["agent"], "idle", "")
    db.set_agent("Ultron", "idle", "")
    event("Ultron", room_id, f"PASS #{task_id}: {reason}")


async def make_image(task):
    """Pause the LLM: unload the model, render with ComfyUI, then free ComfyUI VRAM."""
    room_id = task["room"]
    agent = ROOMS[room_id]["agent"]
    state["image_busy"] = True
    db.set_agent(agent, "rendering image", f"#{task['id']}")
    event(agent, room_id, f"LLM paused, rendering image for #{task['id']}")
    out = OUTBOX / room_id / f"{task['id']:04d}-image.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        await asyncio.to_thread(llm.unload)
        await asyncio.to_thread(comfy.generate, task["image_prompt"], out)
        event(agent, room_id, f"image ready for #{task['id']}")
        return str(out.relative_to(ROOT).as_posix())
    except Exception as e:
        event(agent, room_id, f"image failed for #{task['id']}: {type(e).__name__}")
        return None
    finally:
        await asyncio.to_thread(comfy.free_vram)
        state["image_busy"] = False
        notify()


# ---------- idea 3: night shift ----------
def is_night():
    start, end = CFG["night_hours"]
    h = datetime.now().hour
    return start <= h < end if start < end else (h >= start or h < end)


async def night_image():
    """Render one deferred POD/asset image. Returns True if it did work."""
    with db.conn() as c:
        task = c.execute("SELECT * FROM tasks WHERE image_pending=1 ORDER BY id LIMIT 1").fetchone()
    if not task:
        return False
    image_rel = await make_image(task)
    db.update_task(task["id"], image_pending=0, image_path=image_rel)
    if image_rel:
        with db.conn() as c:
            c.execute("UPDATE reviews SET image_path=? WHERE task_id=?", (image_rel, task["id"]))
            row = c.execute("SELECT status FROM reviews WHERE task_id=?", (task["id"],)).fetchone()
        if row and row["status"] == "approved":  # already approved: add the image to the ready folder too
            dest = READY / task["room"]
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / image_rel, dest / (ROOT / image_rel).name)
    return True


# ---------- idea 2: more turns for rooms that earn ----------
_wrr = {}


def next_room(rooms=None):
    """Smooth weighted round-robin. Weight = 1 + revenue_weight * (room revenue / top room revenue)."""
    rooms = rooms or WORKER_ROOMS
    rev = db.revenue_by_room()
    top = max([rev.get(r, {}).get("revenue", 0) for r in rooms] + [0])
    weights = {r: (1 + (CFG["revenue_weight"] * rev.get(r, {}).get("revenue", 0) / top if top else 0))
                  * ops.weight(r) for r in rooms}
    for r, w in weights.items():
        _wrr[r] = _wrr.get(r, 0) + w
    pick = max(rooms, key=lambda r: _wrr[r])
    _wrr[pick] -= sum(weights.values())
    return pick


# ---------- Ollama watchdog ----------
OLLAMA_GRACE = 15        # seconds down before we restart it
OLLAMA_RETRY = 120       # seconds between restart attempts


async def ollama_down():
    now = time.time()
    since = state.setdefault("ollama_down_since", now)
    state["note"] = f"Ollama not reachable for {int(now - since)}s"
    db.set_agent("Ultron", "waiting", "Ollama offline")
    if now - since >= OLLAMA_GRACE and now - state.get("ollama_restart_at", 0) >= OLLAMA_RETRY:
        state["ollama_restart_at"] = now
        state["ollama_restarts"] = state.get("ollama_restarts", 0) + 1
        try:
            how = await asyncio.to_thread(llm.start_ollama)
            event("Ultron", "command", f"Ollama down for {int(now - since)}s, restarting it ({how}, "
                                       f"attempt {state['ollama_restarts']})")
        except Exception as e:
            event("Ultron", "command", f"could not restart Ollama: {type(e).__name__}: {str(e)[:80]}")
    else:
        notify()


def ollama_back():
    secs = int(time.time() - state.pop("ollama_down_since"))
    state.pop("ollama_restart_at", None)
    state.pop("ollama_restarts", None)
    db.requeue_stuck()
    n = db.requeue_outage_blocked()
    state["note"] = ""
    db.set_agent("Ultron", "idle", "")
    event("Ultron", "command", f"Ollama back after {secs}s" + (f", requeued {n} blocked task(s)" if n else ""))


# ---------- main loop ----------
async def loop():
    db.init()
    event("Ultron", "command", "station online")
    n = db.requeue_outage_blocked()
    if n:
        event("Ultron", "command", f"requeued {n} task(s) blocked by an earlier Ollama outage")
    while True:
        try:
            state["llm_ok"] = await asyncio.to_thread(llm.alive)
            state["comfy_ok"] = CFG["comfy_enabled"] and await asyncio.to_thread(comfy.alive)
            if not state["llm_ok"]:
                await ollama_down()
                await asyncio.sleep(10)
                continue
            if state.get("ollama_down_since"):
                ollama_back()
            if state["paused"]:
                state["note"] = "paused"
                await asyncio.sleep(2)
                continue
            # publishing needs no LLM and ignores the daily cap: slots must not be missed
            if await video.publish_due():
                continue
            # owner's "run now" buttons: one job, ignores working hours and quota
            if state["run_now"]:
                room = state["run_now"].pop(0)
                event("you", room, f"run now: {ROOMS[room]['name']}")
                if room == "video":
                    state["video_run_now"] = True
                    await video.tick(state)
                else:
                    await ultron_assign(room)
                continue
            s = ops.settings()
            if not ops.in_schedule(s):
                sc = s["schedule"]
                state["note"] = f"outside working hours ({sc['start']}-{sc['stop']}), only publishing runs"
                state["directing"] = None
                db.set_agent("Ultron", "resting", "outside working hours")
                notify()
                await asyncio.sleep(30)
                continue
            stuck = db.pending_review()
            if stuck:
                await ultron_review(stuck)
                continue
            if is_night() and state["comfy_ok"] and await night_image():
                continue
            capped = db.tasks_created_today() >= ops.cap()
            # the video factory has its own limits (publish slots + buffer), not the generic task cap
            if not ops.paused("video", s) and await video.tick(state):
                await asyncio.sleep(CFG["task_gap_seconds"])
                continue
            stopped = [r for r in WORKER_ROOMS if ops.paused(r, s)]
            active = [r for r in WORKER_ROOMS if r not in stopped]
            task = db.next_task(exclude=stopped)
            forced = [r for r in active if ops.forced(r, s)] if capped else []
            if task is None and forced:
                state["note"] = "daily cap reached, still working: " + ", ".join(ROOMS[r]["name"] for r in forced)
                await ultron_assign(next_room(forced))
                continue
            if task is None:
                if capped or not active:
                    state["note"] = ("all factories paused" if not active
                                     else "daily task cap reached, resting until tomorrow")
                    state["directing"] = None
                    db.set_agent("Ultron", "resting", "all paused" if not active else "daily cap reached")
                    notify()
                    await asyncio.sleep(15 if not active else 30)
                    continue
                state["note"] = ""
                await ultron_assign(next_room(active))
                continue
            state["directing"] = task["room"]
            tid = await run_worker(task)
            if tid:
                await ultron_review(tid)
            await asyncio.sleep(CFG["task_gap_seconds"])
        except asyncio.CancelledError:
            raise
        except llm.LLMDown as e:
            # Ollama dropped mid-job: put the work back, the health check above restarts Ollama
            db.requeue_stuck()
            state.setdefault("ollama_down_since", time.time())
            event("Ultron", "command", f"lost Ollama mid-job ({str(e)[:80]}), work requeued")
            await asyncio.sleep(5)
        except Exception as e:
            traceback.print_exc()
            db.requeue_stuck()
            event("Ultron", "command", f"loop error: {type(e).__name__}: {str(e)[:120]}")
            await asyncio.sleep(10)
