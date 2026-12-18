"""Turn Reel's shot plan into a vertical 1080x1920 MP4.

Follows skills/video-director: hook text slammed on screen at 0s, a new image and camera move per scene,
word-by-word captions with emphasis words in color, flash + impact on reveals, whooshes on cuts,
a riser before the payoff, and a music bed that ducks under the voice.

Pipeline: SD 1.5 images (GPU, hires pass) -> Piper voice per scene -> silent scene clips (zoompan + overlays)
-> concat -> one mixed audio track (numpy) -> mux with loudness normalization.
"""
import json
import random
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from . import comfy
from .config import DATA

VOICES = DATA / "voices"
MUSIC = DATA / "music"     # drop royalty-free .mp3/.wav/.m4a here; otherwise a soft synth pad is used
SFX_DIR = DATA / "sfx"     # optional overrides: impact.wav, whoosh.wav, riser.wav
VOICE_FILES = {"lessac": "en_US-lessac-medium.onnx", "ryan": "en_US-ryan-medium.onnx"}
W, H, FPS, SR = 1080, 1920, 30, 44100
SRC_W, SRC_H = 1620, 2880          # images are upscaled to this before camera moves (less jitter)
ACCENT = (255, 214, 0)
CAPTION_Y = 0.60                   # caption center, above the platform UI in the bottom ~25%
HOOK_Y = 0.34
_voice_cache = {}


def ffmpeg_exe():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


# ---------------- voice ----------------
KOKORO = VOICES / "kokoro"
KOKORO_VOICES = {"af_heart", "af_bella", "am_michael", "am_puck", "bm_george"}   # warm, expressive (Kokoro v1.0)
_kokoro = None


def delivery_speed(text: str) -> float:
    """Vary pace by line type so it doesn't drone: asides/jokes faster, hook questions slower."""
    t = text.lower()
    if any(w in t for w in ("spoiler", "basically", "literally", "turns out", "spoiler:")) or "(" in t:
        return 1.14
    if text.rstrip().endswith("!"):
        return 1.1
    if text.rstrip().endswith("?"):
        return 0.97
    return 1.04


def tts_kokoro(text: str, voice: str, out: Path) -> float:
    global _kokoro
    from kokoro_onnx import Kokoro
    if _kokoro is None:
        _kokoro = Kokoro(str(KOKORO / "kokoro-v1.0.onnx"), str(KOKORO / "voices-v1.0.bin"))
    samples, sr = _kokoro.create(text, voice=voice, speed=delivery_speed(text), lang="en-us" if voice[0] == "a" else "en-gb")
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return len(pcm) / sr


def tts(text: str, voice: str, out: Path) -> float:
    """Synthesize narration to WAV. Returns duration in seconds. Kokoro voices if named, else Piper."""
    if voice in KOKORO_VOICES and (KOKORO / "voices-v1.0.bin").exists():
        return tts_kokoro(text, voice, out)
    from piper import PiperVoice
    if voice not in _voice_cache:
        _voice_cache[voice] = PiperVoice.load(VOICES / VOICE_FILES.get(voice, VOICE_FILES["lessac"]))
    with wave.open(str(out), "wb") as wf:
        _voice_cache[voice].synthesize_wav(text, wf)
    with wave.open(str(out), "rb") as wf:
        return wf.getnframes() / wf.getframerate()


def read_wav(path: Path) -> np.ndarray:
    """Mono float32 at SR."""
    with wave.open(str(path), "rb") as wf:
        sr, ch, n = wf.getframerate(), wf.getnchannels(), wf.getnframes()
        x = np.frombuffer(wf.readframes(n), dtype=np.int16).astype(np.float32) / 32768
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != SR:
        x = np.interp(np.arange(int(len(x) * SR / sr)) * sr / SR, np.arange(len(x)), x).astype(np.float32)
    return x


# ---------------- text overlays ----------------
def _font(size, kind="caption"):
    from PIL import ImageFont
    names = (["impact.ttf", "ariblk.ttf", "arialbd.ttf"] if kind == "hook"
             else ["ariblk.ttf", "arialbd.ttf", "segoeuib.ttf"])
    for f in [f"C:/Windows/Fonts/{n}" for n in names] + ["DejaVuSans-Bold.ttf"]:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _norm(word):
    return re.sub(r"[^\w%$]", "", word.lower())


