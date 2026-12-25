"""Deterministic reel renderer: Telugu voice-over (IndicF5 / Kokoro) + Playwright frames + FFmpeg.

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

from . import audio_fx as FX
from . import design as D
from . import sfx as MEME
from . import characters as CH
from . import tts

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).resolve().parent / "template.html"
# dataaitelugu's own house style (reel.template = "motion"): bold type, one violet word, halftone dots.
MOTION_TEMPLATE = Path(__file__).resolve().parent / "motion.html"
HOUSE_FONTS = {"display": "Archivo", "body": "DMSans", "mono": "JetBrainsMono"}


def template_for(cfg: dict) -> Path:
    return MOTION_TEMPLATE if cfg.get("reel", {}).get("template", "motion") == "motion" else TEMPLATE
LEAD, GAP_MIN, TAIL = 0.35, 0.2, 0.6


def trim_silence(audio: np.ndarray, thresh: float = 0.01, keep: float = 0.06) -> np.ndarray:
    """Cut the dead air a TTS engine leaves at the start and end of a line (pauses are added on purpose)."""
    loud = np.flatnonzero(np.abs(audio) > thresh)
    if loud.size == 0:
        return audio
    pad = int(tts.SR * keep)
    return audio[max(0, loud[0] - pad): min(audio.size, loud[-1] + pad)]


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def build_audio(scenes: list[dict], voice: str, work: Path, use_tts: bool = True, seed: int = 0):
    """Voice track for the reel. The voice engine is picked once for the whole reel
    (tts.voice_reel); returns (master_wav, timings, total_sec, mouth_envelope, voice_info)."""
    work.mkdir(parents=True, exist_ok=True)
    parts, timings, cursor = [np.zeros(int(tts.SR * LEAD), np.float32)], [], LEAD
    if use_tts:
        info = tts.voice_reel(scenes, work / "voice", kokoro_voice=voice)
        wavs = [Path(f) for f in info["files"]]
    else:
        info = {"engine": "silence", "tried": [], "reference": "none"}
        wavs = []
        for i, sc in enumerate(scenes):
            wav = work / f"scene_{i}.wav"
            tts.silence(max(2.0, len(sc["narration"].split()) / 2.6), wav)
            wavs.append(wav)
    key = f"{seed}"
    for i, (sc, wav) in enumerate(zip(scenes, wavs)):
        audio, sr = sf.read(wav, dtype="float32")
        assert sr == tts.SR, sr
        audio = trim_silence(audio)
        dur = len(audio) / sr
        gap = max(GAP_MIN, FX.pause_after(sc, i, len(scenes), key)) if i < len(scenes) - 1 else GAP_MIN
        tag = sc.get("sfx") if sc.get("sfx") in MEME.TAGS else None
        if tag:  # the reaction sound plays in the pause after the punchline, so the pause makes room for it
            gap = max(gap, MEME.LENGTH[tag] * 0.85)
        start = cursor if i else 0.0
        end = cursor + dur + gap
        timings.append({"start": round(start, 3), "end": round(end, 3), "speech": [round(cursor, 3), round(cursor + dur, 3)],
                        "pause_after": round(gap, 2), "emotion": sc.get("emotion") or "calm",
                        "type": sc.get("type"), **({"sfx": tag} if tag else {})})
        parts += [audio, np.zeros(int(tts.SR * gap), np.float32)]
        cursor = end
    parts.append(np.zeros(int(tts.SR * TAIL), np.float32))
    voice_track = np.concatenate(parts)
    total = len(voice_track) / tts.SR
    hop = tts.SR // 24
    rms = np.array([float(np.sqrt(np.mean(voice_track[i:i + hop] ** 2))) for i in range(0, len(voice_track), hop)])
    env = np.clip(rms / (np.percentile(rms[rms > 0], 95) if (rms > 0).any() else 1), 0, 1)
    env = np.convolve(env, np.ones(3) / 3, mode="same")  # smooth so the bob looks natural
    timings[-1]["end"] = round(total, 3)
    sound = FX.mix(voice_track, timings, key, FX.config())
    sf.write(work / "voice.wav", voice_track, tts.SR)   # QA measures pauses and pitch on these
    sf.write(work / "bed.wav", sound["bed"], tts.SR)
    raw = work / "mix.wav"
    sf.write(raw, sound["mix"], tts.SR)
    master = work / "master.wav"
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(raw), "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                    "-ar", "48000", "-ac", "1", str(master)], check=True)
    return master, timings, total, [round(float(x), 3) for x in env], info


def _scene_image(sc: dict):
    rel = (sc.get("content") or {}).get("image")
    if not rel:
        return None
    from engine.assets_b64 import ASSETS
    if rel in ASSETS:
        return "data:image/webp;base64," + ASSETS[rel]
    path = ROOT / rel
    if not path.exists():
        return None
    import base64 as _b64
    mime = "image/webp" if path.suffix == ".webp" else "image/png"
    return f"data:{mime};base64," + _b64.b64encode(path.read_bytes()).decode()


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
                       "mascot": sc.get("mascot", "none"), "sticker": sc.get("sticker") or "",
                       "emotion": sc.get("emotion") or "calm",
                       "gesture": (sc.get("content") or {}).get("gesture") or sc.get("gesture") or "",
                       "image": _scene_image(sc)})
    masc = ROOT / cfg.get("art", {}).get("mascot", "assets/mascot/presenter.png")
    return {
        "design": {**d, "fonts": list(fonts),
                   "font_urls": {f: (ROOT / "fonts" / D.FONT_FILES[f]).as_uri() for f in set(fonts)}},
        "logo": "data:image/png;base64," + base64.b64encode(logo.read_bytes()).decode(),
        "series_label": plan["series_label"], "scenes": scenes, "duration": total,
        "safe": cfg["reel"]["safe_zone"], "min_font": cfg["reel"]["min_font_px"],
        "min_contrast": cfg["qa"]["min_contrast"],
        "mascot": ("data:image/png;base64," + base64.b64encode(masc.read_bytes()).decode()) if masc.exists() else None,
        "env": env or [], "fps": cfg["reel"]["fps"], "characters": CH.cast(),
        "brand": cfg["brand"].get("colors", {}),
        "house_font_names": HOUSE_FONTS,
        "house_fonts": {f: (ROOT / "fonts" / D.FONT_FILES[f]).as_uri() for f in HOUSE_FONTS.values()},
    }


def render(plan: dict, out_dir: Path, cfg: dict, use_tts: bool = True) -> dict:
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    fps, W, H = cfg["reel"]["fps"], cfg["reel"]["width"], cfg["reel"]["height"]
    master, timings, total, env, voice_info = build_audio(plan["scenes"], plan["voice"], out_dir / "_audio", use_tts,
                                         seed=zlib.crc32(plan["lesson_id"].encode()) % 10_000)
    spec = page_spec(plan, timings, total, cfg, env)
    spec["design"] = {**spec["design"], "seed": zlib.crc32(plan["lesson_id"].encode()) % 7}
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
            page.goto(template_for(cfg).as_uri(), wait_until="load")
            fit_k = page.evaluate("s => window.initReel(s)", spec)
            memes = page.evaluate("window.__memes || []")  # where each reaction sticker went (or why it was dropped)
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
    meta = {"template": template_for(cfg).stem, "duration": round(total, 2), "frames": frames, "fps": fps, "timings": timings,
            "fit_k": fit_k, "memes": memes, "probes": probes, "video": str(final), "cover": str(cover),
            "voice_track": str(master), "voice_only": str(out_dir / "_audio" / "voice.wav"),
            "bed_track": str(out_dir / "_audio" / "bed.wav"), "voice_engine": voice_info["engine"],
            "voice_tried": voice_info.get("tried", []), "voice_reference": voice_info.get("reference"),
            "voice_moods": voice_info.get("moods", []), "mood_references": voice_info.get("mood_references", []),
            "voice_reference_profile": voice_info.get("reference_profile")}
    (out_dir / "render.json").write_text(json.dumps(meta, indent=2))
    return meta
