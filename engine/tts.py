"""Voice-over on CPU, open models only, no cloud TTS.

PUBLISH PATH IS IndicF5-ONLY in his cloned voice (config engines=["indicf5"],
publish_require_clone=true): the VOICE_REF_B64/VOICE_REF_TEXT secrets he updated
into this repo from the guides voice. No silent Kokoro fallback for published
reels - a missing reference or an IndicF5 failure raises loudly (after retries)
so the reel is held, never posted in the wrong voice. VOICE_ENGINES=kokoro
overrides only for local proofs. One reel never switches voice half way:

  indicf5     AI4Bharat IndicF5 in its own venv (VOICE_INDICF5_PYTHON), reading
              each scene's Telugu-script `say` line in the cloned reference voice.
  kokoro      Kokoro-82M in this env, reading `say` through espeak-ng's Telugu
              phonemes with a Hindi voice (Kokoro has no Telugu voice of its own).

The reference clip for cloning never lives in the repo: it comes from the
VOICE_REF_B64 secret (base64 of a short clip), with its exact words in
VOICE_REF_TEXT when set. Without it, IndicF5 clones a Kokoro clip whose words
are known. English `synth` (Kokoro, then Piper) is kept for tests and tools."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf

KOKORO_DIR = Path(os.environ.get("KOKORO_DIR", Path.home() / ".cache" / "kokoro"))
BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
SR = 24000

SAY = [(r"@?dataaitelugu", "Data A.I. Telugu"), (r"@?dataaimentor", "Data A.I. Mentor"), (r"\bSQL\b", "sequel"), (r"\bETL\b", "E T L"),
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


# --- Telugu voice chain -------------------------------------------------------


ENGINES = ("indicf5", "kokoro")  # Chatterbox was dropped: it did not sound like him (his call, Dec 25)
CLI = Path(__file__).with_name("voice_cli.py")
CLEAN_FILTER = ("highpass=f=80,lowpass=f=9000,afftdn=nr=14:nf=-50:tn=1,"
                "silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:"
                "stop_duration=0.6:stop_threshold=-45dB,loudnorm=I=-18:TP=-1.5:LRA=11,alimiter=limit=0.9")
# Known words for the fallback reference clip (Kokoro speaks it, IndicF5 clones it).
FALLBACK_REF_TEXT = "నమస్కారం, ఈ రోజు మనం డేటా గురించి ఒక చిన్న విషయం సింపుల్ గా నేర్చుకుందాం."


class VoiceError(RuntimeError):
    pass


def tts_cfg() -> dict:
    try:
        from agents import store
        return store.config()["models"]["tts"]
    except Exception:  # noqa: BLE001
        return {}


def engine_order(cfg: dict | None = None) -> list[str]:
    """VOICE_ENGINES (comma list) overrides config; unknown names are dropped."""
    cfg = cfg if cfg is not None else tts_cfg()
    raw = os.environ.get("VOICE_ENGINES", "").strip()
    order = [e.strip() for e in raw.split(",")] if raw else list(cfg.get("engines") or ENGINES)
    kept = [e for e in dict.fromkeys(order) if e in ENGINES]
    return kept or list(ENGINES)  # an old list naming only removed engines still gets a voice


def engine_text(engine: str, scene: dict) -> str:
    """The line an engine reads: the Telugu-script `say` line (IndicF5 and Kokoro)."""
    if engine in ("indicf5", "kokoro"):
        say = str(scene.get("say") or "").strip()
        if not say:
            raise VoiceError(f"{engine} needs the Telugu-script 'say' line, and this scene has none")
        return say
    raise VoiceError(f"unknown voice engine {engine}")


def venv_python(engine: str) -> str | None:
    var = {"indicf5": "VOICE_INDICF5_PYTHON"}.get(engine)
    py = os.environ.get(var or "", "").strip()
    return py if py and Path(py).exists() else None


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


EMOTIONS = ("excited", "surprised", "curious", "calm", "serious")
# How each mood changes the delivery on every engine: tempo factor and loudness (dB).
# Kept small on purpose: big tempo and loudness swings made his cloned voice sound pleading (his feedback, Dec 25).
MOOD = {"excited": (1.03, 1.0), "surprised": (1.02, 0.5), "curious": (1.0, 0.3),
        "calm": (1.0, 0.0), "serious": (0.98, -0.5)}


def emotion_of(scene: dict, index: int = 1) -> str:
    """The line's mood: the script's tag, else the hook is excited and the rest calm."""
    e = str(scene.get("emotion") or "").lower().strip()
    if e in EMOTIONS:
        return e
    return "excited" if index == 0 or scene.get("type") == "cover" else "calm"


def mood_references(work: Path) -> dict[str, tuple[Path, str]]:
    """Reference clips recorded in a mood: VOICE_REF_B64_EXCITED (+ VOICE_REF_TEXT_EXCITED) and so on.

    IndicF5 copies the delivery of the clip it clones, so an excited clip gives an excited line."""
    out = {}
    for e in EMOTIONS:
        if not os.environ.get(f"VOICE_REF_B64_{e.upper()}", "").strip():
            continue
        env = {"VOICE_REF_B64": os.environ[f"VOICE_REF_B64_{e.upper()}"],
               "VOICE_REF_TEXT": os.environ.get(f"VOICE_REF_TEXT_{e.upper()}", "")}
        sub = work / f"mood_{e}"
        old = {k: os.environ.get(k) for k in ("VOICE_REF_B64", "VOICE_REF_TEXT", "VOICE_REF_PATH")}
        try:
            os.environ.update(env)
            os.environ.pop("VOICE_REF_PATH", None)
            ref, text = prepare_reference(sub)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        if ref is not None:
            out[e] = (ref, text)
    return out


def shape_mood(path: Path, emotion: str, tempo: bool = True) -> None:
    """Nudge a voiced line toward its mood: a little faster and louder when excited, slower and softer when serious."""
    t, db = MOOD.get(emotion, MOOD["calm"])
    if (not tempo or abs(t - 1) < 1e-3) and abs(db) < 1e-3:
        return
    filt = (f"atempo={t:.3f}," if tempo and abs(t - 1) >= 1e-3 else "") + f"volume={db:.1f}dB,alimiter=limit=0.95"
    tmp = path.with_suffix(".mood.wav")
    proc = subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", str(path), "-af", filt, "-ar", str(SR), "-ac", "1",
                           str(tmp)], capture_output=True, text=True, timeout=120)
    if proc.returncode == 0 and tmp.exists():
        tmp.replace(path)
    else:
        tmp.unlink(missing_ok=True)


def prepare_reference(work: Path) -> tuple[Path | None, str]:
    """Decode VOICE_REF_B64 (or VOICE_REF_PATH) into a cleaned 24 kHz WAV; (None, "") if absent or unusable."""
    work.mkdir(parents=True, exist_ok=True)
    raw = None
    b64 = os.environ.get("VOICE_REF_B64", "").strip()
    if b64:
        try:
            data = base64.b64decode(b64, validate=False)
        except (binascii.Error, ValueError):
            print("[tts] VOICE_REF_B64 is not valid base64", flush=True)
            return None, ""
        if len(data) < 2000:
            print("[tts] VOICE_REF_B64 is too short to be a voice clip", flush=True)
            return None, ""
        raw = work / "ref_raw.bin"
        raw.write_bytes(data)
    elif os.environ.get("VOICE_REF_PATH") and Path(os.environ["VOICE_REF_PATH"]).exists():
        raw = Path(os.environ["VOICE_REF_PATH"])
    if raw is None:
        return None, ""
    ref = work / "ref_clean.wav"
    proc = subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", str(raw), "-ac", "1", "-af", CLEAN_FILTER,
                           "-ar", str(SR), str(ref)], capture_output=True, text=True, timeout=120)
    if raw.parent == work:
        raw.unlink(missing_ok=True)
    if proc.returncode != 0 or not ref.exists() or ref.stat().st_size < 48_000:
        print(f"[tts] voice reference could not be cleaned: {proc.stderr[-200:]}", flush=True)
        return None, ""
    text = os.environ.get("VOICE_REF_TEXT", "").strip()
    # A shorter reference is much faster. The cut lands in the longest pause before max_ref_sec, so it ends
    # on a sentence; VOICE_REF_TEXT, when set, must be the words of that first part of the clip.
    trim_reference(ref, float(os.environ.get("VOICE_REF_MAX_SEC") or tts_cfg().get("max_ref_sec", 9)))
    return ref, text


def trim_reference(ref: Path, max_sec: float) -> float:
    """Cut a long reference clip at its quietest moment before max_sec.

    IndicF5 redoes the whole reference on every line, so a 15 s clip costs far more CPU time
    than an 8 s one."""
    a, sr = sf.read(ref, dtype="float32")
    a = a.reshape(-1) if a.ndim == 1 else a.mean(axis=1)
    if max_sec <= 0 or a.size <= sr * max_sec:
        return a.size / sr
    lo, hi, hop = int(sr * max(3.0, max_sec - 4.0)), int(sr * max_sec), int(sr * 0.02)
    win = a[lo:hi]
    frames = win[: win.size // hop * hop].reshape(-1, hop)
    energy = np.sqrt((frames ** 2).mean(axis=1))
    quiet = energy < max(1e-4, 0.12 * float(np.percentile(energy, 90)))
    best, run, start, best_start = 0, 0, 0, None
    for i, q in enumerate(quiet):  # the longest pause in the window is the end of a sentence
        run = run + 1 if q else 0
        if run == 1:
            start = i
        if run > best:
            best, best_start = run, start
    if best_start is not None and best >= 5:  # at least 0.1 s of quiet
        cut = lo + (best_start + best // 2) * hop
    else:
        cut = lo + int(np.argmin(energy)) * hop + hop // 2
    fade = min(int(sr * 0.03), cut)
    out = a[:cut].copy()
    out[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    sf.write(ref, out, sr)
    print(f"[tts] reference clip cut from {a.size / sr:.1f}s to {cut / sr:.1f}s", flush=True)
    return cut / sr


def _kokoro_te(text: str, voice: str, speed: float | None = None) -> tuple[np.ndarray, int]:
    speed = speed if speed is not None else float(tts_cfg().get("kokoro_speed", 1.1))
    samples, sr = _engine().create(text, voice=voice, speed=speed, lang="te")
    samples = np.asarray(samples, dtype=np.float32)
    if samples.size < sr * 0.5 or float(np.abs(samples).max()) < 0.01:
        raise RuntimeError(f"Kokoro (Telugu) produced silent or empty audio for voice {voice}")
    return samples, sr


def _write(path: Path, samples: np.ndarray, sr: int) -> None:
    sf.write(path, resample(np.asarray(samples, dtype=np.float32), sr), SR)


def _run_cli(engine: str, jobs: list[dict], work: Path, ref: Path | None, ref_text: str, budget: float) -> None:
    py = venv_python(engine)
    if not py:
        raise VoiceError(f"{engine} is not installed on this runner")
    jf = work / f"jobs_{engine}.json"
    jf.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
    cmd = [py, str(CLI), "--mode", engine, "--jobs", str(jf), "--budget", str(budget)]
    if ref is not None:
        cmd += ["--ref", str(ref), "--ref-text", ref_text]
    try:  # progress lines show live in the log; errors are kept for the message
        proc = subprocess.run(cmd, stdout=None, stderr=subprocess.PIPE, text=True, timeout=budget + 300)
    except subprocess.TimeoutExpired as exc:
        raise VoiceError(f"{engine} timed out after {budget + 300:.0f}s") from exc
    if proc.returncode != 0:
        out = (proc.stderr or proc.stdout or "").strip()
        last = next((l for l in reversed(out.splitlines()) if re.search(r"(Error|Exception|Killed|Abort)", l)), "")
        print(f"[tts] {engine} exited with code {proc.returncode}; output tail:\n{out[-3000:]}", flush=True)
        raise VoiceError(f"{engine} failed (exit {proc.returncode}): {last[:200] or out[-300:]}")


def _check_files(files: list[Path]) -> None:
    for f in files:
        if not f.exists():
            raise VoiceError(f"no audio written for {f.name}")
        a, sr = sf.read(f, dtype="float32")
        if a.size < sr * 0.3 or float(np.abs(a).max()) < 0.01:
            raise VoiceError(f"silent audio for {f.name}")


def voice_reel(scenes: list[dict], work: Path, cfg: dict | None = None, kokoro_voice: str | None = None) -> dict:
    """Voice every scene with the first engine that manages the whole reel.

    Returns {"engine", "files", "tried": [{"engine", "error"}]}. Raises
    VoiceError when every engine failed, so the reel is never published silent.
    """
    cfg = cfg if cfg is not None else tts_cfg()
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    budget = float(os.environ.get("VOICE_BUDGET_SECONDS", cfg.get("budget_sec", 900)))
    kvoice = kokoro_voice or cfg.get("kokoro_te_voice", "hf_alpha")
    tried: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="voiceref-") as tmp:
        ref, ref_text = prepare_reference(Path(tmp))
        mood_refs = mood_references(Path(tmp))
        moods = [emotion_of(sc, i) for i, sc in enumerate(scenes)]
        order = engine_order(cfg)
        require_clone = bool(cfg.get("publish_require_clone")) and not os.environ.get("VOICE_ENGINES", "").strip()
        if require_clone and ref is None:
            raise VoiceError("publish voice gate: VOICE_REF_B64/VOICE_REF_TEXT secret reference is missing or "
                             "unusable; refusing to voice a publishable reel in any other voice")
        if require_clone:
            order = [e for e in order if e == "indicf5"] or ["indicf5"]
        retries = int(cfg.get("indicf5_retries", 0)) if require_clone else 0
        for engine in order:
            out = work / engine
            out.mkdir(parents=True, exist_ok=True)
            files = [out / f"scene_{i}.wav" for i in range(len(scenes))]
            try:
                texts = [engine_text(engine, sc) for sc in scenes]
                if engine == "kokoro":
                    base = float(cfg.get("kokoro_speed", 1.1))
                    for text, f, mood in zip(texts, files, moods):
                        _write(f, *_kokoro_te(text, kvoice, speed=round(base * MOOD[mood][0], 3)))
                else:
                    r, rt = ref, ref_text
                    if engine == "indicf5" and r is None:  # clone a Kokoro clip whose words we know
                        r, rt = Path(tmp) / "kokoro_ref.wav", FALLBACK_REF_TEXT
                        _write(r, *_kokoro_te(FALLBACK_REF_TEXT, kvoice))
                    jobs = []
                    if engine == "indicf5" and cfg.get("indicf5_calm_punctuation", True):
                        texts = [t.replace("!", ".") for t in texts]  # "!" made the clone sound pleading
                    for t, f, mood in zip(texts, files, moods):
                        job = {"text": t, "out": str(f), "emotion": mood}
                        if engine == "indicf5" and mood in mood_refs:
                            job["ref"], job["ref_text"] = str(mood_refs[mood][0]), mood_refs[mood][1]
                        jobs.append(job)
                    for attempt in range(retries + 1):
                        try:
                            _run_cli(engine, jobs, out, r, rt, budget)
                            break
                        except VoiceError:
                            if attempt >= retries:
                                raise
                            print(f"[tts] {engine} attempt {attempt + 1} failed; retrying (publish gate)", flush=True)
                _check_files(files)
                for f, mood in zip(files, moods):  # Kokoro's pace already follows the mood; the clone engines get it here
                    shape_mood(f, mood, tempo=engine != "kokoro" and not (engine == "indicf5" and mood in mood_refs))
            except Exception as exc:  # noqa: BLE001 - next engine
                msg = f"{type(exc).__name__}: {str(exc)[:300]}"
                print(f"[tts] {engine} could not voice the reel ({msg}); trying the next voice", flush=True)
                tried.append({"engine": engine, "error": msg})
                continue
            tried.append({"engine": engine, "error": None})
            profile = None
            if engine == "indicf5" and ref is not None:
                try:
                    from engine import audio_fx as FX
                    data, sr_ = sf.read(ref, dtype="float32")
                    profile = FX.voice_profile(resample(data.reshape(-1) if data.ndim == 1 else data.mean(axis=1), sr_))
                except Exception as exc:  # noqa: BLE001 - the check is skipped, the reel still renders
                    print(f"[tts] could not measure the reference clip: {exc}", flush=True)
            return {"engine": engine, "reference_profile": profile, "files": [str(f) for f in files], "tried": tried, "moods": moods,
                    "mood_references": sorted(mood_refs) if engine == "indicf5" else [],
                    "reference": "secret" if ref is not None else ("kokoro" if engine == "indicf5" else "none")}
    raise VoiceError("no voice engine could voice this reel: "
                     + "; ".join(f"{t['engine']}: {t['error']}" for t in tried))