def text_png(words, out: Path, size: int, y_frac: float, kind="caption", emphasis=frozenset(), max_w=0.86):
    """Transparent full-frame PNG. Words in `emphasis` (or numbers) are drawn in the accent color."""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font = _font(size, kind)
    space = d.textlength(" ", font=font)
    lines, cur, cur_w = [], [], 0.0
    for w in words:
        ww = d.textlength(w, font=font)
        if cur and cur_w + space + ww > W * max_w:
            lines.append(cur)
            cur, cur_w = [], 0.0
        cur.append((w, ww))
        cur_w += (space if len(cur) > 1 else 0) + ww
    if cur:
        lines.append(cur)
    line_h = int(size * 1.12)
    y = int(H * y_frac - len(lines) * line_h / 2)
    stroke = max(4, size // 10)
    for line in lines:
        total = sum(ww for _, ww in line) + space * (len(line) - 1)
        x = (W - total) / 2
        for w, ww in line:
            n = _norm(w)
            color = ACCENT if (n in emphasis or any(ch.isdigit() for ch in n)) else (255, 255, 255)
            d.text((x, y), w, font=font, fill=color, stroke_width=stroke, stroke_fill=(0, 0, 0))
            x += ww + space
        y += line_h
    img.save(out)


def caption_chunks(narration: str, style: str):
    """Split narration into on-screen chunks. Breaks after punctuation so chunks follow speech."""
    size = {"word pop": 2, "bold chunks": 3}.get(style, 8)
    chunks, cur = [], []
    for w in narration.split():
        cur.append(w)
        if len(cur) >= size or w[-1] in ".,!?;:":
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks or [[""]]


def chunk_times(chunks, speech: float, start=0.05):
    """Approximate when each chunk is spoken: proportional to letters, plus a pause after punctuation."""
    weights = [sum(len(w) + 1 for w in c) + (4 if c[-1][-1:] in ".,!?;:" else 0) for c in chunks]
    total = sum(weights) or 1
    t, out = start, []
    for wgt in weights:
        dt = (speech - start) * wgt / total
        out.append((t, t + dt))
        t += dt
    return out


# ---------------- camera ----------------
def camera_expr(move: str, frames: int):
    """zoompan z/x/y expressions. p = progress 0..1 with ease-out."""
    F = max(frames - 1, 1)
    p = f"(1-pow(1-on/{F},2))"
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if move == "snap_zoom":
        return f"if(lt(on,8),1+0.30*on/8,1.30+0.08*(on-8)/{F})", cx, cy
    if move == "pull_out":
        return f"1.22-0.22*{p}", cx, cy
    if move == "pan_left":
        return "1.18", f"(iw-iw/zoom)*(1-{p})", cy
    if move == "pan_right":
        return "1.18", f"(iw-iw/zoom)*{p}", cy
    if move == "drift_up":
        return "1.15", cx, f"(ih-ih/zoom)*(1-{p})"
    return f"1+0.20*{p}", cx, cy   # push_in


# ---------------- one scene (video only) ----------------
def render_scene(i, scene, fmt, folder: Path, ff, speech: float, dur: float, hook_text: str):
    frames = max(int(round(dur * FPS)), 1)
    style = fmt.get("captions", "word pop")
    emphasis = frozenset(_norm(w) for w in scene.get("emphasis", "").split())
    overlays = []   # (png, start, end, x_expr)
    if i == 0 and hook_text:
        words = hook_text.upper().split()
        big, norm = folder / "hook_big.png", folder / "hook.png"
        text_png(words, big, 150, HOOK_Y, "hook", emphasis, max_w=0.92)
        text_png(words, norm, 128, HOOK_Y, "hook", emphasis)
        shake = "if(lt(t,0.35),16*sin(t*95)*(1-t/0.35),0)"
        overlays += [(big, 0, 0.1, "0"), (norm, 0.1, dur + 1, shake)]
    else:
        chunks = caption_chunks(scene["narration"], style)
        upper = style in ("word pop", "bold chunks")
        size = 104 if style == "word pop" else 84 if style == "bold chunks" else 60
        for j, ((a, b), ch) in enumerate(zip(chunk_times(chunks, speech), chunks)):
            words = [w.upper() for w in ch] if upper else ch
            p = folder / f"s{i}_c{j}.png"
            text_png(words, p, size, CAPTION_Y, "caption", emphasis)
            end = b if j < len(chunks) - 1 else dur + 1
            if upper:   # pop: one slightly bigger frame burst when the chunk lands
                pb = folder / f"s{i}_c{j}_pop.png"
                text_png(words, pb, int(size * 1.15), CAPTION_Y, "caption", emphasis)
                overlays += [(pb, a, min(a + 0.08, end), "0"), (p, min(a + 0.08, end), end, "0")]
            else:
                overlays.append((p, a, end, "0"))

    z, x, y = camera_expr(scene.get("camera", "push_in"), frames)
    cmd = [ff, "-y", "-loglevel", "error", "-i", str(folder / f"s{i}.png")]
    for png, *_ in overlays:
        cmd += ["-loop", "1", "-i", str(png)]
    graph = (f"[0:v]scale={SRC_W}:{SRC_H}:force_original_aspect_ratio=increase,crop={SRC_W}:{SRC_H},"
             f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={FPS},"
             "eq=contrast=1.07:saturation=1.15,vignette=PI/5,noise=alls=5:allf=t")
    if i == 0:
        graph += ",drawbox=x=0:y=0:w=iw:h=ih:color=black@0.35:t=fill:enable='lt(t,1.0)'"
    elif scene.get("sfx") == "impact":
        graph += ",drawbox=x=0:y=0:w=iw:h=ih:color=white@0.55:t=fill:enable='lt(t,0.07)'"
    graph += "[v0]"
    for j, (_, a, b, xe) in enumerate(overlays):
        graph += f";[v{j}][{j + 1}:v]overlay=x='{xe}':y=0:enable='between(t,{a:.3f},{b:.3f})'[v{j + 1}]"
    cmd += ["-filter_complex", graph, "-map", f"[v{len(overlays)}]", "-frames:v", str(frames), "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-r", str(FPS),
            str(folder / f"scene_{i}.mp4")]
    subprocess.run(cmd, check=True, capture_output=True)
    return frames / FPS


# ---------------- sound ----------------
def _env(n, attack, release):
    t = np.arange(n) / SR
    return np.minimum(t / max(attack, 1e-3), 1) * np.exp(-np.maximum(t - attack, 0) / release)


def synth_sfx(name: str) -> np.ndarray:
    override = SFX_DIR / f"{name}.wav"
    if override.exists():
        return read_wav(override)
    rng = np.random.default_rng(7)
    comic = {"boing": (.55,), "pop": (.12,), "slide": (.6,), "bonk": (.35,), "twinkle": (.8,)}
    if name in comic:
        n = int(comic[name][0] * SR)
        t = np.arange(n) / SR
        if name == "boing":     # springy wobble that falls in pitch
            f = 220 * (1 + .35 * np.sin(2 * np.pi * 14 * t) * np.exp(-t * 4)) * (1 - .35 * t / t[-1])
            return (np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 4.5) * .7).astype(np.float32)
        if name == "pop":
            f = 900 * np.exp(-t * 30) + 250
            return (np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 35) * .8).astype(np.float32)
        if name == "slide":     # slide whistle going down
            f = 1400 * (1 - .75 * (t / t[-1]) ** .8)
            x = np.sin(2 * np.pi * np.cumsum(f) / SR) + .15 * np.sin(2 * np.pi * np.cumsum(2 * f) / SR)
            return (x * np.sin(np.pi * t / t[-1]) ** .5 * .45).astype(np.float32)
        if name == "bonk":      # hollow wood knock
            x = np.sin(2 * np.pi * 330 * t) + .6 * np.sin(2 * np.pi * 560 * t) + rng.standard_normal(n) * np.exp(-t * 120)
            return (np.tanh(1.5 * x * np.exp(-t * 16)) * .8).astype(np.float32)
        x = np.zeros(n, np.float32)   # twinkle: three little bell notes
        for j, f in enumerate((1760, 2349, 3136)):
            k = int(j * .12 * SR)
            tt = t[:n - k]
            x[k:] += (np.sin(2 * np.pi * f * tt) * np.exp(-tt * 9) * .3).astype(np.float32)
        return x
    if name == "impact":
        n = int(0.9 * SR)
        t = np.arange(n) / SR
        f = 38 + 70 * np.exp(-t * 9)
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 4.5)
        click = rng.standard_normal(n) * np.exp(-t * 70) * 0.35
        return np.tanh(1.8 * (body + click)).astype(np.float32) * 0.9
    if name == "riser":
        n = int(0.9 * SR)
        t = np.arange(n) / SR
        f = 250 + 1300 * (t / t[-1]) ** 2
        x = 0.5 * np.sin(2 * np.pi * np.cumsum(f) / SR) + 0.35 * rng.standard_normal(n)
        return (x * (t / t[-1]) ** 2.2 * 0.6).astype(np.float32)
    # whoosh: noise through a lowpass that sweeps up then down
    n = int(0.45 * SR)
    noise = rng.standard_normal(n).astype(np.float32)
    t = np.arange(n) / n
    cutoff = 300 + 5000 * np.sin(np.pi * t) ** 2
    a = np.exp(-2 * np.pi * cutoff / SR)
    out = np.empty(n, np.float32)
    y = 0.0
    for k in range(n):
        y = a[k] * y + (1 - a[k]) * noise[k]
        out[k] = y
    return out * np.sin(np.pi * t) ** 1.5 * 1.6


