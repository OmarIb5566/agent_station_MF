"""Local image generation through ComfyUI (SD 1.5). Only used when comfy_enabled is true."""
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .config import CFG


def _req(path, payload=None, timeout=30):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(CFG["comfy_url"] + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    return body


def alive() -> bool:
    try:
        _req("/system_stats", timeout=3)
        return True
    except OSError:
        return False


NEGATIVE = ("text, letters, words, caption, watermark, logo, signature, blurry, lowres, jpeg artifacts, "
            "collage, grid, multiple panels, split screen, crowd, deformed, extra limbs, bad anatomy")


def _workflow(prompt: str, seed: int, width=512, height=512, hires=False):
    wf = {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CFG["comfy_checkpoint"]}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode",
              "inputs": {"text": NEGATIVE, "clip": ["4", 1]}},
        "3": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": 20, "cfg": 7, "sampler_name": "euler", "scheduler": "normal",
            "denoise": 1, "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0],
            "latent_image": ["5", 0]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "agent_station", "images": ["8", 0]}},
    }
    if hires:   # second pass at 1.5x: sharper detail for full-screen video frames
        wf["10"] = {"class_type": "LatentUpscaleBy",
                    "inputs": {"upscale_method": "nearest-exact", "scale_by": 1.5, "samples": ["3", 0]}}
        wf["11"] = {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": 15, "cfg": 7, "sampler_name": "dpmpp_2m", "scheduler": "karras",
            "denoise": 0.5, "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0],
            "latent_image": ["10", 0]}}
        wf["8"]["inputs"]["samples"] = ["11", 0]
    return wf


def generate(prompt: str, out_file: Path, timeout=300, width=512, height=512, hires=False) -> Path:
    seed = int(time.time() * 1000) % 2**31
    pid = json.loads(_req("/prompt", {"prompt": _workflow(prompt, seed, width, height, hires)}))["prompt_id"]
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(2)
        hist = json.loads(_req(f"/history/{pid}"))
        if pid in hist:
            for node in hist[pid].get("outputs", {}).values():
                for img in node.get("images", []):
                    q = urllib.parse.urlencode({"filename": img["filename"],
                                                "subfolder": img.get("subfolder", ""),
                                                "type": img.get("type", "output")})
                    out_file.write_bytes(_req(f"/view?{q}", timeout=60))
                    return out_file
            raise RuntimeError("ComfyUI finished without an image")
    raise TimeoutError("image generation timed out")


def free_vram():
    try:
        _req("/free", {"unload_models": True, "free_memory": True})
    except OSError:
        pass
