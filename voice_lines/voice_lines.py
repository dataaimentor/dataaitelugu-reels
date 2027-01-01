"""Voices voice_lines/ep01.json with IndicF5 only (scratch branch, sample reel review). Posts nothing."""
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import tts
scenes = json.loads(Path("voice_lines/ep01.json").read_text(encoding="utf-8"))
info = tts.voice_reel(scenes, Path("out/voice_lines"), {"engines": ["indicf5"], "budget_sec": 2400})
print(json.dumps({k: info[k] for k in ("engine", "tried", "moods", "reference")}, ensure_ascii=False))
if info["engine"] != "indicf5":
    sys.exit(1)