def music_bed(length: int, seed: str) -> tuple[np.ndarray, float]:
    """A track from data/music if present (base gain 0.20), else a soft synth pad (0.14)."""
    files = sorted(p for p in MUSIC.glob("*") if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg", ".flac")) \
        if MUSIC.exists() else []
    rnd = random.Random(seed)
    if files:
        raw = subprocess.run([ffmpeg_exe(), "-loglevel", "error", "-i", str(rnd.choice(files)), "-f", "f32le",
                              "-ac", "1", "-ar", str(SR), "-"], check=True, capture_output=True).stdout
        x = np.frombuffer(raw, dtype=np.float32)
        if len(x) > SR * 5:
            peak = np.max(np.abs(x)) or 1
            reps = int(np.ceil(length / len(x)))
            return (np.tile(x, reps)[:length] / peak).astype(np.float32), 0.20
    chords = [[110, 130.81, 164.81, 220], [98, 146.83, 196, 246.94], [87.31, 130.81, 174.61, 220],
              [116.54, 146.83, 174.61, 233.08]]
    t = np.arange(length) / SR
    x = np.zeros(length, np.float32)
    for f in rnd.choice(chords):
        for det in (-0.6, 0.6):
            x += np.sin(2 * np.pi * (f + det) * t + rnd.random() * 6).astype(np.float32)
    x *= (0.75 + 0.25 * np.sin(2 * np.pi * 0.12 * t)).astype(np.float32)
    return x / (np.max(np.abs(x)) or 1), 0.14


def mix_audio(scenes, starts, total: float, folder: Path, seed: str) -> Path:
    n = int(total * SR) + SR
    voice = np.zeros(n, np.float32)
    sfx = np.zeros(n, np.float32)

    def put(track, x, at):
        a = max(int(at * SR), 0)
        b = min(a + len(x), n)
        if b > a:
            track[a:b] += x[:b - a]

    cache = {}
    for i, (sc, t0) in enumerate(zip(scenes, starts)):
        put(voice, read_wav(folder / f"s{i}.wav"), t0 + (0.12 if i == 0 else 0.0))
        if sc.get("gag_sfx") and sc.get("gag_t") is not None:
            g = cache.setdefault(sc["gag_sfx"], synth_sfx(sc["gag_sfx"]))
            put(sfx, g * 0.7, t0 + sc["gag_t"])
        kind = "impact" if i == 0 else sc.get("sfx", "whoosh")
        if kind == "none":
            continue
        x = cache.setdefault(kind, synth_sfx(kind))
        lead = {"impact": 0.0, "whoosh": 0.2, "riser": len(x) / SR}[kind]
        put(sfx, x * (0.55 if kind == "whoosh" else 0.8), t0 - lead)

    music, base = music_bed(n, seed)
    # duck the music under the voice: 50 ms envelope, smoothed over ~250 ms
    env = np.convolve(np.abs(voice), np.ones(2205) / 2205, mode="same")
    env = np.convolve(env, np.ones(11025) / 11025, mode="same")
    env = np.clip(env / (np.max(env) * 0.35 or 1), 0, 1)
    gain = base * (1 - 0.6 * env)
    fade = np.ones(n, np.float32)
    end = int(total * SR)
    fade[max(end - SR // 2, 0):end] = np.linspace(1, 0, end - max(end - SR // 2, 0))
    fade[end:] = 0
    fade[:SR // 2] = np.linspace(0, 1, SR // 2) ** 0.5
    mix = voice + sfx + music * gain * fade
    mix = mix[:end]
    mix /= max(np.max(np.abs(mix)), 1e-6) / 0.95
    out = folder / "mix.wav"
    pcm = (np.repeat(mix[:, None], 2, axis=1) * 32767).astype(np.int16)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    return out


# ---------------- whole video ----------------
def render_video(script: dict, fmt: dict, folder: Path, before_images=None, after_images=None,
                 progress=None) -> tuple[Path, float]:
    """Images first (GPU), then voice + video + audio (CPU). Returns (final.mp4, seconds)."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "script.json").write_text(json.dumps(script, indent=2), encoding="utf-8")
    style = fmt["visual"]
    scenes = script["scenes"]
    report = progress or (lambda *a: None)
    if before_images:
        before_images()
    try:
        for i, sc in enumerate(scenes):
            report("images", i, len(scenes))
            img = folder / f"s{i}.png"
            if not img.exists():
                comfy.generate(f"{sc['visual']}, {style}, vertical composition, one clear subject, "
                               "high detail, sharp focus", img, width=512, height=768, hires=True)
    finally:
        if after_images:
            after_images()
    ff = ffmpeg_exe()
    starts, parts, t = [], [], 0.0
    for i, sc in enumerate(scenes):
        report("scenes", i, len(scenes))
        speech = tts(sc["narration"], fmt["voice"], folder / f"s{i}.wav")
        lead = 0.12 if i == 0 else 0.0
        dur = lead + speech + (0.35 if i == len(scenes) - 1 else 0.15)
        starts.append(t)
        t += render_scene(i, sc, fmt, folder, ff, speech + lead, dur, script.get("hook_text", ""))
        parts.append(f"file 'scene_{i}.mp4'")
    (folder / "list.txt").write_text("\n".join(parts), encoding="utf-8")
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
                    "-c", "copy", "video.mp4"], check=True, capture_output=True, cwd=folder)
    report("audio mix", 0, 1)
    mix = mix_audio(scenes, starts, t, folder, script.get("title", ""))
    final = folder / "final.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", "video.mp4", "-i", mix.name, "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "160k",
                    "-ar", str(SR), "-shortest", "-movflags", "+faststart", final.name],
                   check=True, capture_output=True, cwd=folder)
    return final, t


# ---------------- explainer (code-drawn stick-figure scenes, no GPU) ----------------
LOUD_LAYOUTS = {"talk", "big_number"}


def render_explainer(script: dict, fmt: dict, folder: Path, progress=None) -> tuple[Path, float]:
    """Voice per scene sets the scene length; illustrate.py draws each scene on while it is spoken."""
    from . import illustrate
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "script.json").write_text(json.dumps(script, indent=2), encoding="utf-8")
    scenes = script["scenes"]
    report = progress or (lambda *a: None)
    ff = ffmpeg_exe()
    starts, parts, t = [], [], 0.0
    for i, sc in enumerate(scenes):
        report("scenes", i, len(scenes))
        speech = tts(sc["narration"], fmt["voice"], folder / f"s{i}.wav")
        lead = 0.12 if i == 0 else 0.0
        dur = lead + speech + (0.6 if i == len(scenes) - 1 else 0.22)
        sc["sfx"] = "impact" if i == 0 or sc.get("layout") in LOUD_LAYOUTS else "none"
        spec = illustrate.scene_spec(sc, i)
        spec["sub"] = (sc["narration"], lead, speech)          # burned-in captions, synced to the voice
        _, gag_t = illustrate.render_scene(spec, folder / f"scene_{i}.mp4", seconds=dur, ffmpeg=ff)
        if gag_t is not None:
            sc["gag_t"], sc["gag_sfx"] = gag_t + (lead if i == 0 else 0), illustrate.GAG_SFX[sc["gag"]]
        starts.append(t)
        t += dur
        parts.append(f"file 'scene_{i}.mp4'")
    (folder / "list.txt").write_text("\n".join(parts), encoding="utf-8")
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
                    "-c", "copy", "video.mp4"], check=True, capture_output=True, cwd=folder)
    report("audio mix", 0, 1)
    mix = mix_audio(scenes, starts, t, folder, script.get("title", ""))
    final = folder / "final.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", "video.mp4", "-i", mix.name, "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "160k",
                    "-ar", str(SR), "-shortest", "-movflags", "+faststart", final.name],
                   check=True, capture_output=True, cwd=folder)
    return final, t
