"""Factory 5 (Reel) and its R&D lab (Scout).

Scout:  ideas (Perplexity) -> shortlist -> later reads performance and learns the winning format.
Reel:   picks idea + format -> script -> Ultron review -> render -> scheduled.
Slots:  3 posts a day go out automatically to every connected platform.
"""
import asyncio
import json
import math
import random
import re
import shutil
import time
from datetime import datetime

from . import comfy, db, facts, llm, ops, render, social, web
from .config import CFG, READY, ROOT, VIDEOS

# Each gene is one thing the R&D lab tests and learns.
GENES = {
    "duration": [45, 60, 75],
    "category": ["science", "history", "psychology", "money", "tech", "space", "nature", "language"],
    "hook": ["how did they", "why does", "what if", "myth vs truth"],
    "writing": ["casual friend", "storyteller", "teacher", "high energy"],
    "visual": ["stickman"],      # code-drawn explainer (illustrate.py); old SD styles kept in data/backup
    "voice": ["am_michael"],   # Kokoro (render.tts); lessac/ryan = old Piper rows
}
EXPLAINER_SECONDS = 3.5      # seconds per scene in the stick-figure format
PACE_SECONDS = {"fast": 2.4, "medium": 3.3, "slow": 4.5}   # seconds per scene ("slow" kept for old rows)
CAMERAS = ["snap_zoom", "push_in", "pull_out", "pan_left", "pan_right", "drift_up"]
SFX = ["impact", "whoosh", "riser", "none"]
PLAYBOOK_FILE = ROOT / "skills" / "video-director" / "SKILL.md"
EXPLAINER_FILE = ROOT / "skills" / "explainer" / "SKILL.md"


def is_explainer(fmt):
    return fmt.get("visual") == "stickman"


def playbook(path=PLAYBOOK_FILE) -> str:
    """A skill Reel follows (everything after the PLAYBOOK line)."""
    try:
        text = path.read_text(encoding="utf-8")
        return text.split("\nPLAYBOOK\n", 1)[1].strip()
    except (OSError, IndexError):
        return ""


def stage(vid, name, done=None, total=None):
    """Live progress for the dashboard (engine.state["progress"]["video"])."""
    from .engine import notify, state
    if name is None:
        state["progress"].pop("video", None)
    else:
        state["progress"]["video"] = {"id": vid, "stage": name, "done": done, "total": total, "ts": time.time()}
    notify()


def _event(agent, msg):
    from .engine import event
    event(agent, "rnd" if agent == "Scout" else "video", msg)


async def ask(system, user, num_predict=None, temperature=0.7):
    from .engine import ask as engine_ask
    return llm.parse_json(await engine_ask(system, user, num_predict, temperature))


# ---------------- Perplexity ----------------
def perplexity(prompt: str) -> str:
    key = social.secrets().get("perplexity_api_key")
    if not key:
        return ""
    r = social.http("POST", "https://api.perplexity.ai/v1/agent",
                    headers={"Authorization": f"Bearer {key}"},
                    json_body={"effort": "fast", "input": prompt}, timeout=180)
    parts = []
    for item in r.get("output", []):
        for c in item.get("content", []) or []:
            if c.get("type") == "output_text":
                parts.append(c.get("text", ""))
    return "\n".join(parts)


# ---------------- learning: which format wins ----------------
def scored_videos():
    with db.conn() as c:
        return [(json.loads(r["format"]), r["score"]) for r in
                c.execute("SELECT format, score FROM videos WHERE score IS NOT NULL")]


def gene_stats():
    """{gene: {option: [count, mean_score]}}"""
    stats = {g: {str(o): [0, 0.0] for o in opts} for g, opts in GENES.items()}
    for fmt, score in scored_videos():
        for g in GENES:
            o = str(fmt.get(g))
            if o in stats[g]:
                n, m = stats[g][o]
                stats[g][o] = [n + 1, m + (score - m) / (n + 1)]
    return stats


def best_format(stats=None):
    stats = stats or gene_stats()
    out = {}
    for g, opts in stats.items():
        tried = {o: v for o, v in opts.items() if v[0] > 0}
        out[g] = max(tried, key=lambda o: tried[o][1]) if tried else None
    return out


def check_lock(stats):
    """Stick to the format once every gene has a clear winner with enough data."""
    if db.kv_get("locked_format"):
        return db.kv_get("locked_format")
    if len(scored_videos()) < CFG["lock_after_scored"]:
        return None
    best = {}
    for g, opts in stats.items():
        ranked = sorted(((v[1], v[0], o) for o, v in opts.items() if v[0] >= 3), reverse=True)
        if not ranked or ranked[0][1] < 5:
            return None
        if len(ranked) > 1 and ranked[0][0] < ranked[1][0] * 1.15:
            return None
        best[g] = ranked[0][2]
    db.kv_set("locked_format", best)
    return best


