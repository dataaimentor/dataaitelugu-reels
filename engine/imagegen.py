"""Scene art from free, open-weight image models (FLUX.1 schnell, Apache-2.0).

Chain: Cloudflare Workers AI free tier (FLUX.1 schnell, then SDXL Lightning / SDXL base)
-> Hugging Face free tier -> no art.
No art is a valid outcome: the scene falls back to the motion-graphics design,
so a missing key or an exhausted free quota never stops a reel.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from agents import store

CF = "https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{model}"
HF = "https://router.huggingface.co/hf-inference/models/{model}"


def _request(url: str, token: str, body: dict, timeout: int = 120) -> tuple[bytes, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "dataaimentor-agents"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get("Content-Type", "")


def _cloudflare(model: str, prompt: str, seed: int) -> bytes | None:
    acct, tok = os.environ.get("CLOUDFLARE_ACCOUNT_ID"), os.environ.get("CLOUDFLARE_API_TOKEN")
    if not (acct and tok):
        return None
    body = {"prompt": prompt}
    if "flux" in model:
        body["steps"] = 6  # FLUX.1 schnell: 1-8 steps; it rejects `seed`, so none is sent
    else:
        body.update(num_steps=8 if "lightning" in model else 20, width=768, height=1344)
    raw, ctype = _request(CF.format(acct=acct, model=model), tok, body)
    if ctype.startswith("image/"):  # SDXL models answer with the PNG itself
        return raw
    data = json.loads(raw.decode())
    img = (data.get("result") or {}).get("image")
    return base64.b64decode(img) if img else None


def _huggingface(model: str, prompt: str, seed: int) -> bytes | None:
    tok = os.environ.get("HF_TOKEN")
    if not tok:
        return None
    raw, ctype = _request(HF.format(model=model), tok, {"inputs": prompt, "parameters": {"seed": seed, "num_inference_steps": 4}})
    return raw if ctype.startswith("image/") else None


PROVIDERS = {"cloudflare": _cloudflare, "huggingface": _huggingface}


def generate(prompt: str, out: Path, seed: int = 0, log=print) -> dict | None:
    """Write one image to `out`; return {provider, model} or None if every free provider failed."""
    if os.environ.get("AGENT_LLM") == "fake":  # offline tests: a drawn stand-in so layouts can be checked
        return _placeholder(out, seed)
    cfg = store.config()
    full = f"{prompt.strip().rstrip('.')}. {cfg['art']['house_style']}. Vertical composition."
    for entry in cfg["models"].get("image", []):
        fn = PROVIDERS.get(entry["provider"])
        if not fn:
            continue
        for attempt in range(2):
            try:
                img = fn(entry["model"], full, seed + attempt)
                if not img:
                    break  # provider not configured
                if len(img) < 5000:
                    raise ValueError("image too small")
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(img)
                return {"provider": entry["provider"], "model": entry["model"]}
            except urllib.error.HTTPError as exc:
                log(f"[art] {entry['provider']} HTTP {exc.code}: {exc.read()[:160]!r}")
                if exc.code in (401, 403, 404, 429):
                    break
                time.sleep(3)
            except Exception as exc:  # noqa: BLE001 - try the next free provider
                log(f"[art] {entry['provider']} failed: {type(exc).__name__}: {str(exc)[:160]}")
                time.sleep(2)
    return None


def _placeholder(out: Path, seed: int) -> dict:
    from PIL import Image, ImageDraw, ImageFilter
    import random
    r = random.Random(seed)
    w, h = 1024, 1024
    base = [r.randrange(20, 90) for _ in range(3)]
    im = Image.new("RGB", (w, h), tuple(base))
    d = ImageDraw.Draw(im)
    for y in range(h):
        k = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(c + (200 - c) * k * 0.6) for c in base))
    for _ in range(14):
        x, y, s = r.randrange(w), r.randrange(h // 3, h), r.randrange(60, 260)
        d.rounded_rectangle([x, y, x + s, y + s * 1.6], 24, fill=tuple(r.randrange(60, 255) for _ in range(3)))
    im = im.filter(ImageFilter.GaussianBlur(2))
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, quality=88)
    return {"provider": "placeholder", "model": "offline"}
