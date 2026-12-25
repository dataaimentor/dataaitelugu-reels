"""Render one short sample reel (about 10 s) through the real renderer, without posting.

Shows: a Tinglish hook, moods per line (curious, surprised, excited), a reaction
sticker and the "faah" reaction sound on the punchline, natural pauses, the
self-made BGM and scene sounds, captions and the logo. Video QA runs and its
report is saved next to the MP4. Run by Actions > Sample reel (not posted).

  python scripts/sample_reel.py out/sample
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("AGENT_LLM", "fake")

from agents import llm, pipeline, scriptwriter, store  # noqa: E402
from engine import tinglish as TG  # noqa: E402
from tests import fakes  # noqa: E402

HOOK = {"type": "cover", "emotion": "curious",
        "narration": "ChatGPT kuda abaddhalu cheptunda?",
        "say": "చాట్‌జీపీటీ కూడా అబద్ధాలు చెప్తుందా?",
        "content": {"style": "question", "title": "Does *AI* lie to you?", "sticker": "AI Hallucination"},
        "meta": {"pattern": "question", "cover_style": "question", "cover_title": "Does AI lie to you?"}}
SCENES = [
    {"type": "points", "emotion": "surprised", "sticker": "Ayyo!", "sfx": "faah",
     "narration": "Ayyo, fake answer confident ga chepthundi!",
     "say": "అయ్యో, ఫేక్ ఆన్సర్ కాన్ఫిడెంట్ గా చెప్తుంది!",
     "content": {"headline": "AI ==Hallucination==", "items": ["Sounds sure", "Not true", "Check facts"]}},
    {"type": "recap", "emotion": "excited",
     "narration": "RAG tho real data isthe, fix avutundi!",
     "say": "ఆర్ఏజీ తో రియల్ డేటా ఇస్తే, ఫిక్స్ అవుతుంది!",
     "content": {"headline": "The fix", "items": ["RAG: give it your data", "Answers from real sources"], "cta": "Follow @dataaitelugu"}},
]


def main(out: Path) -> int:
    llm.set_fake(fakes.fake)
    real_config = store.config

    def short_config():  # a sample is 10 s; real reels are 25-62 s
        c = real_config()
        c["reel"] = {**c["reel"], "min_sec": 8}
        return c

    store.config = short_config
    for s in [HOOK] + SCENES:
        TG.check_say(s["say"], s["type"])
    scriptwriter.check_extras(SCENES, {"key_points": []})
    lid = pipeline.plan(count=1)[0]
    L = pipeline._load(lid, "lesson")
    L["lesson"].update(title="AI Hallucination", topic_title="Data & AI Terms",
                       pillar="concept_everyday", series="explainer")
    L["lesson"].pop("day", None)
    L["course_title"] = "Data & AI Terms"
    pipeline._save(lid, "lesson", L)
    pipeline._save(lid, "script", {"format": "Sample", "device": "sticker", "scenes": SCENES,
                                   "caption": "Sample reel, not posted.", "hashtags": ["sample"]})
    pipeline._save(lid, "hook", HOOK)
    pipeline.step_art(lid)
    meta = pipeline.step_render(lid)
    use_asr = os.environ.get("SAMPLE_ASR") == "1"  # checks the speech against the script
    rep = pipeline.step_qa(lid, use_asr=use_asr, use_vision=False)
    first = [c["check"] for c in rep["checks"] if not (c["ok"] or c["skipped"] or c.get("advisory"))]
    if not rep["approved"]:  # let the supervisor's revision loop fix it, as in production
        rep = pipeline.step_revise(lid, use_asr=use_asr, use_vision=False)
        meta = pipeline._load(lid, "render_meta")
    out.mkdir(parents=True, exist_ok=True)
    render = pipeline.work(lid) / "render"
    shutil.copy(render / "reel.mp4", out / "sample-reel.mp4")
    shutil.copy(render / "cover.jpg", out / "sample-cover.jpg")
    import cv2
    import numpy as np
    tiles = [cv2.resize(cv2.imread(p["frame"]), (360, 640)) for p in meta["probes"] if Path(p["frame"]).exists()][:6]
    if tiles:
        cv2.imwrite(str(out / "sample-frames.jpg"), np.hstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 85])
    summary = {"approved": rep["approved"], "failed_first_render": first,
               "revisions": pipeline._load(lid, "hook").get("compact", 0), "duration_sec": meta["duration"], "voice_engine": meta.get("voice_engine"),
               "voice_tried": meta.get("voice_tried"), "moods": meta.get("voice_moods"),
               "checks": [{k: c[k] for k in ("check", "ok", "skipped", "advisory", "detail")} for c in rep["checks"]]}
    (out / "sample-report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    print(json.dumps({k: v for k, v in summary.items() if k != "checks"}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else store.OUT / "sample")))
