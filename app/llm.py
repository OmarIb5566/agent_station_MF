"""Local LLM via Ollama. One call at a time, model stays loaded (keep_alive)."""
import json
import os
import re
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

from .config import CFG, ROOT

_lock = threading.Lock()  # guarantees one model call at a time


class LLMDown(BaseException):
    """Ollama is unreachable. Not the task's fault.

    BaseException on purpose: the many per-task `except Exception` handlers must not turn an outage into a
    blocked task, a failed video or an auto-passed review. The engine loop catches it, requeues the work and
    restarts Ollama."""


def _post(path, payload, timeout):
    req = urllib.request.Request(
        CFG["ollama_url"] + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def chat(system: str, user: str, num_predict: int | None = None, temperature: float = 0.7) -> tuple[str, int]:
    """Returns (reply_text, tokens_used). Asks Ollama for JSON output."""
    payload = {
        "model": CFG["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "format": "json",
        "think": False,  # qwen3: skip the long reasoning block, saves tokens and time
        "stream": False,
        "keep_alive": CFG["keep_alive"],
        "options": {"num_ctx": CFG["num_ctx"], "num_predict": num_predict or CFG["num_predict"], "temperature": temperature},
    }
    with _lock:
        try:
            data = _post("/api/chat", payload, CFG["llm_timeout"])
        except (urllib.error.URLError, ConnectionError) as e:
            # a 500 while Ollama is shutting down counts as an outage; a 500 from a healthy server does not
            if isinstance(e, urllib.error.HTTPError) and alive():
                raise
            raise LLMDown(f"{type(e).__name__}: {e}") from None
    text = data.get("message", {}).get("content", "")
    tokens = int(data.get("prompt_eval_count", 0)) + int(data.get("eval_count", 0))
    return text, tokens


def unload():
    """Free VRAM before image generation (8 GB is shared with ComfyUI)."""
    with _lock:
        try:
            _post("/api/generate", {"model": CFG["model"], "keep_alive": 0}, 30)
        except OSError:
            pass


def start_ollama() -> str:
    """Relaunch Ollama the way the owner runs it: the desktop app (its Model location setting points at F:).
    Fallback: `ollama serve` with OLLAMA_MODELS set, like start.ps1. Returns what was launched."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"
    app = base / "ollama app.exe"
    if app.exists():
        subprocess.Popen([str(app)], creationflags=flags, close_fds=True)
        return "Ollama app"
    exe = base / "ollama.exe"
    env = dict(os.environ, OLLAMA_MODELS=str(ROOT / "ollama-models"))
    subprocess.Popen([str(exe) if exe.exists() else "ollama", "serve"], env=env, creationflags=flags,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return "ollama serve"


def alive() -> bool:
    try:
        with urllib.request.urlopen(CFG["ollama_url"] + "/api/tags", timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def parse_json(text: str):
    """Parse a JSON object, tolerating stray <think> blocks or code fences."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        raise ValueError("no JSON object found")
    obj = json.loads(m.group(0), strict=False)  # tolerate raw newlines inside strings
    if not isinstance(obj, dict):
        raise ValueError("not an object")
    return obj