def choose_format():
    """Epsilon-greedy: mostly reuse the best option per gene, sometimes explore."""
    stats = gene_stats()
    locked = check_lock(stats)
    n = len(scored_videos())
    eps = CFG["explore_floor"] / 2 if locked else max(CFG["explore_floor"], 0.8 * (1 - n / CFG["lock_after_scored"]))
    best = locked or best_format(stats)
    fmt = {}
    for g, opts in GENES.items():
        if best.get(g) is None or random.random() < eps:
            untried = [o for o in opts if stats[g][str(o)][0] == 0]
            fmt[g] = random.choice(untried or opts)
        else:
            fmt[g] = type(opts[0])(best[g])
    return fmt, eps, bool(locked)


# ---------------- Scout: ideas + shortlist ----------------
async def refresh_ideas():
    db.set_agent("Scout", "researching", "finding educational video ideas")
    _event("Scout", "researching new video ideas")
    cats = ", ".join(GENES["category"])
    prompt = (f"List 12 educational short-video ideas that are getting strong attention on TikTok, "
              f"YouTube Shorts and Instagram Reels right now. Categories: {cats}. Each idea must be a "
              "fact-based topic explainable in under 60 seconds, with no medical or financial advice. "
              "Each idea must be about ONE specific, named thing (an animal, event, invention, place, person or "
              "phenomenon) that has its own Wikipedia article. No vague topics like 'a mistake that changed history'. "
              'Return only JSON: {"ideas":[{"title":"...","angle":"the surprising twist","category":"one of the '
              'categories","why":"why it is trending, with the source"}]}')
    source = "perplexity"
    try:
        text = await asyncio.to_thread(perplexity, prompt)
    except Exception as e:
        _event("Scout", f"Perplexity failed ({str(e)[:80]}), using local research")
        text = ""
    if text:
        try:
            ideas = llm.parse_json(text).get("ideas", [])
        except ValueError:
            ideas = (await ask("Extract ideas into JSON only.", f"{text[:3500]}\n\n{prompt}")).get("ideas", [])
    else:
        source = "local"
        pages = [await asyncio.to_thread(web.fetch_text, u, 800) for u in CFG["research_sources"]]
        ideas = (await ask("You are Scout, a short-video trend researcher. JSON only.",
                           "Trend page excerpts:\n" + "\n".join(pages) + "\n\n" + prompt)).get("ideas", [])
    ideas = [i for i in ideas if isinstance(i, dict) and i.get("title")][:12]
    if not ideas:
        _event("Scout", "no ideas found this round")
        return
    # shortlist: score appeal, nudged by what has worked on our own channels
    best = best_format()
    lst = "\n".join(f"{n}. [{i.get('category')}] {i['title']}: {i.get('angle', '')}" for n, i in enumerate(ideas))
    hint = f"Our best category so far: {best.get('category')}." if best.get("category") else ""
    taste = db.taste("video")
    try:
        scored = (await ask("You are Scout. Rate short-video ideas for social media appeal. JSON only.",
                            f"{lst}\n{hint}\n{taste}\nScore each 1-10 on hook strength, curiosity, broad appeal "
                            "and how easy it is to show visually. "
                            'JSON: {"scores":[{"n":0,"score":8,"reason":"..."}]}')).get("scores", [])
    except Exception:
        scored = []
    score_of = {int(s.get("n", -1)): float(s.get("score", 0)) for s in scored if isinstance(s, dict)}
    ranked = sorted(range(len(ideas)), key=lambda n: score_of.get(n, 0), reverse=True)
    keep = set(ranked[:4])
    with db.conn() as c:
        for n, i in enumerate(ideas):
            cat = i.get("category") if i.get("category") in GENES["category"] else "science"
            c.execute("INSERT INTO ideas(ts,title,angle,category,why,source,score,status) VALUES (?,?,?,?,?,?,?,?)",
                      (time.time(), i["title"][:200], str(i.get("angle", ""))[:300], cat,
                       str(i.get("why", ""))[:300], source, score_of.get(n, 0),
                       "shortlisted" if n in keep else "dropped"))
    db.set_agent("Scout", "idle", "")
    _event("Scout", f"shortlisted {len(keep)} of {len(ideas)} ideas ({source}): "
                    + "; ".join(ideas[n]["title"][:40] for n in ranked[:2]))


def pick_idea(category):
    with db.conn() as c:
        row = c.execute("SELECT * FROM ideas WHERE status='shortlisted' AND category=? ORDER BY score DESC LIMIT 1",
                        (category,)).fetchone()
        row = row or c.execute("SELECT * FROM ideas WHERE status='shortlisted' ORDER BY score DESC LIMIT 1").fetchone()
        if row:
            c.execute("UPDATE ideas SET status='used' WHERE id=?", (row["id"],))
    return row


# ---------------- Reel: script ----------------
def _same(a, b):
    """True when the visual is basically the narration copied (the old failure: images that just repeat words)."""
    wa, wb = set(a.lower().split()), set(b.lower().split())
    return bool(wa) and len(wa & wb) / len(wa) > 0.7


