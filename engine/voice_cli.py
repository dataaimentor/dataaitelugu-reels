"""Voice worker for the clone engines, run in its own venv.

IndicF5 and Chatterbox pin torch and numpy versions that clash with the main
environment (Kokoro needs numpy>=2), so the workflow installs each in a venv
and engine/tts.py calls this file as a subprocess. It imports nothing from the
repo on purpose.

One call voices a whole reel: --jobs is a JSON list of {"text", "out"} with an
optional "emotion" (excited, surprised, curious, calm, serious) and, for IndicF5,
an optional "ref"/"ref_text" pair (a reference clip recorded in that mood, since
IndicF5 copies the delivery of the clip it clones). The model loads once and
every line is written as a 24 kHz mono 16-bit WAV.

  indicf5     AI4Bharat IndicF5 (MIT; gated on Hugging Face, needs HF_TOKEN with
              access). Reads Telugu script. Clones the reference clip, which
              must come with its exact words (--ref-text) or Whisper writes them.
  chatterbox  Resemble AI Chatterbox (MIT). English model: it reads the Roman
              Tinglish line, so Telugu words come out with an accent.

Exit 0 only if every line was written and none is silent.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

SR = 24000

# Chatterbox's emotion control per mood: higher exaggeration = more lively; lower cfg_weight = quicker, freer pace.
CHATTERBOX_MOOD = {"excited": (0.75, 0.25), "surprised": (0.7, 0.25), "curious": (0.55, 0.3),
                   "calm": (0.45, 0.35), "serious": (0.4, 0.4)}


def sentences(text: str, limit: int = 200) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+", text) if p.strip()]
    out: list[str] = []
    for p in parts:
        while len(p) > limit:
            cut = p.rfind(",", 0, limit)
            cut = cut if cut > 40 else p.rfind(" ", 0, limit)
            cut = cut if cut > 40 else limit
            out.append(p[: cut + 1].strip())
            p = p[cut + 1:].strip()
        if p:
            out.append(p)
    return out


def gap_after(sentence: str, sr: int):
    """Breath after a sentence: a question gets a longer beat than a statement, a comma-cut a short one."""
    import numpy as np
    end = sentence.rstrip()[-1:] if sentence.strip() else ""
    secs = {"?": 0.34, ".": 0.22, "!": 0.3, "।": 0.22}.get(end, 0.1)
    return np.zeros(int(sr * secs), dtype="float32")


def write(path: Path, samples, sr: int) -> None:
    import numpy as np
    import soundfile as sf
    a = np.asarray(samples, dtype="float32").reshape(-1)
    if a.size < sr * 0.3 or float(np.abs(a).max()) < 1e-3:
        raise RuntimeError(f"silent or empty audio for {path.name}")
    if sr != SR:
        n = int(round(a.size * SR / sr))
        a = np.interp(np.linspace(0, a.size - 1, n), np.arange(a.size), a).astype("float32")
    sf.write(str(path), a, SR, subtype="PCM_16")


def transcribe(path: Path) -> str:
    """Words of the reference clip when VOICE_REF_TEXT is not set (Telugu script by default)."""
    import os
    from faster_whisper import WhisperModel
    m = WhisperModel(os.environ.get("VOICE_ASR_MODEL", "small"), device="cpu", compute_type="int8")
    lang = os.environ.get("VOICE_REF_LANG", "te") or None
    segs, _ = m.transcribe(str(path), beam_size=1, vad_filter=True, language=lang)
    return " ".join(s.text.strip() for s in segs).strip()


def indicf5(jobs: list[dict], ref: Path, ref_text: str, budget: float) -> None:
    import numpy as np
    from transformers import AutoModel
    started = time.monotonic()
    ref_text = ref_text.strip() or transcribe(ref)
    if len(ref_text.split()) < 3:
        raise RuntimeError("could not get the reference clip's words (set VOICE_REF_TEXT)")
    model = AutoModel.from_pretrained("ai4bharat/IndicF5", trust_remote_code=True)
    for n, job in enumerate(jobs):
        pieces = []
        for sent in sentences(job["text"]):
            if time.monotonic() - started > budget:
                raise TimeoutError(f"indicf5 over {budget:.0f}s budget at line {n}")
            r, rt = (job["ref"], job.get("ref_text") or "") if job.get("ref") else (str(ref), ref_text)
            if job.get("ref") and len(rt.split()) < 3:
                rt = transcribe(Path(r))
            a = np.asarray(model(sent, ref_audio_path=r, ref_text=rt))
            if a.dtype == np.int16:
                a = a.astype("float32") / 32768.0
            pieces += [a.astype("float32").reshape(-1), gap_after(sent, SR)]
        write(Path(job["out"]), np.concatenate(pieces), SR)
        print(f"indicf5 line {n + 1}/{len(jobs)} done ({time.monotonic() - started:.0f}s)", flush=True)


def chatterbox(jobs: list[dict], ref: Path | None, budget: float) -> None:
    import numpy as np
    import torch
    from chatterbox.tts import ChatterboxTTS
    torch.set_num_threads(max(1, torch.get_num_threads()))
    started = time.monotonic()
    model = ChatterboxTTS.from_pretrained(device="cpu")
    if ref is not None:
        model.prepare_conditionals(str(ref), exaggeration=0.5)
    for n, job in enumerate(jobs):
        pieces = []
        for sent in sentences(job["text"], limit=260):
            if time.monotonic() - started > budget:
                raise TimeoutError(f"chatterbox over {budget:.0f}s budget at line {n}")
            # exaggeration ~0.5 is an explaining tone (0.3-0.4 sounds read-out, 0.7+ acted); the line's mood moves it
            ex, cw = CHATTERBOX_MOOD.get(job.get("emotion") or "calm", CHATTERBOX_MOOD["calm"])
            if sent.rstrip().endswith("!"):
                ex = min(0.85, ex + 0.1)
            wav = model.generate(sent, exaggeration=ex, cfg_weight=cw, temperature=0.75)
            pieces += [wav.squeeze(0).cpu().numpy().astype("float32"), gap_after(sent, model.sr)]
        write(Path(job["out"]), np.concatenate(pieces), model.sr)
        print(f"chatterbox line {n + 1}/{len(jobs)} done ({time.monotonic() - started:.0f}s)", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["indicf5", "chatterbox"], required=True)
    ap.add_argument("--jobs", type=Path, required=True, help='JSON list of {"text": str, "out": path}')
    ap.add_argument("--ref", type=Path)
    ap.add_argument("--ref-text", default="")
    ap.add_argument("--budget", type=float, default=900.0)
    a = ap.parse_args(argv)
    jobs = json.loads(a.jobs.read_text(encoding="utf-8"))
    if not isinstance(jobs, list) or not jobs or any(not j.get("text") or not j.get("out") for j in jobs):
        print("jobs must be a non-empty list of {text, out}", file=sys.stderr)
        return 2
    if a.mode == "indicf5":
        if a.ref is None:
            print("indicf5 needs --ref", file=sys.stderr)
            return 2
        indicf5(jobs, a.ref, a.ref_text, a.budget)
    else:
        chatterbox(jobs, a.ref, a.budget)
    return 0


if __name__ == "__main__":
    sys.exit(main())
