"""The reel's sound around the voice: human pauses, soft BGM, transition cues.

Everything here is synthesised with numpy, so there is nothing to license:

  bed()      a soft lo-fi bed (warm chord pad, gentle pulse, hi-hat ticks), its key,
             chords and tempo picked from the reel's seed. Ported from
             dataaimentor-content-platform renderers/bgm.py (voice v2).
  whoosh()   a short filtered-noise sweep on scene changes.
  pop()      a soft click when the cover title and the recap land.
  mix()      voice + bed ducked under speech (louder in pauses) + cues.
  pause_after()  how long to breathe after a scene: longer after a question or
             the hook, shorter mid-explanation, never the same every time.

The voice-only track and the bed are saved next to the mix, so Video QA can
measure the pauses, the pitch movement and how far the music sits under the voice.
"""

from __future__ import annotations

import hashlib

import numpy as np

SR = 24000
PROGRESSIONS = [[0, -4, -7, -2], [0, 5, -3, -5], [0, -5, -3, -7], [0, 3, -2, 5]]


def config() -> dict:
    try:
        from agents import store
        return store.config().get("audio", {})
    except Exception:  # noqa: BLE001
        return {}


def _seed(key: str) -> int:
    return int(hashlib.sha256(str(key).encode()).hexdigest()[:8], 16)