def validate_script(s, n_scenes, min_words=0, strict=True):
    """Clean up Reel's JSON. strict=False is the last attempt: fill gaps instead of failing."""
    scenes = s.get("scenes")
    if not isinstance(scenes, list) or len(scenes) < max(3, n_scenes - 2):
        raise ValueError("too few scenes")
    clean = []
    for i, sc in enumerate(scenes):  # accept the field names small models tend to use
        if not isinstance(sc, dict):
            continue
        nar = next((sc[k] for k in ("narration", "voiceover", "text", "line", "script") if isinstance(sc.get(k), str)), "")
        vis = next((sc[k] for k in ("visual", "image", "image_prompt", "visuals", "scene") if isinstance(sc.get(k), str)), "")
        nar, vis = nar.strip(), vis.strip()
        if not nar:
            continue
        if not vis or _same(vis, nar):
            if strict:
                raise ValueError(f"scene {i + 1} visual must be a concrete image, not the narration")
            vis = f"symbolic close-up object representing: {nar[:90]}"
        cam = str(sc.get("camera", "")).strip().lower().replace(" ", "_").replace("-", "_")
        if cam not in CAMERAS:
            cam = "snap_zoom" if not clean else CAMERAS[1 + len(clean) % (len(CAMERAS) - 1)]
        sfx = str(sc.get("sfx", "")).strip().lower()
        if sfx not in SFX:
            sfx = "impact" if not clean else "whoosh"
        emph = sc.get("emphasis", "")
        if isinstance(emph, list):
            emph = " ".join(str(e) for e in emph)
        clean.append({"narration": nar, "visual": vis[:300], "camera": cam, "sfx": sfx,
                      "emphasis": str(emph).strip()[:40]})
    if len(clean) < max(3, n_scenes - 2):
        raise ValueError("scenes need narration")
    avg = sum(len(c["narration"].split()) for c in clean) / len(clean)
    if min_words and avg < min_words * 0.75:
        raise ValueError(f"narration too short ({avg:.0f} words per scene, need ~{min_words})")
    if strict and len(clean[0]["narration"].split()) > 16:
        raise ValueError("scene 1 hook is too long, max 12 words")
    if not isinstance(s.get("title"), str) or not isinstance(s.get("caption"), str):
        raise ValueError("title and caption required")
    hook = s.get("hook_text")
    if not isinstance(hook, str) or not hook.strip():
        if strict:
            raise ValueError("hook_text required (3-6 words on screen)")
        hook = " ".join(clean[0]["narration"].split()[:5])
    s["hook_text"] = " ".join(hook.split()[:7])
    s["scenes"] = clean[:n_scenes + 2]
    return s


