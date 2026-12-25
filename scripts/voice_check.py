"""Voice check: hear what each voice engine makes of a Tinglish line, before any reel.

Run by the "Voice check" workflow (manual). It:
  1. decodes the VOICE_REF_B64 secret and prints Whisper's transcript of it twice
     (Telugu script and Roman letters), so VOICE_REF_TEXT can be set to the exact words;
  2. voices two sample scenes with every installed engine (IndicF5, Chatterbox, Kokoro),
     one engine at a time, with the same pauses, BGM and sound cues a reel gets;
  3. transcribes each result back and scores it against the script (Telugu character
     error rate), measures pitch movement and pauses, and writes out/voice-check/report.json.
The WAVs are uploaded as the workflow's artifact so they can be heard. Nothing is posted.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402

from engine import audio_fx as FX  # noqa: E402
from engine import tinglish as TG  # noqa: E402
from engine import tts  # noqa: E402

SAMPLE = [
    {"type": "cover", "narration": "Data pipeline ante enti? Simple ga cheptha, chudandi.",
     "say": "డేటా పైప్‌లైన్ అంటే ఏంటి? సింపుల్ గా చెప్తా, చూడండి."},
    {"type": "points", "narration": "Kirana shop lo ledger laaga, data ni oka chota nunchi inko chotaki teesukelli, clean chesi, ready ga pedtam.",
     "say": "కిరాణా షాప్ లో లెడ్జర్ లాగా, డేటా ని ఒక చోట నుంచి ఇంకో చోటకి తీసుకెళ్ళి, క్లీన్ చేసి, రెడీ గా పెడతాం."},
]


def transcribe(path: Path, lang: str | None, model) -> str:
    segs, _ = model.transcribe(str(path), language=lang, beam_size=5, vad_filter=True)
    return " ".join(s.text.strip() for s in segs).strip()


def main() -> int:
    out = Path(os.environ.get("AGENT_OUT", "out")) / "voice-check"
    out.mkdir(parents=True, exist_ok=True)
    from faster_whisper import WhisperModel
    asr = WhisperModel(os.environ.get("VOICE_CHECK_ASR", "large-v3"), device="cpu", compute_type="int8")
    report = {"reference": None, "engines": {}}
    with tempfile.TemporaryDirectory() as tmp:
        ref, ref_text = tts.prepare_reference(Path(tmp))
        if ref is not None:
            report["reference"] = {
                "seconds": round(sf.info(str(ref)).duration, 2),
                "VOICE_REF_TEXT_set": bool(ref_text),
                "whisper_telugu_script": transcribe(ref, "te", asr),
                "whisper_roman": transcribe(ref, "en", asr),
            }
            print("Reference clip transcript (Telugu script):", report["reference"]["whisper_telugu_script"])
            print("Reference clip transcript (Roman):", report["reference"]["whisper_roman"])
        else:
            print("::warning::No VOICE_REF_B64 secret: IndicF5 will clone a Kokoro clip, Chatterbox uses its default voice")
    for engine in tts.engine_order({"engines": list(tts.ENGINES)}):
        work = out / engine
        try:
            info = tts.voice_reel(SAMPLE, work, {"engines": [engine]})
        except Exception as exc:  # noqa: BLE001
            report["engines"][engine] = {"ok": False, "error": str(exc)[:400]}
            print(f"{engine}: FAILED {str(exc)[:200]}")
            continue
        parts, timings, cursor = [], [], 0.0
        for i, (sc, f) in enumerate(zip(SAMPLE, info["files"])):
            a, _ = sf.read(f, dtype="float32")
            gap = FX.pause_after(sc, i, len(SAMPLE), engine) or 0.3
            timings.append({"start": cursor, "end": cursor + a.size / FX.SR + gap})
            parts += [a, np.zeros(int(FX.SR * gap), np.float32)]
            cursor = timings[-1]["end"]
        voice = np.concatenate(parts)
        sound = FX.mix(voice, timings, engine, FX.config())
        sf.write(out / f"{engine}-voice.wav", voice, FX.SR)
        sf.write(out / f"{engine}-with-music.wav", sound["mix"], FX.SR)
        heard_te = transcribe(out / f"{engine}-voice.wav", "te", asr)
        heard_en = transcribe(out / f"{engine}-voice.wav", "en", asr)
        ref_say = " ".join(s["say"] for s in SAMPLE)
        report["engines"][engine] = {
            "ok": True, "seconds": round(voice.size / FX.SR, 1),
            "telugu_cer": round(TG.cer(ref_say, heard_te), 3),
            "heard_telugu": heard_te, "heard_roman": heard_en,
            "pitch_spread_semitones": FX.pitch_spread(voice), "pauses": FX.pauses(voice),
            "voice_over_music_db": FX.voice_over_music_db(voice, sound["bed"]),
            "reference": info.get("reference")}
        print(f"{engine}: {json.dumps(report['engines'][engine], ensure_ascii=False)}")
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if any(e.get("ok") for e in report["engines"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
