"""Render one storytime proof reel (about 35-45 s), without posting.

Database = the kirana ledger book, told as a tiny story with our own cast
(Raju + shopkeeper, kirana setting, `story` scenes). Voice: IndicF5 stays the
production engine in GitHub Actions (needs HF_TOKEN + the voice-ref secrets);
locally this defaults to Kokoro so the proof has a real Telugu voice, and it
says so in the report. Set VOICE_ENGINES to override. If no voice engine can
run here, it renders a silent visual proof and reports voice_engine=silence.

  python scripts/story_sample.py out/story-sample
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("AGENT_LLM", "fake")
os.environ.setdefault("VOICE_ENGINES", "kokoro")  # local proof only; Actions keeps IndicF5 first

from agents import store  # noqa: E402
from engine import design as D  # noqa: E402
from engine import render as R  # noqa: E402
from engine import scenes as SC  # noqa: E402
from engine import tinglish as TG  # noqa: E402

HOOK = {"type": "cover", "emotion": "curious",
        "narration": "Kirana uncle ledger lo nee peru ledu! Raju shock ayyadu.",
        "say": "కిరాణా అంకుల్ లెడ్జర్ లో నీ పేరు లేదు! రాజు షాక్ అయ్యాడు.",
        "content": {"style": "question", "title": "Ledger lo nee peru ==ledu?==", "sticker": "Story 1"}}
SCENES = [
    {"type": "story", "emotion": "curious",
     "narration": "Oka roju Raju kirana shop ki velladu. Anna, naa account entha ani adigadu.",
     "say": "ఒక రోజు రాజు కిరాణా షాప్ కి వెళ్ళాడు. అన్నా, నా అకౌంట్ ఎంత అని అడిగాడు.",
     "content": {"image": "assets/story1/scene1-hook.webp", "setting": "kirana", "speaker": "raju", "gesture": "walk", "headline": "Raju asks his ==balance==",
                 "bubble": "Anna, my balance?", "prop": "Kirana shop"}},
    {"type": "story", "emotion": "serious",
     "narration": "Uncle pedda ledger book teesadu. Andulo andari peru, dabbulu raasi unnayi.",
     "say": "అంకుల్ పెద్ద లెడ్జర్ బుక్ తీశాడు. అందులో అందరి పేరు, డబ్బులు రాసి ఉన్నాయి.",
     "content": {"image": "assets/story1/scene1-hook.webp", "setting": "kirana", "speaker": "kirana_uncle", "gesture": "hold", "headline": "One big ==ledger book==",
                 "bubble": "Wait, let me check.", "prop": "Ledger book"}},
    {"type": "story", "emotion": "surprised", "sticker": "WAIT WHAT?!", "sfx": "ding",
     "narration": "Chudandi, ee book eh Database. Peru oka column, dabbulu inko column, prathi manishi oka row.",
     "say": "చూడండి, ఈ బుక్ ఏ డేటాబేస్. పేరు ఒక కాలమ్, డబ్బులు ఇంకో కాలమ్, ప్రతి మనిషి ఒక రో.",
     "content": {"image": "assets/story1/scene2-ledger.webp", "setting": "kirana", "speaker": "kirana_uncle", "gesture": "point", "headline": "This book is a ==Database==",
                 "bubble": "Name. Amount. Row.", "prop": "Table = ledger page"}},
    {"type": "story", "emotion": "curious",
     "narration": "Raju adigadu, mari computer lo kuda inthe na uncle?",
     "say": "రాజు అడిగాడు, మరి కంప్యూటర్ లో కూడా ఇంతేనా అంకుల్?",
     "content": {"image": "assets/story1/scene2-ledger.webp", "setting": "kirana", "speaker": "raju", "gesture": "think", "headline": "Same in a ==computer?==",
                 "bubble": "Same in computer?", "prop": "Rows + Columns"}},
    {"type": "story", "emotion": "calm",
     "narration": "Database ante, information ni neat ga rows mariyu columns lo pette chotu. Anthe, simple.",
     "say": "డేటాబేస్ అంటే, ఇన్ఫర్మేషన్ ని నీట్ గా రోస్ మరియు కాలమ్స్ లో పెట్టే చోటు. అంతే, సింపుల్.",
     "content": {"image": "assets/story1/scene3-reveal.webp", "setting": "kirana", "speaker": "kirana_uncle", "gesture": "point", "headline": "Rows and ==columns==",
                 "bubble": "Neat rows, neat columns.", "prop": "Rows + Columns"}},
    {"type": "story", "emotion": "excited",
     "narration": "Meeru Swiggy order chesina, UPI payment chesina, venaka ilanti ledger book eh pani chestundi.",
     "say": "మీరు స్విగ్గీ ఆర్డర్ చేసినా, యూపీఐ పేమెంట్ చేసినా, వెనక ఇలాంటి లెడ్జర్ బుక్ ఏ పని చేస్తుంది.",
     "content": {"image": "assets/story1/scene3-reveal.webp", "setting": "kirana", "speaker": "raju", "gesture": "point", "headline": "Every app has ==one==",
                 "bubble": "Now I get it!", "prop": "Swiggy / UPI"}},
    {"type": "story", "emotion": "calm",
     "narration": "Balance tappu kaadu. Book lo raasina row eh nijam. Andhuke prathi app ki Database kavali.",
     "say": "బ్యాలెన్స్ తప్పు కాదు. బుక్ లో రాసిన రో ఏ నిజం. అందుకే ప్రతి యాప్ కి డేటాబేస్ కావాలి.",
     "content": {"image": "assets/story1/scene4-ending.webp", "setting": "kirana", "speaker": "kirana_uncle", "gesture": "bend", "headline": "The row is the ==truth==",
                 "bubble": "The row is truth.", "prop": "Ledger = truth"}},
    {"type": "recap", "emotion": "excited",
     "narration": "Gurthu pettukondi, Database ante neat ledger book. Free PDF kavalante LEDGER ani comment cheyyandi, @dataaitelugu ni follow avvandi.",
     "say": "గుర్తు పెట్టుకోండి, డేటాబేస్ అంటే నీట్ లెడ్జర్ బుక్. ఫ్రీ పీడీఎఫ్ కావాలంటే లెడ్జర్ అని కామెంట్ చెయ్యండి, డేటా ఏఐ తెలుగు ని ఫాలో అవ్వండి.",
     "content": {"headline": "Database = ledger", "items": ["Rows: one person each", "Columns: name, amount"],
                 "cta": "Comment LEDGER"}},
]


def main(out: Path) -> int:
    for s in [HOOK] + SCENES:
        SC.check_scene(s, s["type"])
        TG.check_say(s["say"], s["type"])
    cfg = store.config()
    plan = {"lesson_id": "story-sample-database", "title": "Database in a kirana shop",
            "series_label": "Data AI Telugu", "design": D.allocate_lanes(1, [], seed="story-sample")[0],
            "voice": cfg["models"]["tts"].get("kokoro_te_voice", "hf_alpha"),
            "series": "explainer", "pillar": "concept_everyday", "scenes": [HOOK] + SCENES}
    out.mkdir(parents=True, exist_ok=True)
    try:
        meta = R.render(plan, out / "render", cfg, use_tts=True)
    except Exception as exc:  # no local voice: visual proof only, reported as silence, never faked
        print(f"[story-sample] voice failed ({type(exc).__name__}: {exc}); rendering silent visual proof")
        meta = R.render(plan, out / "render", cfg, use_tts=False)
    shutil.copy(meta["video"], out / "story-sample.mp4")
    shutil.copy(meta["cover"], out / "story-cover.jpg")
    import cv2
    import numpy as np
    tiles = [cv2.resize(cv2.imread(p["frame"]), (360, 640)) for p in meta["probes"] if Path(p["frame"]).exists()]
    if tiles:
        cv2.imwrite(str(out / "story-frames.jpg"), np.hstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 85])
    layout_issues = [{"scene": p["scene"], "type": p["type"], **i} for p in meta["probes"] for i in p["issues"]]
    caption = ("Kirana uncle ledger lo nee peru ledu?! Raju shock ayyadu kada?\n"
               "Peru oka row, dabbulu oka column - ee book eh Database.\n"
               "Free PDF kosam LEDGER ani comment cheyyandi. Follow @dataaitelugu daily stories kosam.\n"
               "Meeku kuda kirana account unda? Comment lo cheppandi.\n"
               "#DataAITelugu #TeluguTech #Database #Storytime #LearnAI")
    summary = {"caption": caption, "duration_sec": meta["duration"], "voice_engine": meta.get("voice_engine"),
               "voice_tried": meta.get("voice_tried"), "fit_k": meta["fit_k"],
               "layout_issues": layout_issues, "probes": len(meta["probes"]),
               "note": "IndicF5 (production voice) runs in GitHub Actions with HF_TOKEN + voice-ref secrets; "
                       "this local proof used the engine above."}
    (out / "story-report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    print(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else store.OUT / "story-sample")))