def validate_explainer(s, n_scenes, strict=True, facts_text=""):
    """Clean up an explainer script. strict=False (last attempt) fills gaps instead of failing."""
    from . import illustrate
    scenes = s.get("scenes")
    if not isinstance(scenes, list) or len(scenes) < max(6, min(n_scenes, len(scenes)) - 4):
        raise ValueError(f"too few scenes, need {n_scenes}")
    clean = []
    for i, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            continue
        nar = next((sc[k] for k in ("narration", "voiceover", "text", "line") if isinstance(sc.get(k), str)), "").strip()
        nar = re.sub(r"^(big number|big reveal|payoff|hook|twist)\s*:\s*", "", nar, flags=re.I)
        if not nar:
            continue
        head = str(sc.get("headline") or "").strip()
        head = re.sub(r"^(big number|big reveal|payoff|hook|twist)\s*:\s*", "", head, flags=re.I)
        if not head or (clean and _same(head, nar) and len(head.split()) > 5):
            if strict:
                raise ValueError(f"scene {i + 1} needs a 2-5 word headline that is not the narration")
            head = " ".join(nar.rstrip(".?!").split()[:4])
        lay = str(sc.get("layout", "")).strip().lower().replace(" ", "_")
        if lay not in illustrate.LAYOUTS:
            lay = "figure_with"
        if any(_same(nar, c["narration"]) for c in clean):
            if strict:
                raise ValueError(f"scene {i + 1} repeats an earlier line, every scene must say something new")
            continue
        out = {"narration": nar, "headline": " ".join(head.upper().split()[:8 if not clean else 6]), "layout": lay}
        for k in ("prop", "props", "tag", "tags", "labels", "say", "text", "face", "quip", "gag_prop"):
            if sc.get(k) not in (None, "", []):
                out[k] = sc[k]
        gag = str(sc.get("gag") or "").strip().lower()
        if gag in illustrate.GAG_SFX:
            out["gag"] = gag
        if re.search(r"\bcat\b", nar, re.I):      # the story mentions the cat: it must be on screen
            out["gag"] = "sidekick"
            said = re.findall(r"['\"\u2018\u201c]([^'\"\u2019\u201d]{2,20})['\"\u2019\u201d]", nar)
            out["quip"] = (said[0] if said else out.get("quip") or "...").upper()
        if lay == "talk" and not out.get("say"):
            out["say"] = "WAIT..." if "fascinat" in nar.lower() or "wait" in nar.lower() else " ".join(head.split()[:3])
        if lay == "big_number":
            num = "".join(ch for ch in str(out.get("text", "")) if ch.isdigit())
            if not num or num not in "".join(ch for ch in facts_text if ch.isdigit() or ch == " ").replace(" ", "|"):
                if strict:
                    raise ValueError(f"scene {i + 1} big_number text must be a number from the FACTS")
                out["layout"], out["prop"] = "figure_with", "exclamation"
        clean.append(out)
    if len(clean) < max(6, n_scenes - 4):
        raise ValueError("scenes need narration")
    avg = sum(len(c["narration"].split()) for c in clean) / len(clean)
    if avg < (9 if strict else 7):
        raise ValueError(f"narration too short ({avg:.0f} words per scene average, need 10-16)")
    if strict and len(clean[0]["narration"].split()) > 16:
        raise ValueError("scene 1 hook is too long, max 14 words")
    gags = sum(1 for c in clean if c.get("gag"))
    if strict and gags < max(3, len(clean) // 4):
        raise ValueError(f"only {gags} gags, add a silly gag to every 3rd scene")
    runs = [c["layout"] for c in clean]
    top = max(set(runs), key=runs.count)
    if strict and runs.count(top) > max(3, len(runs) * .35):
        raise ValueError(f"layout '{top}' used {runs.count(top)} times, use more different layouts")
    if strict and any(runs[i] == runs[i + 1] == runs[i + 2] for i in range(len(runs) - 2)):
        raise ValueError("same layout 3 times in a row, vary the layouts")
    if not isinstance(s.get("title"), str) or not isinstance(s.get("caption"), str):
        raise ValueError("title and caption required")
    s["hook_text"] = clean[0]["headline"]
    s["scenes"] = clean[:n_scenes + 3]
    return s


def check_story(obj, n, strict):
    """Pass 1 output: the spoken lines only."""
    lines = obj.get("lines") or obj.get("narration") or obj.get("scenes")
    if isinstance(lines, list):
        lines = [l if isinstance(l, str) else str((l or {}).get("narration", "")) for l in lines]
    lines = [re.sub(r"^\s*\d+[.)]\s*", "", str(l)).strip() for l in (lines or []) if str(l).strip()]
    out = []
    for l in lines:
        if any(_same(l, o) for o in out):
            if strict:
                raise ValueError(f"line '{l[:40]}' repeats an earlier line, every line must say something new")
            continue
        out.append(l)
    if len(out) < max(8, n - 3):
        raise ValueError(f"only {len(out)} lines, write exactly {n}")
    avg = sum(len(l.split()) for l in out) / len(out)
    if strict and avg < 10:
        raise ValueError(f"lines too short ({avg:.0f} words average), write 11-16 words each")
    if strict and "?" not in out[0]:
        raise ValueError("line 1 must be the hook question")
    if not isinstance(obj.get("title"), str) or not isinstance(obj.get("caption"), str):
        raise ValueError("title and caption required")
    return {"title": obj["title"], "caption": obj["caption"], "lines": out[:n + 2]}


async def write_explainer(v, fmt, idea, sheet, rewrite):
    """Two small passes (qwen3:8b does better on one job at a time): 1) the story, 2) the staging."""
    from . import illustrate
    n = round(fmt["duration"] / EXPLAINER_SECONDS)   # ~3.5s per scene at 11-16 words
    fact_list = "\n".join(f"F{i + 1}. {f}" for i, f in enumerate(sheet["facts"]))
    system = "You are Reel, a funny writer of short stick-figure explainer videos. JSON only."
    # pass 1: what is said
    user = (f"{playbook(EXPLAINER_FILE)}\n\n"
            f"Topic: {idea['title']}. Angle: {sheet['angle']}. Hook style: {fmt['hook']}. "
            f"Voice: {fmt['writing']}, funny.\nFACTS (the only facts you may use):\n{fact_list}\n{rewrite}"
            f"Write exactly {n} narration lines that follow the ARC, with a joke or silly aside every 3rd line. "
            "No medical or financial advice.\n"
            'JSON: {"title":"under 70 chars","caption":"1-2 lines plus 3-5 hashtags","lines":["...","..."]}')
    story, err = None, ""
    for attempt in range(2):
        try:
            story = check_story(await ask(system, user, 1400, temperature=0.75), n, strict=attempt == 0)
            break
        except Exception as e:
            err = str(e)
            _event("Reel", f"bad story on video #{v['id']} ({err[:60]})")
            user += f"\nYour last answer was rejected: {err}. Return ONLY the JSON object."
    if not story:
        return None, err
    # pass 2: what is shown
    icons = ", ".join(sorted(k for k in illustrate.ICONS if k != "card"))
    lays = "\n".join(f"- {k}: {d}" for k, d in illustrate.LAYOUTS.items())
    numbered = "\n".join(f"{i + 1}. {l}" for i, l in enumerate(story["lines"]))
    user = (f"Stage these {len(story['lines'])} narration lines of a stick-figure explainer video:\n{numbered}\n\n"
            f"LAYOUTS:\n{lays}\nICONS (props must be from here): {icons}\n"
            "faces: happy, surprised, confused, worried\n"
            f"GAGS: {', '.join(illustrate.GAG_LIST)}. Put a gag on every 3rd scene where it is funny. "
            "sidekick = a sarcastic cat, give it a quip of max 3 words. bonk can drop a gag_prop on his head.\n"
            "For each line give: headline (2-5 WORDS, the point, not a copy of the line; line 1 headline = the "
            "question), the layout that best EXPLAINS the line (vary them), its slots, and an optional gag.\n"
            'JSON: {"scenes":[{"n":1,"headline":"...","layout":"think","prop":"...","face":"confused"},'
            '{"n":2,"headline":"...","layout":"crossed_out","props":["...","..."],"gag":"sidekick","quip":"..."},'
            '{"n":3,"headline":"...","layout":"steps","props":["...","...","..."],"labels":["...","...","..."]}]}')
    script = None
    for attempt in range(2):
        try:
            obj = await ask(system, user, 2200, temperature=0.5)
            staged = obj.get("scenes") if isinstance(obj.get("scenes"), list) else []
            scenes = []
            for i, line in enumerate(story["lines"]):
                sc = dict(staged[i]) if i < len(staged) and isinstance(staged[i], dict) else {}
                sc["narration"] = line
                scenes.append(sc)
            script = validate_explainer({"title": story["title"], "caption": story["caption"], "scenes": scenes},
                                        n, strict=attempt == 0, facts_text=" ".join(sheet["facts"]))
            break
        except Exception as e:
            err = str(e)
            _event("Reel", f"bad staging on video #{v['id']} ({err[:60]})")
            user += f"\nYour last answer was rejected: {err}. Return ONLY the JSON object."
    return script, err


async def write_script(v):
    fmt = json.loads(v["format"])
    if is_explainer(fmt):
        return await write_script_explainer(v, fmt)
    with db.conn() as c:
        idea = c.execute("SELECT * FROM ideas WHERE id=?", (v["idea_id"],)).fetchone()
    n = min(14, max(4, round(fmt["duration"] / PACE_SECONDS.get(fmt["pace"], 3.3))))
    words = max(8, round(fmt["duration"] / n * 2.6))  # Piper speaks ~2.6 words/second; <8 = choppy fragments
    notes = db.kv_get("style_notes", "")
    rewrite = f"Your last script was REJECTED: {v['review_reason']}. Fix that.\n" if v["status"] == "rewrite" else ""
    sheet = await get_facts(v, idea)
    if not sheet:
        return
    fact_list = "\n".join(f"- {f}" for f in sheet["facts"])
    db.set_agent("Reel", "scripting", f"#{v['id']} {idea['title']}")
    stage(v["id"], "script")
    user = (f"{playbook()}\n\n"
            f"Topic: {idea['title']}. Angle: {sheet['angle']}.\n"
            "FACTS (verified from sources). Every factual claim in the script must come from this list. "
            f"Do not add numbers, causes or details that are not here:\n{fact_list}\n{rewrite}"
            f"Direct a {fmt['duration']}-second vertical educational short. Hook pattern: {fmt['hook']}. "
            f"Writing style: {fmt['writing']}. Exactly {n} scenes. Scene 1 narration max 12 words. Other scenes "
            f"{words}-{words + 6} words each: one full, flowing spoken sentence, never a 4-word fragment. "
            "No medical or financial advice.\n"
            + (f"What works on our channels: {notes}\n" if notes else "")
            + 'JSON: {"title":"under 70 chars","caption":"1-2 lines plus 3-5 hashtags",'
              '"hook_text":"3-6 words",'
              '"scenes":[{"narration":"...","visual":"concrete scene, light, lens",'
              f'"camera":"{"|".join(CAMERAS)}","emphasis":"1-2 words from the narration",'
              f'"sfx":"{"|".join(SFX)}"}}]}}')
    system = "You are Reel, a short-form video director and writer. JSON only."
    script, err = None, ""
    for attempt in range(2):
        try:
            script = validate_script(await ask(system, user, 2000), n, words, strict=attempt == 0)
            break
        except Exception as e:
            err = str(e)
            _event("Reel", f"bad script on video #{v['id']} ({err[:60]})")
            user += f"\nYour last answer was rejected: {err}. Return ONLY the JSON object with every field."
    if not script:
        with db.conn() as c:
            c.execute("UPDATE videos SET status='failed', review_reason=? WHERE id=?", (err[:200], v["id"]))
        db.set_agent("Reel", "idle", "")
        return
    script["facts"] = sheet["facts"]
    with db.conn() as c:
        c.execute("UPDATE videos SET script=?, title=?, caption=?, attempts=attempts+1 WHERE id=?",
                  (json.dumps(script), script["title"][:100], script["caption"][:500], v["id"]))
    # line-by-line fact check against the sheet, before Ultron's taste review
    db.set_agent("Ultron", "fact-checking", f"video #{v['id']}")
    stage(v["id"], "fact-check")
    try:
        bad = await facts.check(ask, script, sheet["facts"])
    except Exception:
        bad = []
    if bad:
        reason = "unsupported claims: " + "; ".join(f"line {b['line']}: {b['why']}" for b in bad[:4])
        with db.conn() as c:
            attempts = c.execute("SELECT attempts FROM videos WHERE id=?", (v["id"],)).fetchone()[0]
            status = "failed" if attempts > CFG["max_rewrites"] else "rewrite"
            c.execute("UPDATE videos SET status=?, review_reason=? WHERE id=?", (status, reason[:300], v["id"]))
        db.set_agent("Ultron", "idle", "")
        db.set_agent("Reel", "idle", "")
        _event("Ultron", f"FACT FAIL video #{v['id']}: {reason[:150]}")
        return
    await review_script(v["id"])


async def write_script_explainer(v, fmt):
    with db.conn() as c:
        idea = c.execute("SELECT * FROM ideas WHERE id=?", (v["idea_id"],)).fetchone()
    rewrite = f"Your last script was REJECTED: {v['review_reason']}. Fix that.\n" if v["status"] == "rewrite" else ""
    sheet = await get_facts(v, idea)
    if not sheet:
        return
    db.set_agent("Reel", "scripting", f"#{v['id']} {idea['title']}")
    stage(v["id"], "script")
    script, err = await write_explainer(v, fmt, idea, sheet, rewrite)
    await finish_script(v, script, err, sheet)


async def finish_script(v, script, err, sheet):
    """Save the script, fact-check every line, then Ultron's review. Shared by both formats."""
    if not script:
        with db.conn() as c:
            c.execute("UPDATE videos SET status='failed', review_reason=? WHERE id=?", (err[:200], v["id"]))
        db.set_agent("Reel", "idle", "")
        return
    script["facts"] = sheet["facts"]
    with db.conn() as c:
        c.execute("UPDATE videos SET script=?, title=?, caption=?, attempts=attempts+1 WHERE id=?",
                  (json.dumps(script), script["title"][:100], script["caption"][:500], v["id"]))
    db.set_agent("Ultron", "fact-checking", f"video #{v['id']}")
    stage(v["id"], "fact-check")
    try:
        bad = await facts.check(ask, script, sheet["facts"])
    except Exception:
        bad = []
    if bad:
        reason = "unsupported claims: " + "; ".join(f"line {b['line']}: {b['why']}" for b in bad[:4])
        with db.conn() as c:
            attempts = c.execute("SELECT attempts FROM videos WHERE id=?", (v["id"],)).fetchone()[0]
            status = "failed" if attempts > CFG["max_rewrites"] else "rewrite"
            c.execute("UPDATE videos SET status=?, review_reason=? WHERE id=?", (status, reason[:300], v["id"]))
        db.set_agent("Ultron", "idle", "")
        db.set_agent("Reel", "idle", "")
        _event("Ultron", f"FACT FAIL video #{v['id']}: {reason[:150]}")
        return
    await review_script(v["id"])


async def get_facts(v, idea):
    """Fact sheet for this video, built once from real sources and reused for rewrites."""
    key = f"facts:{v['id']}"
    sheet = db.kv_get(key)
    if sheet:
        return sheet
    db.set_agent("Reel", "researching", f"#{v['id']} sources for {idea['title'][:40]}")
    stage(v["id"], "research")
    try:
        subj = await facts.subject(ask, idea["title"], idea["angle"] or "")
    except Exception:
        subj = ""
    if not subj:
        with db.conn() as c:
            c.execute("UPDATE videos SET status='failed', review_reason=? WHERE id=?",
                      ("idea too vague: no specific subject to research", v["id"]))
        db.set_agent("Reel", "idle", "")
        _event("Reel", f"video #{v['id']} dropped: '{idea['title'][:50]}' is too vague to fact-check")
        return None
    use_pplx = bool(social.secrets().get("perplexity_api_key"))
    sources = await asyncio.to_thread(facts.gather, idea["title"], idea["angle"] or "",
                                      perplexity if use_pplx else None, subj)
    sheet = None
    if sources:
        try:
            sheet = await facts.fact_sheet(ask, idea["title"], idea["angle"] or "", sources)
        except Exception:
            sheet = None
    if not sheet or len(sheet["facts"]) < 3:
        with db.conn() as c:
            c.execute("UPDATE videos SET status='failed', review_reason=? WHERE id=?",
                      ("no reliable source found for this topic", v["id"]))
        db.set_agent("Reel", "idle", "")
        _event("Reel", f"video #{v['id']} dropped: no reliable source for '{idea['title'][:50]}'")
        return None
    db.kv_set(key, sheet)
    if not sheet["angle_ok"]:
        _event("Reel", f"video #{v['id']}: angle corrected by sources -> {sheet['angle'][:80]}")
    return sheet


async def review_script(vid):
    with db.conn() as c:
        v = c.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
    from .engine import state
    state["directing"] = "video"
    db.set_agent("Ultron", "reviewing", f"video #{vid} script")
    stage(vid, "review")
    script = json.loads(v["script"])
    fmt = json.loads(v["format"])
    def shown(sc):
        if sc.get("layout"):
            slots = ", ".join(str(sc[k]) for k in ("prop", "props", "tag", "tags", "labels", "say", "text") if sc.get(k))
            return f"[screen: {sc.get('headline', '')} | {sc['layout']}: {slots}]"
        return f"[image: {sc.get('visual', '')[:80]}]"
    lines = "\n".join(f"{i + 1}. {s['narration']}  {shown(s)}" for i, s in enumerate(script["scenes"]))
    taste = db.taste("video")
    verdict = None
    for _ in range(2):
        try:
            obj = await ask("You are Ultron, a strict reviewer of short educational videos. JSON only.",
                            f"Title: {script['title']}\nOn-screen hook: {script.get('hook_text', '')}\n"
                            f"Hook style: {fmt['hook']}. Writing: {fmt['writing']}.\n"
                            f"{lines}\n"
                            + ("Verified facts: " + " | ".join(script.get("facts", [])) + "\n"
                               if script.get("facts") else "")
                            + (f"Owner's past decisions:\n{taste}\n" if taste else "")
                            + "FAIL if: line 1 would not stop a scroll in 2 seconds (slow intro, greeting, "
                              "no tension), any claim is false, invented, or a theory stated as fact, it gives "
                              "medical/financial advice, it is generic filler, the last line does not pay off "
                              "the hook, or the images are vague or all look the same. "
                              'JSON: {"pass": true or false, "reason": "one line"}')
            if isinstance(obj.get("pass"), bool):
                verdict = obj
                break
        except Exception:
            continue
    passed = verdict["pass"] if verdict else True
    reason = (verdict or {}).get("reason", "review unreadable, passed")[:200]
    with db.conn() as c:
        if passed:
            c.execute("UPDATE videos SET status='rendering', review_reason=? WHERE id=?", (reason, vid))
        elif v["attempts"] > CFG["max_rewrites"]:
            c.execute("UPDATE videos SET status='failed', review_reason=? WHERE id=?", (reason, vid))
        else:
            c.execute("UPDATE videos SET status='rewrite', review_reason=? WHERE id=?", (reason, vid))
    db.set_agent("Ultron", "idle", "")
    _event("Ultron", f"{'PASS' if passed else 'FAIL'} video #{vid} script: {reason}")


# ---------------- Reel: render ----------------
async def render_one(v, state):
    script, fmt = json.loads(v["script"]), json.loads(v["format"])
    db.set_agent("Reel", "rendering", f"#{v['id']} {v['title']}")
    state["image_busy"] = True
    _event("Reel", f"rendering video #{v['id']} ({fmt['duration']}s, {len(script['scenes'])} scenes), LLM paused")
    try:
        prog = lambda name, d, t: stage(v["id"], name, d, t)
        if is_explainer(fmt):
            path, secs = await asyncio.to_thread(render.render_explainer, script, fmt, VIDEOS / f"{v['id']:04d}", prog)
        else:
            path, secs = await asyncio.to_thread(render.render_video, script, fmt, VIDEOS / f"{v['id']:04d}",
                                                 llm.unload, comfy.free_vram, prog)
        # learn from the real length, not the planned one
        fmt["duration"] = min(GENES["duration"], key=lambda d: abs(d - secs))
        with db.conn() as c:
            c.execute("UPDATE videos SET status='scheduled', path=?, duration=?, format=? WHERE id=?",
                      (str(path), secs, json.dumps(fmt), v["id"]))
        _event("Reel", f"video #{v['id']} ready ({secs:.0f}s), waiting for a publish slot")
    except Exception as e:
        with db.conn() as c:
            c.execute("UPDATE videos SET status='failed', review_reason=? WHERE id=?", (f"render: {e}"[:200], v["id"]))
        _event("Reel", f"render failed for video #{v['id']}: {str(e)[:120]}")
    finally:
        state["image_busy"] = False
        stage(v["id"], None)
        db.set_agent("Reel", "idle", "")


# ---------------- Scout: performance ----------------
async def review_performance():
    with db.conn() as c:
        rows = c.execute("SELECT id, posts FROM videos WHERE status='published' AND published_at<? AND published_at>?",
                         (time.time() - 24 * 3600, time.time() - 14 * 86400)).fetchall()
    posts = {r["id"]: json.loads(r["posts"]) for r in rows}
    if not posts:
        return
    db.set_agent("Scout", "analyzing", f"{len(posts)} published videos")
    totals = await asyncio.to_thread(social.stats_all, posts)
    with db.conn() as c:
        for vid, t in totals.items():
            pct = t["avg_pct"] if t["avg_pct"] is not None else 50.0
            score = math.log1p(t["views"]) * (0.5 + pct / 100) + 3 * t["likes"] / (t["views"] + 10)
            c.execute("UPDATE videos SET stats=?, score=?, scored_at=? WHERE id=?",
                      (json.dumps(t), round(score, 3), time.time(), vid))
    stats = gene_stats()
    best = best_format(stats)
    locked = check_lock(stats)
    await learn_style()
    db.set_agent("Scout", "idle", "")
    _event("Scout", f"scored {len(totals)} videos. Best so far: "
                    + ", ".join(f"{g}={o}" for g, o in best.items() if o)
                    + (" [FORMAT LOCKED]" if locked else ""))


async def learn_style():
    """Compare top and bottom scripts and keep short notes on what works."""
    with db.conn() as c:
        rows = c.execute("SELECT title, script, score FROM videos WHERE score IS NOT NULL ORDER BY score DESC").fetchall()
    if len(rows) < 6:
        return
    def first_lines(r):
        return f"{r['title']}: " + " / ".join(s["narration"] for s in json.loads(r["script"])["scenes"][:2])
    top = "\n".join(first_lines(r) for r in rows[:3])
    bottom = "\n".join(first_lines(r) for r in rows[-3:])
    try:
        notes = (await ask("You are Scout. JSON only.",
                           f"Best-performing videos:\n{top}\n\nWorst:\n{bottom}\n"
                           'In max 60 words, what writing and hook patterns separate them? JSON: {"notes":"..."}'))
        db.kv_set("style_notes", str(notes.get("notes", ""))[:400])
    except Exception:
        pass


# ---------------- slots: 3 posts a day ----------------
def _slot_times():
    today = datetime.now().strftime("%Y-%m-%d")
    out = []
    for hhmm in CFG["publish_times"]:
        h, m = map(int, hhmm.split(":"))
        out.append((today, hhmm, datetime.now().replace(hour=h, minute=m, second=0, microsecond=0).timestamp()))
    return out


async def publish_due():
    """Called every loop. Returns True if it published (or tried to)."""
    if CFG["publishing_paused"] or db.kv_get("publishing_paused", False):
        return False
    now = time.time()
    for day, slot, ts in _slot_times():
        if now < ts:
            continue
        with db.conn() as c:
            if c.execute("SELECT 1 FROM slots WHERE day=? AND slot=?", (day, slot)).fetchone():
                continue
            c.execute("INSERT INTO slots(day, slot, video_id) VALUES (?,?,NULL)", (day, slot))
            v = c.execute("SELECT * FROM videos WHERE status='scheduled' ORDER BY id LIMIT 1").fetchone()
        if now - ts > 2 * 3600:   # missed by more than 2 hours (PC was off): skip, don't double-post later
            continue
        if not v:
            _event("Reel", f"no video ready for the {slot} slot")
            return False
        targets = social.connected(CFG["platforms"])
        if not targets:
            _event("Reel", f"{slot} slot: no platform connected yet, video #{v['id']} stays scheduled")
            return False
        db.set_agent("Reel", "publishing", f"#{v['id']} to {', '.join(targets)}")
        posts = await asyncio.to_thread(social.publish_all, v["path"], v["title"], v["caption"], CFG["platforms"])
        ok = {p: i for p, i in posts.items() if not str(i).startswith("ERROR")}
        with db.conn() as c:
            c.execute("UPDATE slots SET video_id=? WHERE day=? AND slot=?", (v["id"], day, slot))
            c.execute("UPDATE videos SET status=?, posts=?, published_at=? WHERE id=?",
                      ("published" if ok else "scheduled", json.dumps(posts), time.time(), v["id"]))
        if ok:
            dest = READY / "video"
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(v["path"], dest / f"{v['id']:04d}.mp4")
        db.set_agent("Reel", "idle", "")
        _event("Reel", f"{slot} slot: video #{v['id']} -> "
                       + ", ".join(f"{p}: {'ok' if p in ok else str(i)[:60]}" for p, i in posts.items()))
        return True
    return False


# ---------------- what to do next ----------------
async def tick(state) -> bool:
    """Do one step of video work if any is due. Returns True if it did something."""
    with db.conn() as c:
        work = c.execute("SELECT * FROM videos WHERE status IN ('scripting','rewrite') ORDER BY id LIMIT 1").fetchone()
        to_render = c.execute("SELECT * FROM videos WHERE status='rendering' ORDER BY id LIMIT 1").fetchone()
        buffer = c.execute("SELECT COUNT(*) FROM videos WHERE status IN ('scheduled','rendering','scripting','rewrite')"
                           ).fetchone()[0]
        pool = c.execute("SELECT COUNT(*) FROM ideas WHERE status='shortlisted'").fetchone()[0]
    if work:
        state["directing"] = "video"
        try:
            await write_script(work)
        finally:
            stage(work["id"], None)
        return True
    if to_render and (state.get("comfy_ok") or is_explainer(json.loads(to_render["format"]))):
        state["directing"] = "video"
        await render_one(to_render, state)
        return True
    last = db.kv_get("analytics_at", 0)
    if time.time() - last > CFG["analytics_every_hours"] * 3600:
        db.kv_set("analytics_at", time.time())
        state["directing"] = "rnd"
        await review_performance()
        return True
    from .engine import is_night
    run_now = state.pop("video_run_now", False)   # owner pressed "run now"
    forced = run_now or ops.forced("video")        # quota override or chasing a milestone
    target = CFG["video_buffer"] if (forced or is_night() or not CFG["night_shift"]) else 1
    if buffer >= target and not run_now:
        return False
    # hard daily limit so failures can't loop forever: one day of slots + the buffer, doubled
    if not forced and db.videos_started_today() >= 2 * (len(CFG["publish_times"]) + CFG["video_buffer"]):
        return False
    if pool < CFG["idea_pool_min"]:
        state["directing"] = "rnd"
        await refresh_ideas()
        return True
    fmt, eps, locked = choose_format()
    idea = pick_idea(fmt["category"])
    if not idea:
        return False
    fmt["category"] = idea["category"]
    with db.conn() as c:
        vid = c.execute("INSERT INTO videos(ts, idea_id, title, format, status) VALUES (?,?,?,?, 'scripting')",
                        (time.time(), idea["id"], idea["title"], json.dumps(fmt))).lastrowid
    _event("Reel", f"video #{vid}: {idea['title'][:60]} | {fmt['duration']}s, {fmt['hook']}, {fmt['writing']}"
                   + (" (locked format)" if locked else f" (explore {eps:.0%})"))
    return True
