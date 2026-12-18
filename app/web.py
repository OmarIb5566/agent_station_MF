"""Read-only fetch of public pages for the Research Lab. GET only, nothing is sent out."""
import html
import re
import time
import urllib.request

_cache: dict[str, tuple[float, str]] = {}


def fetch_text(url: str, max_chars=1200) -> str:
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 AgentStation/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read(400_000).decode("utf-8", "ignore")
    except Exception as e:  # network problems are not fatal
        return f"(could not read {url}: {type(e).__name__})"
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    text = re.sub(r"\s+", " ", text).strip()[:max_chars]
    _cache[url] = (time.time(), text)
    return text
