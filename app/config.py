"""All settings in one place. Override any value in data/settings.json."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUTBOX = ROOT / "outbox"
READY = ROOT / "ready_to_publish"
VIDEOS = ROOT / "videos"
SECRETS_FILE = DATA / "secrets.json"
TOKENS_DIR = DATA / "tokens"
DB_PATH = DATA / "station.db"
SETTINGS_FILE = DATA / "settings.json"

DEFAULTS = {
    "ollama_url": "http://127.0.0.1:11434",
    "model": "qwen3:8b",
    "keep_alive": "30m",          # keeps the model in VRAM between calls
    "num_ctx": 4096,               # small context = fits 8 GB VRAM
    "num_predict": 900,            # cap output tokens per call
    "llm_timeout": 300,
    "comfy_url": "http://127.0.0.1:8188",
    "comfy_enabled": False,        # setup.bat sets this to true when an NVIDIA GPU is found
    "comfy_checkpoint": "v1-5-pruned-emaonly-fp16.safetensors",
    "daily_task_cap": 40,          # max new tasks per day
    "task_gap_seconds": 20,        # rest between tasks
    "max_rewrites": 2,
    # idea 1: owner taste, idea 2: revenue weighting, idea 3: night shift
    "taste_examples": 5,
    "revenue_weight": 3,           # a room with the top revenue gets up to 1+3 = 4x the turns
    "night_shift": True,
    "night_hours": [1, 7],         # images for POD/assets render between 01:00 and 07:00
    # video factory
    "publish_times": ["09:00", "15:00", "21:00"],
    "platforms": ["youtube", "facebook", "instagram", "tiktok"],
    "publishing_paused": False,
    "video_buffer": 4,             # keep this many rendered videos waiting for slots
    "idea_pool_min": 3,
    "analytics_every_hours": 6,
    "explore_floor": 0.1,          # always try a new format option at least 10% of the time
    "lock_after_scored": 30,       # after this many scored videos with a clear winner, stick to it
    "research_sources": [
        "https://trends.google.com/trending/rss?geo=US",
        "https://itch.io/game-assets/top-rated",
        "https://hnrss.org/frontpage",
    ],
}


def load() -> dict:
    cfg = dict(DEFAULTS)
    if SETTINGS_FILE.exists():
        try:
            cfg.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError):
            pass
    return cfg


CFG = load()

for p in (DATA, OUTBOX, READY, VIDEOS, TOKENS_DIR):
    p.mkdir(parents=True, exist_ok=True)
