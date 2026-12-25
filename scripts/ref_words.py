"""Print the words of the voice clip IndicF5 clones from (after the same cleaning and cut), in Telugu
script and in Roman letters, so VOICE_REF_TEXT can be set to the exact words. Reads only.

Run by Actions > Voice clip words.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import tts  # noqa: E402


def main() -> int:
    from faster_whisper import WhisperModel
    with tempfile.TemporaryDirectory() as tmp:
        ref, _ = tts.prepare_reference(Path(tmp))
        if ref is None:
            print("No voice clip: set the VOICE_REF_B64 secret")
            return 1
        import soundfile as sf
        a, sr = sf.read(ref)
        print(f"clip after cleaning and cut: {len(a) / sr:.1f} s")
        m = WhisperModel(os.environ.get("VOICE_REF_ASR_MODEL", "large-v3"), device="cpu", compute_type="int8")
        for lang in ("te", "en"):
            segs, _ = m.transcribe(str(ref), beam_size=5, vad_filter=False, language=lang, word_timestamps=True)
            print(f"\n[{lang}]")
            for s in segs:
                print(f"{s.start:5.2f}-{s.end:5.2f}  {s.text.strip()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
