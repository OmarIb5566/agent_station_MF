# Agent Station

A local dashboard where a manager agent (Ultron) runs five worker agents. Each room is a small online business line. Agents write drafts and queue them for your review. You publish.

Everything runs locally: Ollama with `qwen3:8b`, plus optional ComfyUI with SD 1.5 on NVIDIA GPUs. No API keys, no cloud LLM calls. All servers bind to 127.0.0.1.

## First run

1. Double-click `setup.bat`. It checks your GPU and disk space, installs Ollama, pulls `qwen3:8b`, creates `.venv` and, on NVIDIA machines, installs ComfyUI with one SD 1.5 model. It stops if free disk would drop below 40 GB. Log: `data\setup.log`.
2. Double-click `start.bat`. The dashboard opens at http://127.0.0.1:8000. Press Ctrl+C in that window to stop.

## Daily use

- **Dashboard** (`/`): station map, crew status, event log, PAUSE button.
- **Review queue** (`/review`): Approve copies the item to `ready_to_publish\<room>\`. Reject moves it to `outbox\_rejected\`. Edit lets you fix text before approving.
- **Ledger** (bottom of `/review`): enter real revenue and costs. Agents have no code path to the ledger.

## Rooms

| Room | Agent | Output |
|---|---|---|
| Command Center | Ultron | assigns briefs, reviews work pass/fail |
| Research Lab | Nova | niche ideas from public pages (read-only GET) |
| Factory 1: Print-on-Demand | Forge | design brief, title, tags, listing (+ image) |
| Factory 2: Services | Atlas | honest service offer with what is NOT included |
| Factory 3: Content | Quill | blog draft with disclosure line and affiliate placeholders |
| Factory 4: Assets | Pixel | 2D asset pack spec (+ sample image) |

## How the loop works

Ultron writes a brief into the SQLite queue. A worker writes the deliverable and must return JSON `{"status","output_path","summary","content"}`. Bad JSON gets one retry, then the task is marked blocked. Ultron reviews each draft. A fail sends it back for a rewrite (max 2), a pass moves it to `outbox\<room>\` and the review queue. One model call runs at a time. During image generation the LLM is unloaded from VRAM and the loop waits.

## Learning and scheduling

- **Your taste:** when you reject an item, type why. Ultron reads your last approvals and rejections when he writes briefs and reviews work.
- **Revenue weighting:** link ledger entries to rooms (and optionally to an approved item). Rooms that earn get up to 4x the turns.
- **Night shift:** POD and asset images render between 01:00 and 07:00 (`night_hours`). Video rendering also prefers the night.

## Factory 5: Video + R&D lab

1. **Scout (R&D)** asks Perplexity for trending educational ideas and shortlists the best 4. Without a key it uses qwen3 and public trend pages.
2. **Reel** picks an idea and a format, then writes the script. Ultron reviews it.
3. Reel renders a 1080x1920 video: SD 1.5 scenes, slow zoom, Piper voice, captions.
4. Videos post automatically at 09:00, 15:00 and 21:00 (`publish_times`) to every connected platform, with AI-generated labels.
5. Every 6 hours Scout reads views, likes and watch % and scores each video. The format options (duration, category, hook, writing, pace, captions, visual style, voice) that win get used more. Once every option has a clear winner across 30 scored videos, the format locks and stays.

Pull a scheduled video on the review page before its slot if you don't want it posted. Use the PUBLISHING button on the dashboard to stop all posting.

### Connect the platforms

1. Fill in `data\secrets.json` (setup creates it). Put the Google OAuth Desktop client file at `data\client_secret.json`.
2. In the Meta app, add `http://localhost:8765/callback/` as a valid OAuth redirect URI. In the TikTok app, add `http://127.0.0.1:8765/callback/` under Login Kit, Desktop.
3. Double-click `connect.bat` and sign in to each platform in the browser. Tokens are saved in `data\tokens\`.

## Settings

Edit `data\settings.json` (created by setup) to override defaults in `app\config.py`:

```json
{ "daily_task_cap": 40, "task_gap_seconds": 20, "comfy_enabled": true }
```

Other keys: `model`, `keep_alive`, `num_ctx`, `num_predict`, `max_rewrites`, `research_sources`.

## Folders

```
app\               server and agent loop
static\            dashboard and review pages
data\              station.db, logs, settings, drafts
outbox\<room>\     work that passed Ultron, waiting for you
ready_to_publish\  work you approved
ComfyUI\           image generator (NVIDIA only)
```
