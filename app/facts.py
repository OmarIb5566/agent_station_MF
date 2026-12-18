"""Facts for Reel: sources first, then a fact sheet, then a line-by-line check.

qwen3:8b invents and mixes up facts when it writes from memory. So:
1. gather():     read real sources (Wikipedia API, plus Perplexity when a key is set). GET only.
2. fact_sheet(): qwen3 extracts 4-8 facts that are stated in those sources (nothing else).
3. check():      every script line is compared to the fact sheet; unsupported lines send the script back.
"""
import asyncio
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

WIKI = "https://en.wikipedia.org/w/api.php"
UA = {"User-Agent": "AgentStation/1.0 (local research bot; read-only)"}
STOP = set("the a an of to in on and or for is are was were be with by at as it its this that from why how what "
           "do does did you your we our they their can not no more most into about than then so".split())


# words that never make a video subject on their own
GENERIC = set("mistake mistakes error errors history histories fact facts thing things world life lives people person "
              "human humans psychology science sciences secret secrets everyday object objects story stories truth "
              "myth myths reason reasons idea ideas success future past time "
              "invention inventions discovery discoveries event events change changes origin origins".split())


_cache: dict[str, dict] = {}


def _get(params: dict) -> dict:
    """Wikipedia API GET with a cache and backoff on 429 (Wikipedia throttles bursts of requests)."""
    url = WIKI + "?" + urllib.parse.urlencode({**params, "format": "json"})
    if url in _cache:
        return _cache[url]
    for wait in (5, 20, 60, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                data = json.loads(r.read().decode("utf-8", "ignore"))
            if len(_cache) > 200:
                _cache.clear()
            _cache[url] = data
            return data
        except urllib.error.HTTPError as e:
            if e.code != 429 or wait is None:
                raise
            retry = e.headers.get("Retry-After", "")
            time.sleep(min(int(retry), 120) if retry.isdigit() else wait)


def _terms(text: str) -> set:
    """Crude stems (first 4 letters) so swim/swimming and heart/hearts match."""
    return {w[:4] for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2}


def wikipedia(title: str, angle: str = "", max_chars=2600) -> str:
    """Most relevant paragraphs from the top Wikipedia articles for the topic.

    Searches by the topic title only (adding the angle sends the search off-topic), and keeps only
    paragraphs that mention the topic itself, so unrelated articles can't leak into the fact sheet."""
    hits = _get({"action": "query", "list": "search", "srsearch": title[:200], "srlimit": 3}
                ).get("query", {}).get("search", [])
    topic, extra = _terms(title), _terms(angle)
    paras = []
    for rank, h in enumerate(hits):
        snippet = _terms(re.sub(r"<[^>]+>", " ", h.get("snippet", "")) + " " + h["title"])
        if rank > 0 and len(topic & snippet) < 2:
            continue   # lower hits must clearly be about the topic
        pages = _get({"action": "query", "prop": "extracts", "explaintext": 1, "titles": h["title"]})
        text = next(iter(pages.get("query", {}).get("pages", {}).values()), {}).get("extract", "")
        for p in re.split(r"\n+", text):
            p = p.strip()
            if len(p) < 80 or p.startswith("=="):
                continue
            t = _terms(p)
            hit_topic = len(topic & t)
            if hit_topic:
                paras.append((2 * hit_topic + len(extra & t) - rank, h["title"], p))
    paras.sort(key=lambda x: -x[0])
    out, used = [], 0
    for _, title, p in paras:
        chunk = f"[Wikipedia: {title}] {p[:900]}"
        if used + len(chunk) > max_chars:
            continue
        out.append(chunk)
        used += len(chunk)
    return "\n".join(out)


async def subject(ask, title: str, angle: str) -> str:
    """The one specific, named thing a video is about (a Wikipedia article title), or "" if the idea is too vague.

    Searching a vague title ("How a Simple Mistake Changed History") returns random articles, so vague ideas
    are dropped here instead of turning into filler."""
    obj = await ask("You find the Wikipedia article a video idea is about. JSON only.",
                    "Examples:\n"
                    '"Why cats purr" -> {"subject":"Purr","specific":true}\n'
                    '"The real reason the Titanic sank" -> {"subject":"Sinking of the Titanic","specific":true}\n'
                    '"Why we yawn" -> {"subject":"Yawn","specific":true}\n'
                    '"How a small mistake changed history" -> {"subject":"","specific":false}\n'
                    '"Mind-blowing facts about the world" -> {"subject":"","specific":false}\n\n'
                    f'Video idea: "{title}" (angle: {angle})\n'
                    "specific = true if the idea names a concrete thing (animal, body part, event, invention, place, "
                    "custom, rule, phenomenon) that a Wikipedia article covers. subject = that article's title.\n"
                    'JSON: {"subject":"...","specific":true}', 100, 0.1)
    s = str(obj.get("subject", "")).strip()
    if not obj.get("specific") or s.lower() in ("", "none", "null", "n/a"):
        return ""
    words = [w for w in re.findall(r"[a-z]+", s.lower()) if w not in STOP]
    if not words or all(w in GENERIC for w in words):   # qwen3 calls "Mistake" specific; this doesn't
        return ""
    return s[:100]


def gather(title: str, angle: str, perplexity=None, subject: str = "") -> str:
    """Source text for one video topic. Empty string = nothing reliable found."""
    parts = []
    try:
        parts.append(wikipedia(subject or title, f"{title} {angle}" if subject else angle))
    except Exception:
        pass
    if perplexity:
        try:
            p = perplexity(f"Give 6 well-established facts, with sources, about: {title}. "
                           f"Check this claim and say if it is true, false or disputed: {angle}. Plain text, short.")
            if p:
                parts.append("[Perplexity] " + p[:1500])
        except Exception:
            pass
    return "\n".join(x for x in parts if x).strip()


async def fact_sheet(ask, title: str, angle: str, sources: str) -> dict:
    """{"facts": [...], "angle_ok": bool, "angle": "corrected angle"} using ONLY the sources."""
    obj = await ask("You extract facts from source text. You never add knowledge of your own. JSON only.",
                    f"Topic: {title}\nClaimed angle: {angle}\n\nSOURCES:\n{sources}\n\n"
                    "List 4-8 short facts about THIS topic that are stated in the SOURCES, in plain words, numbers "
                    "copied exactly. Skip anything about other subjects. If the sources are not about this topic, "
                    "return an empty facts list. Then say if the claimed angle is supported by the sources. If it "
                    "is wrong or not supported, give a corrected angle (one sentence) that the sources support.\n"
                    'JSON: {"facts":["..."],"angle_ok":true,"angle":"the angle to use"}', 900, 0.1)
    facts = [str(f).strip() for f in obj.get("facts", []) if str(f).strip()][:8]
    return {"facts": facts, "angle_ok": bool(obj.get("angle_ok", False)),
            "angle": str(obj.get("angle") or angle).strip()[:300]}


async def check(ask, script: dict, facts: list) -> list:
    """Lines whose factual claims are not backed by the fact sheet. [] = clean.

    The model must CITE the fact behind each line (small models find support far more reliably than they
    judge it). A line with a claim and no matching fact is unsupported."""
    lines = [s["narration"] for s in script["scenes"]]
    sheet = "\n".join(f"F{i + 1}. {f}" for i, f in enumerate(facts))
    numbered = "\n".join(f"L{i + 1}. {l}" for i, l in enumerate(lines))
    obj = await ask("You match script lines to facts. JSON only.",
                    f"FACTS:\n{sheet}\n\nSCRIPT:\n{numbered}\n\n"
                    "For every script line give the fact that supports it:\n"
                    '- "F3" if the line says the same thing as fact F3 (wording may differ).\n'
                    '- "none" if the line contains no factual claim (a question, a tease, a transition, '
                    "an opinion like 'wild, right?').\n"
                    '- "missing" if the line states something as true that no fact says, or that contradicts '
                    "a fact.\n"
                    f'JSON: {{"lines":[{{"line":1,"support":"F2"}}, ... one entry for each of the {len(lines)} lines]}}',
                    700, 0.1)
    bad = []
    for b in obj.get("lines", []) or []:
        if not isinstance(b, dict):
            continue
        sup = str(b.get("support", "")).strip().lower()
        try:
            n = int(str(b.get("line", "")).strip().lstrip("Ll"))
        except ValueError:
            continue
        if sup == "missing" and 1 <= n <= len(lines):
            bad.append({"line": n, "why": f"'{lines[n - 1][:60]}' is not in the verified facts"})
    return bad


if __name__ == "__main__":   # quick manual check: python -m app.facts "topic" "angle"
    import sys
    print(gather(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""))
