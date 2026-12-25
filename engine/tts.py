"""Voice-over on CPU, open models only, no cloud TTS.

Kokoro-82M (Apache-2.0, via kokoro-onnx) is the voice. If it fails (model
download, a voice that produces silence), Piper (MIT, rhasspy/piper-voices)
reads the scene instead, so a TTS hiccup never costs a reel."""

from __future__ import annotations

import os
import re
import urllib.request
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf

KOKORO_DIR = Path(os.environ.get("KOKORO_DIR", Path.home() / ".cache" / "kokoro"))
BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
SR = 24000

SAY = [(r"@?dataaimentor", "Data A.I. Mentor"), (r"\bSQL\b", "sequel"), (r"\bETL\b", "E T L"),
       (r"\bELT\b", "E L T"), (r"\bAPI\b", "A P I"), (r"\bAPIs\b", "A P Is"), (r"\bLLMs?\b", "L L M"),
       (r"\bdbt\b", "D B T"), (r"\bCDC\b", "C D C"), (r"\bGCP\b", "G C P"), (r"\bAWS\b", "A W S"),
       (r"\bK8s\b", "Kubernetes"), (r"\bRAG\b", "rag"), (r"\bJSON\b", "jay-son"), (r"\bYAML\b", "yamel"),
       (r"\bS3\b", "S 3"), (r"->|→", " to "), (r"`", "")]


def spoken(text: str) -> str:
    out = text
    for pat, rep in SAY:
        out = re.sub(pat, rep, out)
    return re.sub(r"\s+", " ", out).strip()


def ensure_models() -> Path:
    KOKORO_DIR.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        path = KOKORO_DIR / name
        if not path.exists() or path.stat().st_size < 1_000_000:
            tmp = path.with_suffix(".part")
            urllib.request.urlretrieve(BASE + name, tmp)
            tmp.replace(path)
    return KOKORO_DIR


@lru_cache(maxsize=1)
def _engine():
    from kokoro_onnx import Kokoro
    d = ensure_models()
    return Kokoro(str(d / FILES[0]), str(d / FILES[1]))


def _kokoro(text: str, voice: str, speed: float) -> tuple[np.ndarray, int]:
    samples, sr = _engine().create(spoken(text), voice=voice, speed=speed, lang="en-us")
    samples = np.asarray(samples, dtype=np.float32)
    if samples.size < sr * 0.5 or float(np.abs(samples).max()) < 0.01:
        raise RuntimeError(f"Kokoro produced silent or empty audio for voice {voice}")
    return samples, sr


PIPER_DIR = Path(os.environ.get("PIPER_DIR", Path.home() / ".cache" / "piper"))
PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/{loc}/{name}/{q}/{voice}.onnx"


def _piper_voice_files(voice: str) -> Path:
    """Download a Piper voice (e.g. en_US-lessac-medium) once; returns the .onnx path."""
    PIPER_DIR.mkdir(parents=True, exist_ok=True)
    onnx = PIPER_DIR / f"{voice}.onnx"
    loc, name, q = voice.split("-", 2)
    url = PIPER_BASE.format(loc=loc, name=name, q=q, voice=voice)
    for path, src in ((onnx, url), (onnx.with_suffix(".onnx.json"), url + ".json")):
        if not path.exists() or path.stat().st_size < 100:
            tmp = path.with_suffix(path.suffix + ".part")
            urllib.request.urlretrieve(src, tmp)
            tmp.replace(path)
    return onnx


@lru_cache(maxsize=2)
def _piper_engine(voice: str):
    from piper import PiperVoice
    return PiperVoice.load(str(_piper_voice_files(voice)))


def _piper(text: str, voice: str) -> tuple[np.ndarray, int]:
    pv = _piper_engine(voice)
    sr = int(getattr(pv.config, "sample_rate", 22050))
    try:  # piper-tts >= 1.3: synthesize() yields AudioChunk objects
        chunks = list(pv.synthesize(spoken(text)))
        samples = np.concatenate([np.asarray(c.audio_float_array, dtype=np.float32) for c in chunks])
    except TypeError:  # piper-tts 1.2: synthesize_stream_raw() yields int16 bytes
        raw = b"".join(pv.synthesize_stream_raw(spoken(text)))
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    if samples.size < sr * 0.5 or float(np.abs(samples).max()) < 0.01:
        raise RuntimeError(f"Piper produced silent or empty audio for voice {voice}")
    return samples, sr


def resample(samples: np.ndarray, sr: int, target: int = SR) -> np.ndarray:
    if sr == target:
        return samples
    n = int(round(samples.size * target / sr))
    return np.interp(np.linspace(0, samples.size - 1, n), np.arange(samples.size), samples).astype(np.float32)


def fallback_voice() -> str:
    try:
        from agents import store
        return store.config()["models"]["tts"].get("fallback", {}).get("voice", "en_US-lessac-medium")
    except Exception:  # noqa: BLE001
        return "en_US-lessac-medium"


def synth(text: str, voice: str, out_wav: Path, speed: float = 1.02) -> float:
    try:
        samples, sr = _kokoro(text, voice, speed)
    except Exception as exc:  # noqa: BLE001 - fall back to Piper, then give up
        print(f"[tts] Kokoro failed ({type(exc).__name__}: {str(exc)[:120]}); using Piper", flush=True)
        try:
            samples, sr = _piper(text, fallback_voice())
        except Exception as exc2:  # noqa: BLE001
            raise RuntimeError(f"Kokoro and Piper both failed: {exc} | {exc2}") from exc
        samples = resample(samples, sr)
        sr = SR
    sf.write(out_wav, samples, sr)
    return samples.size / sr


def silence(seconds: float, out_wav: Path) -> float:
    sf.write(out_wav, np.zeros(int(SR * seconds), dtype=np.float32), SR)
    return seconds


def ambient_bed(seconds: float, seed: int) -> np.ndarray:
    """Quiet synthesized pad so the reel never sits in dead silence."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(SR * seconds)) / SR
    roots = rng.choice([110.0, 123.47, 130.81, 146.83, 164.81], size=4)
    out = np.zeros_like(t)
    for i, f in enumerate(roots):
        seg = (t // 4.0).astype(int) % 4 == i
        for mult in (1, 1.5, 2, 2.5):
            out += seg * np.sin(2 * np.pi * f * mult * t) / 4
    env = np.minimum(1, np.minimum(t / 1.0, (seconds - t) / 1.0))
    return (out * env * 0.05).astype(np.float32)
