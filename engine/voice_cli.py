"""Voice worker for the clone engine (IndicF5), run in its own venv.

IndicF5 pins torch and numpy versions that clash with the main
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
    # The reference words steer the whole clone, so the reference gets Whisper's strongest model;
    # "small" wrote nonsense for a Tinglish clip. A 6-9 s clip takes about a minute on CPU.
    m = WhisperModel(os.environ.get("VOICE_REF_ASR_MODEL") or os.environ.get("VOICE_ASR_MODEL") or "large-v3",
                     device="cpu", compute_type="int8")
    lang = os.environ.get("VOICE_REF_LANG", "te") or None
    segs, _ = m.transcribe(str(path), beam_size=1, vad_filter=True, language=lang)
    return " ".join(s.text.strip() for s in segs).strip()


def indicf5(jobs: list[dict], ref: Path, ref_text: str, budget: float) -> None:
    import numpy as np
    from transformers import AutoModel
    started = time.monotonic()
    ref_text = ref_text.strip() or transcribe(ref)
    print(f"indicf5: reference words ready ({time.monotonic() - started:.0f}s): {ref_text[:120]}", flush=True)
    if len(ref_text.split()) < 3:
        raise RuntimeError("could not get the reference clip's words (set VOICE_REF_TEXT)")
    model = AutoModel.from_pretrained("ai4bharat/IndicF5", trust_remote_code=True, low_cpu_mem_usage=False)
    print(f"indicf5: model loaded ({time.monotonic() - started:.0f}s)", flush=True)
    for n, job in enumerate(jobs):
        pieces = []
        for sent in sentences(job["text"]):
            if time.monotonic() - started > budget:
                raise TimeoutError(f"indicf5 over {budget:.0f}s budget at line {n}")
            r, rt = (job["ref"], job.get("ref_text") or "") if job.get("ref") else (str(ref), ref_text)
            if job.get("ref") and len(rt.split()) < 3:
                rt = transcribe(Path(r))
            t0 = time.monotonic()
            a = np.asarray(model(sent, ref_audio_path=r, ref_text=rt))
            print(f"indicf5: line {n + 1} sentence took {time.monotonic() - t0:.0f}s", flush=True)
            if a.dtype == np.int16:
                a = a.astype("float32") / 32768.0
            pieces += [a.astype("float32").reshape(-1), gap_after(sent, SR)]
        write(Path(job["out"]), np.concatenate(pieces), SR)
        print(f"indicf5 line {n + 1}/{len(jobs)} done ({time.monotonic() - started:.0f}s)", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["indicf5"], required=True)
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
