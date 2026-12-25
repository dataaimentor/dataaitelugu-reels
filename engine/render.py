"""Deterministic reel renderer: Kokoro voice-over + Playwright frames + FFmpeg.

The page (engine/template.html) draws each frame from the design spec; the
renderer also probes the live DOM at the end of every scene so the QA agent
can check text placement, size and contrast exactly, not by guessing from pixels.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import zlib
from pathlib import Path

import numpy as np
import soundfile as sf

from . import design as D
from . import tts

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).resolve().parent / "template.html"
LEAD, GAP, TAIL = 0.35, 0.3, 0.6


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def build_audio(scenes: list[dict], voice: str, work: Path, use_tts: bool = True, seed: int = 0):
    work.mkdir(parents=True, exist_ok=True)
    parts, timings, cursor = [np.zeros(int(tts.SR * LEAD), np.float32)], [], LEAD
    for i, sc in enumerate(scenes):
        wav = work / f"scene_{i}.wav"
        if use_tts:
            tts.synth(sc["narration"], voice, wav)
        else:
            tts.silence(max(2.0, len(sc["narration"].split()) / 2.6), wav)
        audio, sr = sf.read(wav, dtype="float32")
        assert sr == tts.SR, sr
        dur = len(audio) / sr
        start = cursor if i else 0.0
        end = cursor + dur + GAP
        timings.append({"start": round(start, 3), "end": round(end, 3), "speech": [round(cursor, 3), round(cursor + dur, 3)]})
        parts += [audio, np.zeros(int(tts.SR * GAP), np.float32)]
        cursor = end
    parts.append(np.zeros(int(tts.SR * TAIL), np.float32))
    voice_track = np.concatenate(parts)
    total = len(voice_track) / tts.SR
    hop = tts.SR // 24
    rms = np.array([float(np.sqrt(np.mean(voice_track[i:i + hop] ** 2))) for i in range(0, len(voice_track), hop)])
    env = np.clip(rms / (np.percentile(rms[rms > 0], 95) if (rms > 0).any() else 1), 0, 1)
    env = np.convolve(env, np.ones(3) / 3, mode="same")  # smooth so the bob looks natural
    timings[-1]["end"] = round(total, 3)
    mix = voice_track + tts.ambient_bed(total, seed)
    raw = work / "mix.wav"
    sf.write(raw, np.clip(mix, -1, 1), tts.SR)
    master = work / "master.wav"
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(raw), "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                    "-ar", "48000", "-ac", "1", str(master)], check=True)
    return master, timings, total, [round(float(x), 3) for x in env]


def page_spec(plan: dict, timings: list[dict], total: float, cfg: dict, env: list | None = None) -> dict:
    d = plan["design"]
    fonts = D.FONT_PAIRS[d["font_pair"]]
    logo = ROOT / cfg["brand"]["logo"]
    scenes = []
    for sc, tm in zip(plan["scenes"], timings):
        art = sc.get("art")
        scenes.append({"type": sc["type"], "content": sc["content"], "start": tm["start"], "end": tm["end"],
                       "speech": tm.get("speech"), "words": sc["narration"].split(),
                       "art": Path(art).resolve().as_uri() if art and Path(art).exists() else None,
                       "mascot": sc.get("mascot", "none")})
    masc = ROOT / cfg.get("art", {}).get("mascot", "assets/mascot/presenter.png")
    return {
        "design": {**d, "fonts": list(fonts),
                   "font_urls": {f: (ROOT / "fonts" / D.FONT_FILES[f]).as_uri() for f in set(fonts)}},
        "logo": "data:image/png;base64," + base64.b64encode(logo.read_bytes()).decode(),
        "series_label": plan["series_label"], "scenes": scenes, "duration": total,
        "safe": cfg["reel"]["safe_zone"], "min_font": cfg["reel"]["min_font_px"],
        "min_contrast": cfg["qa"]["min_contrast"],
        "mascot": ("data:image/png;base64," + base64.b64encode(masc.read_bytes()).decode()) if masc.exists() else None,
        "env": env or [], "fps": cfg["reel"]["fps"],
    }


def render(plan: dict, out_dir: Path, cfg: dict, use_tts: bool = True) -> dict:
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    fps, W, H = cfg["reel"]["fps"], cfg["reel"]["width"], cfg["reel"]["height"]
    master, timings, total, env = build_audio(plan["scenes"], plan["voice"], out_dir / "_audio", use_tts,
                                         seed=zlib.crc32(plan["lesson_id"].encode()) % 10_000)
    spec = page_spec(plan, timings, total, cfg, env)
    frames = int(round(total * fps))
    probe_at = {int((tm["end"] - 0.25) * fps): i for i, tm in enumerate(timings)}
    keydir = out_dir / "keyframes"
    keydir.mkdir(exist_ok=True)
    video_only, final, cover = out_dir / "_video.mp4", out_dir / "reel.mp4", out_dir / "cover.jpg"
    enc = subprocess.Popen([ffmpeg(), "-y", "-loglevel", "error", "-f", "image2pipe", "-vcodec", "mjpeg",
                            "-framerate", str(fps), "-i", "-", "-vf", "scale=out_range=tv,format=yuv420p",
                            "-c:v", "libx264", "-profile:v", "high", "-pix_fmt", "yuv420p", "-color_range", "tv", "-preset", "veryfast", "-crf", "20", "-r", str(fps),
                            str(video_only)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    probes, fit_k = [], []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
            page.goto(TEMPLATE.as_uri(), wait_until="load")
            fit_k = page.evaluate("s => window.initReel(s)", spec)
            for f in range(frames):
                t = f / fps
                page.evaluate(f"window.renderAtTime({t:.4f})")
                jpg = page.screenshot(type="jpeg", quality=90)
                enc.stdin.write(jpg)
                if f in probe_at:
                    i = probe_at[f]
                    probe = page.evaluate("window.qaProbe()")
                    kf = keydir / f"scene_{i:02d}.jpg"
                    kf.write_bytes(jpg)
                    probes.append({"scene": i, "type": plan["scenes"][i]["type"], "t": round(t, 2),
                                   "frame": str(kf), **probe})
                if f == min(frames - 1, int(0.25 * fps)):  # the cover scene is fully drawn from frame 0
                    cover.write_bytes(jpg)
            browser.close()
    finally:
        enc.stdin.close()
        err = enc.stderr.read().decode(errors="replace")
        if enc.wait() != 0:
            raise RuntimeError("ffmpeg encode failed: " + err[-500:])
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(video_only), "-i", str(master),
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart",
                    "-shortest", str(final)], check=True)
    video_only.unlink(missing_ok=True)
    meta = {"duration": round(total, 2), "frames": frames, "fps": fps, "timings": timings,
            "fit_k": fit_k, "probes": probes, "video": str(final), "cover": str(cover),
            "voice_track": str(master)}
    (out_dir / "render.json").write_text(json.dumps(meta, indent=2))
    return meta