def bed(duration: float, key: str = "reel", sr: int = SR) -> np.ndarray:
    s = _seed(key)
    rng = np.random.default_rng(s)
    bpm = 72 + s % 16
    beat = 60.0 / bpm
    base = 220.0 * 2 ** (((s // 7) % 7 - 3) / 12)
    prog = PROGRESSIONS[(s // 3) % len(PROGRESSIONS)]
    n = int(duration * sr)
    t = np.arange(n) / sr
    out = np.zeros(n)
    bar = beat * 4
    for k in range(int(duration / bar) + 1):
        root = base * 2 ** (prog[k % len(prog)] / 12)
        a, b = int(k * bar * sr), min(n, int((k + 1) * bar * sr))
        if a >= n:
            break
        tt = t[a:b] - t[a]
        env = np.minimum(1, tt / 0.6) * np.minimum(1, (bar - tt) / 0.6)
        for ratio, amp in ((1, .22), (1.1892, .16), (1.4983, .14), (2, .06)):
            out[a:b] += amp * env * np.sin(2 * np.pi * root * ratio * tt + rng.random())
        out[a:b] += .10 * env * np.sin(2 * np.pi * root / 2 * tt)
    for k in range(int(duration / beat)):
        a = int(k * beat * sr)
        L = min(int(.18 * sr), n - a)
        if L <= 0:
            break
        tt = np.arange(L) / sr
        out[a:a + L] += .18 * np.exp(-tt * 18) * np.sin(2 * np.pi * 55 * tt)
        h = int((k + .5) * beat * sr)
        if h + 800 < n:
            out[h:h + 800] += .03 * rng.standard_normal(800) * np.exp(-np.arange(800) / 120)
    fade = int(min(1.5, duration / 4) * sr)
    if fade:
        out[:fade] *= np.linspace(0, 1, fade)
        out[-fade:] *= np.linspace(1, 0, fade)
    return (out / (np.abs(out).max() or 1) * .6).astype(np.float32)


def whoosh(seed: int = 0, sr: int = SR, seconds: float = 0.35) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(sr * seconds)
    noise = rng.standard_normal(n)
    # crude band-pass that sweeps upward: moving average with a shrinking window
    out = np.empty(n)
    for i in range(n):
        w = int(40 - 34 * i / n) or 1
        out[i] = noise[max(0, i - w):i + 1].mean()
    env = np.sin(np.pi * np.arange(n) / n) ** 2
    return (out * env / (np.abs(out * env).max() or 1) * .5).astype(np.float32)


def pop(sr: int = SR) -> np.ndarray:
    n = int(sr * 0.09)
    t = np.arange(n) / sr
    return (np.sin(2 * np.pi * (900 - 4000 * t) * t) * np.exp(-t * 55) * .5).astype(np.float32)


def pause_after(scene: dict, i: int, total: int, seed: str) -> float:
    """Seconds of breath after scene i. Varied so the rhythm never sounds machine-made."""
    if i == total - 1:
        return 0.0
    text = str(scene.get("narration", "")).strip()
    j = (_seed(f"{seed}:{i}") % 100) / 100.0  # 0..1, stable per reel
    if i == 0:                                   # after the hook: let it land
        return round(0.45 + 0.2 * j, 2)
    if text.endswith("?"):                       # a question: give the viewer a beat to think
        return round(0.55 + 0.2 * j, 2)
    if scene.get("type") in ("code", "terminal", "flow", "compare"):  # dense visual: time to look
        return round(0.4 + 0.2 * j, 2)
    return round(0.22 + 0.18 * j, 2)


def _place(track: np.ndarray, clip: np.ndarray, at: float, gain: float) -> None:
    a = int(at * SR)
    if a >= track.size or a < 0:
        return
    b = min(track.size, a + clip.size)
    track[a:b] += gain * clip[: b - a]


def envelope(x: np.ndarray, hop: int = SR // 50) -> np.ndarray:
    frames = np.add.reduceat(x.astype(np.float64) ** 2, np.arange(0, x.size, hop)) / hop
    return np.sqrt(np.repeat(frames, hop)[: x.size])


def mix(voice: np.ndarray, timings: list[dict], key: str, cfg: dict | None = None) -> dict:
    """Return {"mix", "bed", "cues"}: voice + ducked bed + cues, all at SR, same length as voice."""
    cfg = cfg or {}
    n = voice.size
    music = bed(n / SR + 0.1, key)[:n]
    speech = envelope(voice) > 0.02
    # duck: music sits lower while someone talks, rises a little in the pauses (smoothed ~120 ms)
    under, gap = float(cfg.get("bgm_under_voice", 0.05)), float(cfg.get("bgm_in_pauses", 0.11))
    g = np.where(speech, under, gap).astype(np.float64)
    k = int(SR * 0.12)
    g = np.convolve(g, np.ones(k) / k, mode="same")
    music = (music * g).astype(np.float32) if cfg.get("bgm", True) else np.zeros(n, np.float32)
    cues = np.zeros(n, np.float32)
    if cfg.get("sfx", True):
        cue = float(cfg.get("sfx_gain", 0.25))
        _place(cues, pop(), 0.12, cue)                               # cover title lands
        for i, tm in enumerate(timings[1:], 1):                      # scene changes
            _place(cues, whoosh(_seed(f"{key}:{i}")), max(0.0, tm["start"] - 0.12), cue * 0.8)
        if len(timings) > 2:
            _place(cues, pop(), timings[-1]["start"] + 0.05, cue)     # the recap / keyword ask
        if cfg.get("expression_sfx", True):  # SRA1-kind: a cue on the expression/reveal beat, never on serious lines
            from . import sfx as MEME
            for i, tm in enumerate(timings):
                emo, sp = tm.get("emotion"), tm.get("speech")
                if not sp or tm.get("sfx"):
                    continue
                if emo == "surprised":
                    _place(cues, pop(), max(0.0, sp[0] - 0.04), cue * 0.9)
                elif emo == "excited" and tm.get("type") == "story":
                    _place(cues, MEME.sound("ding", f"{key}:reveal{i}"), sp[0] + 0.05, cue * 0.55)
    if cfg.get("meme_sfx", True):                                    # reaction sounds the script put on punchlines
        from . import sfx as MEME
        meme = float(cfg.get("meme_gain", 0.3))
        for i, tm in enumerate(timings):
            tag = tm.get("sfx")
            if tag in MEME.TAGS and tm.get("speech"):
                _place(cues, MEME.sound(tag, f"{key}:{i}"), tm["speech"][1] + 0.05, meme)
    return {"mix": np.clip(voice + music + cues, -1, 1).astype(np.float32), "bed": music, "cues": cues}


# --- measurements for Video QA ------------------------------------------------

def pauses(voice: np.ndarray, min_gap: float = 0.18, thresh: float = 0.02) -> list[float]:
    """Lengths (s) of silent gaps inside the speech (leading/trailing silence excluded)."""
    hop = SR // 100
    env = envelope(voice, hop)[::hop] > thresh
    idx = np.flatnonzero(env)
    if idx.size == 0:
        return []
    env = env[idx[0]: idx[-1] + 1]
    out, run = [], 0
    for v in env:
        if not v:
            run += 1
        elif run:
            if run * hop / SR >= min_gap:
                out.append(round(run * hop / SR, 2))
            run = 0
    return out


def energy_spread(voice: np.ndarray, win: float = 0.5, thresh: float = 0.02) -> float | None:
    """Standard deviation (dB) of loudness across half-second stretches of speech.

    A flat read keeps one level; an explainer who gets excited, then drops to a
    serious aside, moves a few dB. None if there is too little speech."""
    n = int(SR * win)
    levels = []
    for a in range(0, voice.size - n, n):
        seg = voice[a:a + n].astype(np.float64)
        rms = float(np.sqrt(np.mean(seg ** 2)))
        if rms > thresh:
            levels.append(20 * np.log10(rms))
    return round(float(np.std(levels)), 2) if len(levels) >= 6 else None


def _f0_track(voice: np.ndarray, fmin: float = 70, fmax: float = 400) -> list[float]:
    x = voice.astype(np.float64)
    win, hop = int(SR * 0.04), int(SR * 0.02)
    lo, hi = int(SR / fmax), int(SR / fmin)
    f0 = []
    for a in range(0, x.size - win - hi, hop):
        fr = x[a:a + win + hi]
        seg = fr[:win]
        if np.sqrt(np.mean(seg ** 2)) < 0.03:
            continue
        seg = seg - seg.mean()
        ac = np.array([np.dot(seg, fr[l:l + win] - fr[l:l + win].mean()) for l in range(lo, hi)])
        norm = np.sqrt(np.dot(seg, seg) * np.dot(fr[lo:lo + win], fr[lo:lo + win])) or 1
        best = int(np.argmax(ac))
        if ac[best] / norm > 0.5:
            f0.append(SR / (lo + best))
    return f0


def syllable_rate(voice: np.ndarray) -> float | None:
    """Loudness peaks per second of speech: a rough syllable rate, comparable between two clips of one speaker."""
    hop = int(SR * 0.01)
    n = voice.size // hop
    if n < 100:
        return None
    env = np.sqrt((voice[: n * hop].astype(np.float64).reshape(n, hop) ** 2).mean(axis=1))
    env = np.convolve(env, np.ones(5) / 5, mode="same")
    speech = env > max(0.02, 0.15 * float(np.percentile(env, 95)))
    if speech.sum() < 100:
        return None
    peaks, last = 0, -100
    for i in range(1, n - 1):
        if speech[i] and env[i] >= env[i - 1] and env[i] > env[i + 1] and i - last >= 10:
            peaks, last = peaks + 1, i
    return round(peaks / (speech.sum() / 100.0), 2)


def voice_profile(voice: np.ndarray) -> dict | None:
    """Median pitch (Hz), pitch spread (semitones) and pace (loudness peaks per second) of a voice clip."""
    f0 = _f0_track(voice)
    if len(f0) < 20:
        return None
    med = float(np.median(f0))
    st = 12 * np.log2(np.array(f0) / med)
    st = st[np.abs(st) < 12]
    return {"median_hz": round(med, 1), "spread_st": round(float(np.std(st)), 2) if st.size >= 20 else None,
            "rate": syllable_rate(voice)}


def pitch_spread(voice: np.ndarray, fmin: float = 70, fmax: float = 400) -> float | None:
    """Standard deviation of the voice's pitch in semitones over voiced frames.

    A monotone, robotic read sits under about one semitone; a person explaining
    moves several. Autocorrelation per 40 ms frame; None if too little voiced audio."""
    x = voice.astype(np.float64)
    win, hop = int(SR * 0.04), int(SR * 0.02)
    lo, hi = int(SR / fmax), int(SR / fmin)
    f0 = []
    for a in range(0, x.size - win - hi, hop):
        fr = x[a:a + win + hi]
        seg = fr[:win]
        if np.sqrt(np.mean(seg ** 2)) < 0.03:
            continue
        seg = seg - seg.mean()
        ac = np.array([np.dot(seg, fr[l:l + win] - fr[l:l + win].mean()) for l in range(lo, hi)])
        norm = np.sqrt(np.dot(seg, seg) * np.dot(fr[lo:lo + win], fr[lo:lo + win])) or 1
        best = int(np.argmax(ac))
        if ac[best] / norm > 0.5:
            f0.append(SR / (lo + best))
    if len(f0) < 20:
        return None
    st = 12 * np.log2(np.array(f0) / np.median(f0))
    st = st[np.abs(st) < 12]  # drop octave errors
    return round(float(np.std(st)), 2) if st.size >= 20 else None


def voice_over_music_db(voice: np.ndarray, music: np.ndarray) -> float | None:
    """How far the voice sits above the music while someone is talking (dB)."""
    speech = envelope(voice) > 0.02
    if speech.sum() < SR * 0.5:
        return None
    v = np.sqrt(np.mean(voice[speech].astype(np.float64) ** 2))
    m = np.sqrt(np.mean(music[speech].astype(np.float64) ** 2))
    if m <= 1e-9:
        return 99.0
    return round(float(20 * np.log10(v / m)), 1)
