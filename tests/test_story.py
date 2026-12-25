"""Story scene contract, schedule and pillar mix (storytime format, 3 posts/day)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from engine import scenes as SC

ROOT = Path(__file__).resolve().parent.parent

STORY = {"type": "story", "emotion": "curious",
         "narration": "Raju kirana shop ki velladu, kaani ledger book kanipinchaledu.",
         "say": "రాజు కిరాణా షాప్ కి వెళ్ళాడు, కానీ లెడ్జర్ బుక్ కనిపించలేదు.",
         "content": {"setting": "kirana", "speaker": "raju", "headline": "Where is the ==ledger?==",
                     "bubble": "Anna, my account?", "prop": "Ledger book"}}


class StorySceneTests(unittest.TestCase):
    def test_valid_story_scene(self):
        SC.check_scene(STORY, "s0")
        for setting in SC.STORY_SETTINGS:
            SC.check_scene({**STORY, "content": {**STORY["content"], "setting": setting}}, "s")
        for speaker in SC.STORY_SPEAKERS:
            SC.check_scene({**STORY, "content": {**STORY["content"], "speaker": speaker}}, "s")

    def test_speaker_and_prop_optional(self):
        c = {k: v for k, v in STORY["content"].items() if k not in ("speaker", "prop")}
        SC.check_scene({**STORY, "content": c}, "s0")

    def test_bad_setting_and_speaker_rejected(self):
        for field, bad in (("setting", "mall"), ("speaker", "villain")):
            with self.assertRaisesRegex(ValueError, field):
                SC.check_scene({**STORY, "content": {**STORY["content"], field: bad}}, "s0")

    def test_bubble_and_headline_limits(self):
        with self.assertRaisesRegex(ValueError, "bubble"):
            SC.check_scene({**STORY, "content": {**STORY["content"], "bubble": "x" * 43}}, "s0")
        with self.assertRaisesRegex(ValueError, "headline"):
            SC.check_scene({**STORY, "content": {**STORY["content"], "headline": "x" * 49}}, "s0")

    def test_hidden_fields_not_on_screen(self):
        # setting/speaker steer the drawing; OCR must only expect drawn text.
        self.assertEqual(SC.on_screen_text(STORY), ["Where is the ledger?", "Anna, my account?", "Ledger book"])

    def test_guide_teaches_story(self):
        self.assertIn("story:", SC.GUIDE)
        for setting in SC.STORY_SETTINGS:
            self.assertIn(setting, SC.GUIDE)


class ScheduleTests(unittest.TestCase):
    def test_three_posts_a_day_everywhere(self):
        cfg = json.loads((ROOT / "config" / "pipeline.json").read_text())
        self.assertEqual(cfg["schedule"]["posts_per_day"], 3)
        self.assertEqual(cfg["schedule"]["publish_slots_utc"], ["03:30", "09:00", "14:00"])  # 9:00/14:30/19:30 IST
        publish = (ROOT / ".github" / "workflows" / "publish.yml").read_text()
        for cron in ('"30 3 * * *"', '"0 9 * * *"', '"0 14 * * *"'):
            self.assertIn(cron, publish)
        self.assertGreaterEqual(cfg["buffer"]["target_ready_reels"], 6)
        self.assertGreaterEqual(cfg["buffer"]["max_reels_per_produce_run"], 3)

    def test_pillar_mix_sums_to_one(self):
        cfg = json.loads((ROOT / "config" / "pipeline.json").read_text())
        w = cfg["pillars"]["weights"]
        self.assertAlmostEqual(sum(w.values()), 1.0)
        self.assertEqual(w, {"concept_everyday": 0.35, "local_business": 0.35,
                             "ai_news": 0.15, "trend_remake": 0.15})


if __name__ == "__main__":
    unittest.main()


class CharacterBibleTests(unittest.TestCase):
    def test_cast_ids_and_stable_look(self):
        from engine import characters as CH
        self.assertEqual(CH.IDS, ("raju", "amma", "kirana_uncle", "priya"))  # the Figma cast
        self.assertEqual(SC.STORY_SPEAKERS, CH.IDS)
        for c in CH.cast().values():
            for field in ("skin", "hair_colour", "hair_style", "personality", "role"):
                self.assertTrue(c[field], (c["id"], field))
            self.assertTrue(all(c["outfit"][k] for k in ("top", "bottom", "accent")))
        # defining colours are pinned: same id, same look, every series
        self.assertEqual(CH.cast()["raju"]["outfit"]["top"], "#5B2EE5")
        self.assertEqual(CH.cast()["amma"]["outfit"]["top"], "#0E7C66")
        self.assertEqual(CH.cast()["kirana_uncle"]["accessories"], ["glasses", "moustache"])
        self.assertEqual(CH.cast()["priya"]["outfit"]["top"], "#FF6B4A")
        self.assertIn("figma.com/design/Vq7wwFPUTQTZgwc6CbzGz7", CH.bible()["figma"])
        for c in CH.cast().values():  # cast v2 artwork exists and is what renders
            self.assertTrue((ROOT / c["asset"]).exists(), c["asset"])
            self.assertIn(c["outfit"]["top"], c["svg"])
            self.assertIn('id="eyes" class="eye"', c["svg"])  # blink rig
            self.assertNotIn("M146 132", c["svg"])  # static brows hidden, emotion overlay
            self.assertNotIn("M178 202", c["svg"])  # static smile hidden, emotion mouth

    def test_unknown_character_rejected(self):
        with self.assertRaisesRegex(ValueError, "speaker"):
            SC.check_scene({**STORY, "content": {**STORY["content"], "speaker": "villain"}}, "s0")

    def test_renderer_spec_carries_bible(self):
        from agents import store
        from engine import characters as CH
        from engine import render as R
        cfg = store.config()
        plan = {"design": {"font_pair": next(iter(R.D.FONT_PAIRS))}, "series_label": "x",
                "scenes": [STORY]}
        spec = R.page_spec(plan, [{"start": 0, "end": 5, "speech": [0, 4]}], 5, cfg, env=[0.5])
        self.assertEqual(spec["characters"], CH.cast())
        self.assertEqual(spec["scenes"][0]["emotion"], "curious")
        html = (ROOT / "engine" / "motion.html").read_text()
        self.assertIn("CAST = spec.characters", html)  # drawn from the bible, not hard-coded looks


class QaJsonRegressionTests(unittest.TestCase):
    def test_numpy_bool_in_qa_report_serializes(self):
        # 2026-12-25 produce run: video_qa crashed saving its report
        # ("Object of type bool is not JSON serializable"), 0 approved reels.
        import tempfile

        import numpy as np

        from agents import store, video_qa
        r = video_qa.Report()
        r.add("voice_natural", np.bool_(True), {"spread": np.float64(1.5), "pauses": np.int64(4)})
        self.assertIs(r.checks[0]["ok"], True)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "qa.json"
            store.write_json(path, {"checks": r.checks})
            self.assertEqual(json.loads(path.read_text())["checks"][0]["detail"]["pauses"], 4)


class Sra1UpgradeTests(unittest.TestCase):
    def test_gesture_validated_and_hidden(self):
        ok = {**STORY, "content": {**STORY["content"], "gesture": "point"}}
        SC.check_scene(ok, "s0")
        self.assertNotIn("point", SC.on_screen_text(ok))
        with self.assertRaisesRegex(ValueError, "gesture"):
            SC.check_scene({**STORY, "content": {**STORY["content"], "gesture": "dance"}}, "s0")

    def test_v3_raster_cast_embedded(self):
        from engine import characters as CH
        for c in CH.cast().values():
            self.assertTrue(c["raster"].startswith("data:image/webp;base64,"), c["id"])
            self.assertTrue((ROOT / c["raster_asset"]).exists() if "raster_asset" in c else True)
            self.assertEqual(len(c["mouth"]), 2)

    def test_publish_voice_gate_indicf5_only(self):
        import os
        from unittest import mock
        from agents import store
        from engine import tts
        cfg = store.config()["models"]["tts"]
        self.assertEqual(cfg["engines"], ["indicf5"])
        self.assertTrue(cfg["publish_require_clone"])
        scenes = [{"narration": "Anna balance?", "say": "అన్నా బ్యాలెన్స్?", "emotion": "curious"}]
        with mock.patch.dict(os.environ, {"VOICE_ENGINES": "", "VOICE_REF_B64": "", "VOICE_REF_PATH": ""}):
            with self.assertRaisesRegex(tts.VoiceError, "publish voice gate"):
                tts.voice_reel(scenes, ROOT / "out" / "gate-test", cfg=dict(cfg))

    def test_qa_blocks_non_clone_voice_and_length_target(self):
        import tempfile
        import numpy as np
        import soundfile as sf
        from agents import store, video_qa
        cfg = store.config()
        self.assertEqual((cfg["reel"]["min_sec"], cfg["reel"]["max_sec"]), (50, 95))
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "v.wav"
            sf.write(v, (0.2 * np.sin(np.arange(24000 * 4) / 20)).astype(np.float32), 24000)
            r = video_qa.Report()
            video_qa.check_audio_feel({"voice_only": str(v), "voice_engine": "kokoro",
                                       "voice_reference": "none"}, cfg, r)
            gate = next(c for c in r.checks if c["check"] == "voice_is_his_clone")
            self.assertFalse(gate["ok"])
            self.assertFalse(gate["advisory"])

    def test_expression_sfx_cues_and_brand_strip(self):
        import numpy as np
        from engine import audio_fx as FX
        voice = np.zeros(FX.SR * 6, np.float32)
        timings = [{"start": 0, "end": 3, "speech": [0.2, 2.5], "emotion": "surprised", "type": "story"},
                   {"start": 3, "end": 6, "speech": [3.2, 5.5], "emotion": "excited", "type": "story"}]
        out = FX.mix(voice, timings, "test", {"expression_sfx": True})
        self.assertGreater(float(np.abs(out["cues"]).max()), 0.01)
        self.assertGreater(float(np.sqrt(np.mean(out["bed"].astype(float) ** 2))), 1e-4)
        html = (ROOT / "engine" / "motion.html").read_text()
        for hook in ("brandstrip", "@dataaitelugu", "data-gesture", "story-fx", "b.raster"):
            self.assertIn(hook, html)
