"""Meme sound library: reaction sounds for punchlines, made here so they are ours to use.

Every sound is synthesised from scratch (no samples), so auto-posted reels never
carry ripped film, song or meme audio that Instagram mutes or removes. Each tag is
a sound-alike of a reaction people know from reels, not a copy of any recording:

  faah     a shocked breathy "faaah" (falling voiced vowel with an F onset)
  boom     a deep cinematic hit for a big reveal
  fail     a sad falling "wah wah wah" for a mistake
  ding     a bright bell for the right answer
  boing    a springy rise for a surprise
  scratch  a record scratch for "wait, what?"
  whoosh   a quick air sweep

To use a sound you downloaded under CC0 instead, put the WAV in
assets/sfx/<tag>/ and list it in assets/sfx/LICENSES.md (file, source page,
licence). A file not listed there is ignored.
"""

from __future__ import annotations

import zlib
from pathlib import Path

import numpy as np

SR = 24000
ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "assets" / "sfx"
TAGS = ("faah", "boom", "fail", "ding", "boing", "scratch", "whoosh")
LENGTH = {"faah": 1.0, "boom": 1.1, "fail": 1.3, "ding": 0.9, "boing": 0.6, "scratch": 0.5, "whoosh": 0.45}


def _rng(key: str) -> np.random.Generator:
    return np.random.default_rng(zlib.crc32(key.encode()))


def _t(sec: float) -> np.ndarray:
    return np.arange(int(SR * sec)) / SR


def _norm(x: np.ndarray, peak: float = 0.9) -> np.ndarray:
    m = float(np.max(np.abs(x))) or 1.0
    return (x / m * peak).astype(np.float32)


def _env(n: int, attack: float, release: float) -> np.ndarray:
    a, r = max(1, int(SR * attack)), max(1, int(SR * release))
    e = np.ones(n)
    e[:a] = np.linspace(0, 1, a)
    e[-r:] *= np.linspace(1, 0, r)
    return e


def _formant(x: np.ndarray, freqs: tuple, bw: float = 90.0) -> np.ndarray:
    """Crude vowel colour: sum of two-pole resonators."""
    out = np.zeros_like(x)
    for f in freqs:
        r = np.exp(-np.pi * bw / SR)
        c1, c2 = 2 * r * np.cos(2 * np.pi * f / SR), -r * r
        y1 = y2 = 0.0
        y = np.empty_like(x)
        for i, v in enumerate(x):
            y0 = v + c1 * y1 + c2 * y2
            y[i], y2, y1 = y0, y1, y0
        out += y
    return out


def faah(seed: str = "") -> np.ndarray:
    t = _t(LENGTH["faah"])
    f0 = 260 * np.exp(-t * 0.9) + 120                       # pitch falls, like a sigh of shock
    phase = 2 * np.pi * np.cumsum(f0) / SR
    voiced = np.sign(np.sin(phase)) * 0.5 + np.sin(phase)   # buzzy source
    vowel = _formant(voiced, (750, 1200), 110)              # an open "aa"
    rng = _rng("faah" + seed)
    breath = rng.standard_normal(t.size) * np.exp(-t * 14)  # the "f" at the start
    x = vowel * np.clip((t - 0.06) / 0.08, 0, 1) + breath * 1.5
    return _norm(x * _env(t.size, 0.01, 0.35))


def boom(seed: str = "") -> np.ndarray:
    t = _t(LENGTH["boom"])
    f = 55 + 70 * np.exp(-t * 9)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.2)
    click = _rng("boom" + seed).standard_normal(t.size) * np.exp(-t * 60) * 0.4
    return _norm(np.tanh(2.5 * (body + click)))


def fail(seed: str = "") -> np.ndarray:
    notes, out = (311.1, 293.7, 277.2, 261.6), []
    for i, f in enumerate(notes):
        sec = 0.42 if i == len(notes) - 1 else 0.3
        t = _t(sec)
        wob = f * (1 + 0.012 * np.sin(2 * np.pi * 6 * t)) * (1 - (0.06 * t / sec if i == len(notes) - 1 else 0))
        ph = 2 * np.pi * np.cumsum(wob) / SR
        tone = sum(np.sin(k * ph) / k for k in range(1, 6))  # brassy harmonics
        out.append(tone * _env(t.size, 0.02, 0.08))
    return _norm(np.concatenate(out), 0.7)


def ding(seed: str = "") -> np.ndarray:
    t = _t(LENGTH["ding"])
    x = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-t * d)
            for f, a, d in ((1568, 1.0, 4.0), (3136, 0.4, 6.0), (4704, 0.2, 9.0)))
    return _norm(x * _env(t.size, 0.003, 0.05), 0.7)


def boing(seed: str = "") -> np.ndarray:
    t = _t(LENGTH["boing"])
    f = 180 + 420 * (1 - np.exp(-t * 7)) + 25 * np.sin(2 * np.pi * 14 * t)
    return _norm(np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 4.5), 0.7)


def scratch(seed: str = "") -> np.ndarray:
    t = _t(LENGTH["scratch"])
    rng = _rng("scratch" + seed)
    speed = np.abs(np.sin(2 * np.pi * 3.2 * t)) + 0.15         # hand moving the record back and forth
    noise = rng.standard_normal(t.size)
    pitched = np.sin(2 * np.pi * np.cumsum(300 + 900 * speed) / SR)
    return _norm((0.6 * pitched + 0.4 * noise) * speed * _env(t.size, 0.005, 0.06), 0.75)


def whoosh(seed: str = "") -> np.ndarray:
    t = _t(LENGTH["whoosh"])
    noise = _rng("whoosh" + seed).standard_normal(t.size)
    k = 24
    smooth = np.convolve(noise, np.ones(k) / k, mode="same")
    shape = np.sin(np.pi * np.clip(t / t[-1], 0, 1)) ** 2
    return _norm(smooth * shape, 0.6)


SYNTH = {"faah": faah, "boom": boom, "fail": fail, "ding": ding, "boing": boing, "scratch": scratch, "whoosh": whoosh}


def licensed_files(tag: str) -> list[Path]:
    """CC0 files you added for a tag, only those listed in assets/sfx/LICENSES.md."""
    lic = LIB / "LICENSES.md"
    if tag not in TAGS or not lic.exists():
        return []
    listed = lic.read_text(encoding="utf-8")
    return [p for p in sorted((LIB / tag).glob("*.wav")) if p.name in listed]


def sound(tag: str, seed: str = "") -> np.ndarray:
    """The sound for a tag at SR, mono float32. Unknown tags are a ValueError."""
    if tag not in TAGS:
        raise ValueError(f"unknown sound {tag!r}; use one of {', '.join(TAGS)}")
    files = licensed_files(tag)
    if files:
        import soundfile as sf
        pick = files[zlib.crc32((tag + seed).encode()) % len(files)]
        x, sr = sf.read(pick, dtype="float32", always_2d=True)
        x = x.mean(axis=1)
        if sr != SR:
            x = np.interp(np.linspace(0, x.size - 1, int(x.size * SR / sr)), np.arange(x.size), x).astype(np.float32)
        return _norm(x[: int(SR * 2.0)])
    return SYNTH[tag](seed)
