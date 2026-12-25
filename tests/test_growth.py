"""Growth goal: content pillars, trend scout, AI news and local-business rules, meme stickers and sounds, expressive voice."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

from agents import content_strategist as CS
from agents import engagement, llm, meta_publish, pipeline, research, scriptwriter, store, trend_scout, video_qa
from agents import curriculum as C
from engine import audio_fx as FX
from engine import render as R
from engine import sfx as MEME
from engine import tts
from tests import fakes
from tests.test_agents import TempState

SAY = "పైప్‌లైన్ అంటే డేటా ని ఒక చోట నుంచి ఇంకో చోటకి తీసుకెళ్ళే రోడ్డు."


class Run:
    def __init__(self):
        self.logs, self.decisions = [], {}

    def log(self, m):
        self.logs.append(m)

    def decide(self, k, v):
        self.decisions[k] = v


# --- meme sound library ------------------------------------------------------

class SfxTests(TempState):
    def test_every_sound_is_made_here_audible_and_bounded(self):
        for tag in MEME.TAGS:
            x = MEME.sound(tag, "seed")
            self.assertEqual(x.dtype, np.float32, tag)
            self.assertAlmostEqual(x.size / MEME.SR, MEME.LENGTH[tag], delta=0.35, msg=tag)
            self.assertLessEqual(float(np.abs(x).max()), 1.0, tag)
            self.assertGreater(float(np.sqrt(np.mean(x.astype(np.float64) ** 2))), 0.02, tag)
            self.assertFalse(np.isnan(x).any(), tag)

    def test_faah_falls_in_pitch_and_sounds_differ(self):
        x = MEME.faah().astype(np.float64)
        def f0(seg):
            seg = seg - seg.mean()
            ac = np.correlate(seg, seg, "full")[seg.size:]
            lo, hi = MEME.SR // 400, MEME.SR // 90
            return MEME.SR / (lo + int(np.argmax(ac[lo:hi])))
        early, late = f0(x[int(0.15 * MEME.SR):int(0.25 * MEME.SR)]), f0(x[int(0.6 * MEME.SR):int(0.7 * MEME.SR)])
        self.assertGreater(early, late)
        a, b = MEME.sound("ding"), MEME.sound("fail")
        n = min(a.size, b.size)
        self.assertLess(abs(float(np.corrcoef(a[:n], b[:n])[0, 1])), 0.5)

    def test_unknown_tag_refused_and_unlisted_files_ignored(self):
        with self.assertRaises(ValueError):
            MEME.sound("airhorn")
        lib = self.tmp / "sfx"
        (lib / "faah").mkdir(parents=True)
        sf.write(lib / "faah" / "mine.wav", np.full(4800, 0.5, np.float32), 24000)
        with mock.patch.object(MEME, "LIB", lib):
            self.assertEqual(MEME.licensed_files("faah"), [])            # no LICENSES.md: ignored
            (lib / "LICENSES.md").write_text("other.wav CC0\n")
            self.assertEqual(MEME.licensed_files("faah"), [])            # not listed: ignored
            (lib / "LICENSES.md").write_text("mine.wav https://freesound.org/x CC0\n")
            self.assertEqual([p.name for p in MEME.licensed_files("faah")], ["mine.wav"])
            self.assertAlmostEqual(float(np.abs(MEME.sound("faah")).max()), 0.9, places=3)

    def test_mix_puts_the_reaction_sound_in_the_pause_after_the_line(self):
        sr = FX.SR
        voice = np.zeros(sr * 6, np.float32)
        voice[int(0.5 * sr):int(2.0 * sr)] = 0.3 * np.sin(np.arange(int(1.5 * sr)) / 5)
        timings = [{"start": 0, "end": 3.5, "speech": [0.5, 2.0], "sfx": "faah"},
                   {"start": 3.5, "end": 6.0, "speech": [3.6, 5.0]}]
        cues = FX.mix(voice, timings, "k", {"bgm": False, "sfx": False})["cues"]
        self.assertLess(float(np.abs(cues[:int(2.0 * sr)]).max()), 1e-6)       # nothing over the voice
        self.assertGreater(float(np.abs(cues[int(2.05 * sr):int(3.0 * sr)]).max()), 0.05)
        off = FX.mix(voice, timings, "k", {"bgm": False, "sfx": False, "meme_sfx": False})["cues"]
        self.assertEqual(float(np.abs(off).max()), 0.0)
        bogus = FX.mix(voice, [{**timings[0], "sfx": "airhorn"}, timings[1]], "k", {"bgm": False, "sfx": False})["cues"]
        self.assertEqual(float(np.abs(bogus).max()), 0.0)

    def test_pause_after_a_sound_is_long_enough(self):
        scenes = [{"type": "points", "narration": "Idi chala important point ra babu.", "sfx": "fail"},
                  {"type": "points", "narration": "Inka next point chuddam ippudu."},
                  {"type": "recap", "narration": "So gurtupettukondi idi last point."}]
        master, timings, total, env, info = R.build_audio(scenes, "hf_alpha", self.tmp / "a", use_tts=False)
        self.assertGreaterEqual(timings[0]["pause_after"], MEME.LENGTH["fail"] * 0.85 - 0.01)
        self.assertEqual(timings[0]["sfx"], "fail")
        self.assertNotIn("sfx", timings[1])
        self.assertTrue(master.exists())


# --- expressive voice --------------------------------------------------------

class ExpressionTests(TempState):
    scenes = [{"narration": "Hook line idi.", "say": SAY}, {"narration": "Simple ga cheptha.", "say": SAY, "emotion": "serious"},
              {"narration": "Wow!", "say": SAY, "emotion": "Excited"}, {"narration": "x", "say": SAY, "emotion": "angry"}]

    def test_mood_per_line(self):
        self.assertEqual([tts.emotion_of(s, i) for i, s in enumerate(self.scenes)], ["excited", "serious", "excited", "calm"])
        self.assertEqual(set(tts.MOOD), set(tts.EMOTIONS))
        from engine import voice_cli
        self.assertGreater(len(voice_cli.gap_after("Wow!", 24000)), len(voice_cli.gap_after("Ok.", 24000)))

    def _tone(self, sec=1.5):
        t = np.arange(int(24000 * sec)) / 24000
        return (0.3 * np.sin(2 * np.pi * 180 * t)).astype(np.float32), 24000

    def test_clone_engine_gets_mood_and_mood_reference(self):
        seen = {}

        def fake_cli(engine, jobs, work, ref, ref_text, budget):
            seen["jobs"] = jobs
            for j in jobs:
                sf.write(j["out"], self._tone()[0], 24000)

        t = np.arange(8000 * 3) / 8000
        ref = (0.3 * np.sin(2 * np.pi * 180 * t)).astype(np.float32)
        import base64, io
        buf = io.BytesIO()
        sf.write(buf, ref, 8000, format="WAV")     # small clip: one env var holds at most 128 KB
        b64 = base64.b64encode(buf.getvalue()).decode()
        env = {"VOICE_REF_B64": b64, "VOICE_REF_TEXT": "ఇది నా వాయిస్ రిఫరెన్స్ క్లిప్",
               "VOICE_REF_B64_EXCITED": b64, "VOICE_REF_TEXT_EXCITED": "వావ్ ఇది చాలా బాగుంది"}
        with mock.patch.dict(os.environ, env), mock.patch.object(tts, "venv_python", lambda e: "/py"), \
                mock.patch.object(tts, "_run_cli", fake_cli):
            info = tts.voice_reel(self.scenes, self.tmp / "v", cfg={"engines": ["indicf5"]})
        self.assertEqual(info["engine"], "indicf5")
        self.assertEqual(info["moods"], ["excited", "serious", "excited", "calm"])
        self.assertEqual(info["mood_references"], ["excited"])
        jobs = seen["jobs"]
        self.assertEqual([j["emotion"] for j in jobs], info["moods"])
        self.assertTrue(jobs[0]["ref"].endswith("ref_clean.wav") and "mood_excited" in jobs[0]["ref"])
        self.assertEqual(jobs[0]["ref_text"], "వావ్ ఇది చాలా బాగుంది")
        self.assertNotIn("ref", jobs[1])
        self.assertNotIn("VOICE_REF_PATH", os.environ)
        self.assertEqual(os.environ.get("VOICE_REF_B64"), None)       # env restored after the patch

    def test_kokoro_pace_follows_the_mood_and_shaping_changes_the_line(self):
        speeds = []

        def kok(text, voice, speed=None):
            speeds.append(speed)
            return self._tone()

        with mock.patch.object(tts, "_kokoro_te", kok):
            tts.voice_reel(self.scenes[:2], self.tmp / "k", cfg={"engines": ["kokoro"], "kokoro_speed": 1.1})
        self.assertGreater(speeds[0], speeds[1])                       # excited hook quicker than the serious line
        wav = self.tmp / "s.wav"
        sf.write(wav, self._tone(2)[0], 24000)
        before = sf.read(wav)[0]
        tts.shape_mood(wav, "excited")
        after = sf.read(wav)[0]
        self.assertLess(after.size, before.size)                      # faster
        self.assertGreater(float(np.abs(after).max()), float(np.abs(before).max()))   # louder
        sf.write(wav, self._tone(2)[0], 24000)
        tts.shape_mood(wav, "calm", tempo=False)                      # calm without tempo: unchanged
        self.assertEqual(sf.read(wav)[0].size, before.size)

    def test_energy_spread_and_expressive_check(self):
        sr = FX.SR
        t = np.arange(sr * 8) / sr
        base = np.sin(2 * np.pi * 160 * t)
        flat = (0.2 * base).astype(np.float32)
        lively = (base * np.where((t // 2) % 2 == 0, 0.35, 0.12)).astype(np.float32)
        self.assertLess(FX.energy_spread(flat), 0.5)
        self.assertGreater(FX.energy_spread(lively), 3)
        self.assertIsNone(FX.energy_spread(np.zeros(sr, np.float32)))
        cfg = store.config()

        def check(voice, moods, blocking=False):
            sf.write(self.tmp / "v.wav", voice, sr)
            r = video_qa.Report()
            c = {**cfg, "audio": {**cfg["audio"], "expressive_blocking": blocking}}
            video_qa.check_audio_feel({"voice_only": str(self.tmp / "v.wav"), "voice_engine": "kokoro",
                                       "voice_moods": moods}, c, r)
            return next(x for x in r.checks if x["check"] == "voice_expressive"), r.issues

        ok, issues = check(lively, ["excited", "calm"])
        self.assertTrue(ok["ok"])
        bad, issues = check(flat, ["calm", "calm"])
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["advisory"])
        self.assertFalse(any(i["check"] == "voice_expressive" for i in issues))   # advisory: not a rejection
        bad, issues = check(flat, ["calm"], blocking=True)
        self.assertTrue(any(i["check"] == "voice_expressive" for i in issues))


# --- script rules: moods, stickers, sounds, pillars --------------------------

class PillarScriptTests(TempState):
    base = {"id": "l--01", "title": "Idempotent loads", "topic_title": "Pipelines", "kind": "adhoc_incident",
            "key_points": ["Use a merge key", "Track a watermark"], "series": "explainer"}

    def test_fake_script_passes_with_moods_sticker_and_sound(self):
        d = fakes.script()
        scriptwriter.check(self.base)(d)
        self.assertEqual([s.get("sfx") for s in d["scenes"]].count("faah"), 1)

    def test_bad_extras_rejected(self):
        cases = [
            (lambda d: d["scenes"][0].update(emotion="angry"), "emotion"),
            (lambda d: [s.update(sticker="WAIT WHAT") for s in d["scenes"]], "stickers"),
            (lambda d: d["scenes"][0].update(sticker="@someone lol"), "@handles"),
            (lambda d: d["scenes"][0].update(sticker="This sticker is far too long"), "18 characters"),
            (lambda d: d["scenes"][0].update(sticker="99% fail"), "numbers"),
            (lambda d: d["scenes"][0].update(sfx="airhorn"), "sfx"),
            (lambda d: [s.update(sfx="ding") for s in d["scenes"]], "reaction sounds"),
            (lambda d: [s.update(emotion="calm") for s in d["scenes"]], "two different emotions"),
        ]
        for mutate, msg in cases:
            d = fakes.script()
            mutate(d)
            with self.assertRaisesRegex(ValueError, msg):
                scriptwriter.check(self.base)(d)

    def test_local_business_needs_soft_line_and_no_hard_sell(self):
        lesson = {**self.base, "pillar": "local_business", "business": "kirana store"}
        d = fakes.script()
        with self.assertRaisesRegex(ValueError, "soft line"):
            scriptwriter.check(lesson)(d)
        d = fakes.script()
        d["scenes"][1]["narration"] = "Mee business ki ilanti AI solution kavalante, manam build chestham."
        scriptwriter.check(lesson)(d)
        self.assertIn(CS.cfg()["agency_caption_line"], d["caption"])
        d2 = fakes.script()
        d2["scenes"][1]["narration"] = "Mee business ki solution kavalante mana price chala thakkuva."
        with self.assertRaisesRegex(ValueError, "hard selling"):
            scriptwriter.check(lesson)(d2)
        again = dict(d)
        scriptwriter.pillar_rules(again, lesson)                        # caption line added once only
        self.assertEqual(again["caption"].count(CS.cfg()["agency_caption_line"]), 1)

    def test_concept_reels_may_talk_about_money_but_never_pitch(self):
        d = fakes.script()
        d["scenes"][1]["narration"] = "UPI lo rupees pampinappudu fraud model check chestundi, price kaadu."
        scriptwriter.check(self.base)(d)
        d = fakes.script()
        d["scenes"][1]["narration"] = "Mana clients andaru happy ga unnaru, idi chudandi."
        with self.assertRaisesRegex(ValueError, "hard selling"):
            scriptwriter.check(self.base)(d)

    def test_ai_news_needs_question_sticker_sound_and_credits_source(self):
        lesson = {**self.base, "pillar": "ai_news", "source_publisher": "example.com"}
        d = fakes.script()
        for s in d["scenes"]:
            s.pop("sticker", None), s.pop("sfx", None)
        with self.assertRaisesRegex(ValueError, "question"):
            scriptwriter.check(lesson)(d)
        d["scenes"][2]["narration"] = "Naa opinion lo idi game changer, meeru agree chestara?"
        with self.assertRaisesRegex(ValueError, "stickers"):
            scriptwriter.check(lesson)(d)
        d["scenes"][3]["sticker"] = "WAIT WHAT?!"
        with self.assertRaisesRegex(ValueError, "reaction sounds"):
            scriptwriter.check(lesson)(d)
        d["scenes"][3]["sfx"] = "scratch"
        scriptwriter.check(lesson)(d)
        self.assertTrue(d["caption"].endswith("Source: example.com"))


# --- content strategist ------------------------------------------------------

class StrategistTests(TempState):
    def test_choose_follows_weights(self):
        picks = CS.choose(10)
        counts = {p: picks.count(p) for p in CS.PILLARS}
        self.assertEqual(counts, {"concept_everyday": 3, "local_business": 3, "ai_news": 2, "trend_remake": 2})
        self.assertEqual(picks[0], "concept_everyday")
        CS.record([{"id": f"x{i}", "pillar": "local_business", "title": f"T{i}"} for i in range(6)])
        self.assertNotIn("local_business", CS.choose(3))                # over-served pillar waits

    def test_learned_weights_scale_and_clamp(self):
        store.write_json(store.STATE / "insights" / "topic_scores.json", {"by_pillar": {
            "channel_mean": 1.0, "groups": {"ai_news": {"n": 9, "shrunk": 5.0}, "local_business": {"n": 9, "shrunk": 0.1},
                                            "trend_remake": {"n": 2, "shrunk": 9.0},
                                            "concept_everyday": {"n": 9, "shrunk": 0.5}}}})
        w = CS.learned_weights()
        self.assertAlmostEqual(w["ai_news"], 0.2 * 1.5)
        self.assertAlmostEqual(w["local_business"], 0.3 * 0.6)
        self.assertAlmostEqual(w["trend_remake"], 0.2)                 # too few reels yet
        self.assertEqual(CS.choose(1), ["ai_news"])

    ITEMS = [{"title": "Lab releases open model with 7 billion parameters", "url": "https://example.com/a",
              "publisher": "example.com", "date": "2026-12-24", "text": "7 billion"}]

    def _news_idea(self, **kw):
        x = {"title": "New open model for Telugu students", "angle": "Free model you can run",
             "key_points": ["It has 7 billion parameters", "Weights are open", "Runs on one GPU"],
             "take": "Open models will beat paid ones for students, meeru agree chestara?", "source": 0}
        x.update(kw)
        return {"ideas": [x]}

    def test_news_ideas_checked_against_the_source(self):
        chk = CS.check_ideas("ai_news", self.ITEMS)
        chk(self._news_idea())
        for bad, msg in [(self._news_idea(key_points=["It has 70 billion parameters", "a", "b"]), "numbers"),
                         (self._news_idea(take="Open models are better."), "question"),
                         (self._news_idea(source=3), "source"),
                         (self._news_idea(title="ఓపెన్ మోడల్ న్యూస్ ఇది చూడండి"), "English"),
                         (self._news_idea(angle="as @someone said"), "tag")]:
            with self.assertRaisesRegex(ValueError, msg):
                chk(bad)

    def test_business_and_trend_ideas_rules(self):
        biz = ["kirana store"]
        idea = {"title": "WhatsApp orders for a kirana store", "angle": "Owner saves time", "kind": "client_scenario",
                "key_points": ["Orders arrive on WhatsApp", "A bot reads them", "Stock list updates"],
                "business": "kirana store", "scenario": "The owner misses orders at rush hour; a bot takes them and confirms."}
        CS.check_ideas("local_business", businesses=biz)({"ideas": [idea]})
        for mutate, msg in [({"business": "bank"}, "business"), ({"scenario": "short"}, "scenario"),
                            ({"angle": "Saves 40 percent time"}, "numbers"), ({"angle": "Guaranteed more sales"}, "prices")]:
            with self.assertRaisesRegex(ValueError, msg):
                CS.check_ideas("local_business", businesses=biz)({"ideas": [{**idea, **mutate}]})
        sig = [{"line": "Stop using ChatGPT like this, use these prompts instead"}]
        close = {"title": "Stop using ChatGPT like this use these prompts", "angle": "Better prompting",
                 "key_points": ["a", "b", "c"]}
        with self.assertRaisesRegex(ValueError, "too close"):
            CS.check_ideas("trend_remake", signals=sig)({"ideas": [close]})
        CS.check_ideas("trend_remake", signals=sig)({"ideas": [{**close, "title": "Prompt habits that waste your time"}]})
        CS.record([{"id": "z", "pillar": "trend_remake", "title": "Prompt habits that waste your time"}])
        with self.assertRaisesRegex(ValueError, "already made"):
            CS.check_ideas("trend_remake", signals=sig)({"ideas": [{**close, "title": "Prompt habits that waste your time"}]})

    def test_news_generation_end_to_end_with_offline_sources(self):
        def fake(agent, prompt, kind):
            if "Fresh Data & AI news" in prompt:
                self.assertIn("Lab releases open model", prompt)
                return self._news_idea()
            return fakes.fake(agent, prompt, kind)

        llm.set_fake(fake)
        with mock.patch.object(research, "SOURCES", {"hackernews": lambda q, n: self.ITEMS}):
            run = Run()
            lesson = CS.take("ai_news", run)
        self.assertIsNotNone(lesson, run.logs)
        self.assertEqual(lesson["pillar"], "ai_news")
        self.assertEqual(lesson["domain"], "pillars")
        self.assertEqual(lesson["series"], "explainer")
        self.assertEqual(lesson["source_publisher"], "example.com")
        self.assertIn("Source: example.com", lesson["key_points"])
        for k in ("topic_title", "module_title", "subtopic_title", "kind", "angle"):
            self.assertTrue(lesson[k], k)
        C.claim(lesson["id"])                                           # in production: not handed out again
        llm.set_fake(lambda a, p, k: (_ for _ in ()).throw(AssertionError("no model")))
        with mock.patch.object(research, "SOURCES", {"hackernews": lambda q, n: []}):
            self.assertIsNone(CS.take("ai_news", Run()))
        b = CS.backlog()
        self.assertEqual([l["id"] for l in b["ai_news"]], [lesson["id"]])

    def test_stale_news_dropped_and_offline_runs_never_call_live_sources(self):
        old = {**CS.shape(self._news_idea()["ideas"][0], "ai_news"), "id": "p-ai-news-old-201201"}
        CS.save_backlog({"ai_news": [old], "local_business": [], "trend_remake": []})
        with mock.patch.object(research, "hackernews", side_effect=AssertionError("live call")):
            self.assertIsNone(CS.take("ai_news", Run()))                # fake LLM, live sources: no call, nothing new
        self.assertEqual(CS.backlog()["ai_news"], [])

    def test_pick_lessons_falls_back_to_the_curriculum(self):
        cur = [{"id": f"c{i}", "title": f"C{i}"} for i in range(4)]
        q = pipeline.pick_lessons(4, cur)                               # fake model: no pillar ideas
        self.assertEqual([l["id"] for l in q], ["c0", "c1", "c2", "c3"])
        self.assertTrue(all(l["pillar"] == "concept_everyday" for l in q))
        biz = CS.shape({"title": "Bills by photo for a pharmacy", "angle": "a", "key_points": ["a", "b", "c"],
                        "business": "pharmacy", "kind": "client_scenario"}, "local_business")
        with mock.patch.object(CS, "take", lambda p, run, avoid=None: biz if p == "local_business" else None):
            q = pipeline.pick_lessons(2, [dict(c) for c in cur])
        self.assertEqual([l["pillar"] for l in q], ["concept_everyday", "local_business"])

    def test_plan_saves_pillar_lessons_with_label_and_no_course_position(self):
        biz = CS.shape({"title": "Bills by photo for a pharmacy", "angle": "a", "key_points": ["a", "b", "c"],
                        "business": "pharmacy", "kind": "client_scenario"}, "local_business")
        with mock.patch.object(CS, "take", lambda p, run, avoid=None: dict(biz) if p == "local_business" else None), \
                mock.patch.dict(os.environ, {"AGENT_LLM": "fake"}):
            ids = pipeline.plan(count=2)
        self.assertEqual(len(ids), 2)
        L = store.read_json(store.OUT / "lessons" / biz["id"] / "lesson.json")
        self.assertEqual(L["course_title"], "AI for Local Business")
        self.assertEqual(L["pos"], {"number": 0, "prev": None, "next": None})
        self.assertEqual(L["lesson"]["series"], "explainer")
        self.assertEqual([h["pillar"] for h in CS.history()], ["concept_everyday", "local_business"])
        self.assertEqual(C.stage_of(biz["id"]), "in_production")


# --- trend scout -------------------------------------------------------------

class TrendGraph:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, data, timeout):
        import urllib.parse
        url = urllib.parse.unquote(url)
        self.calls.append(url)
        if "business_discovery.username(goodacct)" in url:
            now = store.now()
            media = [{"caption": f"Normal post {i} #tag", "like_count": 100, "comments_count": 5,
                      "timestamp": (now - timedelta(days=i)).strftime("%Y-%m-%dT%H:%M:%S+0000"), "media_type": "VIDEO"}
                     for i in range(1, 7)]
            media.append({"caption": "Big one: AI tool every fresher needs @someone #ai\nmore", "like_count": 900,
                          "comments_count": 80, "timestamp": now.strftime("%Y-%m-%dT%H:%M:%S+0000"),
                          "media_product_type": "REELS"})
            return 200, {"business_discovery": {"followers_count": 5000, "media": {"data": media}}}
        return 400, {"error": {"message": "not a business account", "code": 110}}


class TrendScoutTests(TempState):
    def test_pull_signals_and_growth(self):
        g = TrendGraph()
        ig = meta_publish.MetaPublisher("178", "tok", "unified_login", "v27.0", poll_interval=0, transport=g,
                                        sleep_fn=lambda s: None)
        with mock.patch.object(trend_scout, "watch_list", lambda: ["goodacct", "badacct"]):
            rows = trend_scout.pull(ig)
        self.assertEqual([r["account"] for r in rows], ["goodacct"])     # a failing account is skipped
        sig = trend_scout.signals(rows)
        self.assertEqual(len(sig), 1)
        self.assertEqual(sig[0]["line"], "Big one: AI tool every fresher needs")   # no @handle, no hashtag, first line
        self.assertGreater(sig[0]["beat_median_by"], 2)
        self.assertNotIn("account", sig[0])                              # the creator's name never travels on
        snaps = store.STATE / "trends"
        store.write_json(snaps / "2000-01-01.json", {"accounts": [{"account": "goodacct", "followers": 4000}]})
        self.assertEqual(trend_scout.growth(), {"goodacct": 1000.0})

    def test_instagram_login_token_skips_business_discovery(self):
        g = TrendGraph()
        ig = meta_publish.MetaPublisher("178", "tok", "instagram_login", "v27.0", transport=g)
        with mock.patch.object(trend_scout, "watch_list", lambda: ["goodacct"]):
            self.assertEqual(trend_scout.pull(ig), [])
        self.assertEqual(g.calls, [])

    def test_no_token_means_no_calls(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(trend_scout.pull(), [])
        self.assertEqual(trend_scout.clean_line(None), "")
        self.assertEqual(trend_scout.clean_line("  \n Hi @x there #y \n z"), "Hi there")


# --- engagement learns per pillar ---------------------------------------------

class EngagementPillarTests(TempState):
    def test_group_by_pillar(self):
        reels = [{"pillar": "ai_news", "score": 3.0}, {"pillar": "ai_news", "score": 1.0}, {"pillar": "local_business", "score": 1.0}]
        g = engagement.group(reels, "pillar")
        self.assertEqual(g["groups"]["ai_news"]["n"], 2)
        self.assertEqual(list(g["groups"])[0], "ai_news")


# --- a cover whose words do not fit gets compacted, not re-rendered unchanged ----

class CoverFitTests(TempState):
    def test_route_marks_cover_overflow(self):
        rep = {"checks": [{"check": "layout", "ok": False, "skipped": False,
                           "detail": [{"scene": 0, "type": "cover", "kind": "content_overflow", "text": "x"}]}]}
        fix = pipeline.route(rep, hook_first=True)
        self.assertTrue(fix["cover"])
        self.assertEqual(fix["patch"], {})
        rep["checks"][0]["detail"][0]["scene"] = 2
        fix = pipeline.route(rep, hook_first=True)
        self.assertFalse(fix["cover"])
        self.assertEqual(list(fix["patch"]), [1])

    def test_compact_levels_drop_kicker_then_sticker(self):
        from agents import video_producer
        lesson = {"id": "l", "title": "T", "topic_title": "Batch ingestion pattern 1.1"}
        hook = {"type": "cover", "narration": "Hook line here ok", "say": SAY,
                "content": {"style": "question", "title": "Will it *retry*?", "sticker": "Day 1/100"}}
        art = {"design": {}, "scene_files": [], "scene_plan": []}
        script = {"scenes": []}

        def cover(level):
            h = {**hook, **({"compact": level} if level else {})}
            return video_producer.assemble(lesson, {}, "Course", h, script, art, "hf_alpha")["scenes"][0]["content"]

        self.assertEqual(cover(0)["kicker"], "Batch ingestion pattern 1.1")
        self.assertNotIn("kicker", cover(1))
        self.assertIn("sticker", cover(1))
        self.assertNotIn("sticker", cover(2))
        self.assertEqual(cover(2)["title"], "Will it *retry*?")
        art["scene_files"] = ["plate.png"]
        art["scene_plan"] = [{"mascot": "big"}]
        self.assertEqual(video_producer.assemble(lesson, {}, "C", {**hook, "compact": 2}, script, art, "v")["scenes"][0]["art"], "plate.png")
        self.assertIsNone(video_producer.assemble(lesson, {}, "C", {**hook, "compact": 3}, script, art, "v")["scenes"][0]["art"])


# --- brand: the dataaitelugu logo and its navy/violet colours ------------------

class BrandTests(TempState):
    def test_logo_is_round_transparent_and_dataaitelugu(self):
        from PIL import Image
        cfg = store.config()
        im = Image.open(Path(store.ROOT) / cfg["brand"]["logo"])
        self.assertEqual(im.mode, "RGBA")
        self.assertEqual(im.size[0], im.size[1])
        self.assertEqual(im.getpixel((2, 2))[3], 0)                     # corners outside the circle are see-through
        self.assertEqual(im.getpixel((im.size[0] // 2, im.size[1] // 2))[3], 255)
        self.assertNotEqual(store.read_json(Path(store.ROOT) / "config" / "pipeline.json")["brand"]["handle"], "@dataaimentor")

    def test_every_reel_uses_brand_hues_and_passes_contrast(self):
        from engine import design as D
        hues = store.config()["brand"]["palette_hues"]
        recent = []
        for i in range(8):
            d = {"layout": "cards", "font_pair": "geometric", "transition": "slide", "background": "grid",
                 "caption_style": "karaoke", "mood": ["dark", "light", "vivid"][i % 3], "base_hue": 10.0 + 50 * i,
                 "accent_offset": 150.0}
            d, _ = D.enforce_variety(d, recent, f"s{i}")
            d, changes = D.apply_brand_hues(d, recent, hues, f"s{i}")
            self.assertIn(round(d["base_hue"]), {h["base"] for h in hues})
            pal = D.build_palette(d["base_hue"], d["mood"], d["accent_offset"])
            self.assertGreaterEqual(min(pal["checks"].values()), 4.5, (d["mood"], d["base_hue"], pal["checks"]))
            self.assertNotIn(D.fingerprint_id(D.fingerprint(d)), {D.fingerprint_id(r) for r in recent})
            recent.append(D.fingerprint(d))

    def test_pdf_cover_carries_the_logo_in_brand_colours(self):
        from agents import lead_magnet as LM
        pdf = LM.build_pdf("Idempotent loads Guide", "Sub", [("Page A", ["one", "two"])], "MERGE")
        self.assertEqual(LM.pdf_page_count(pdf), 3)
        self.assertEqual(pdf.count(b"/Logo Do"), 1)                      # cover only
        self.assertIn(b"/Filter [/ASCIIHexDecode /DCTDecode]", pdf)
        self.assertIn(LM.VIOLET_RGB.encode() + b" RG", pdf)
        pdf.decode("ascii")                                              # still a plain ASCII file
        with mock.patch.object(LM, "_logo_jpeg_hex", lambda size=360: None):
            plain = LM.build_pdf("T", "S", [("P", ["x"])], "K")
        self.assertNotIn(b"/Logo", plain)


class SampleReelScriptTests(TempState):
    def test_sample_scenes_pass_the_script_checks(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("sample_reel", Path(__file__).resolve().parents[1] / "scripts" / "sample_reel.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        from engine import tinglish as TG
        for s in [mod.HOOK] + mod.SCENES:
            TG.check_say(s["say"], s["type"])
        scriptwriter.check_extras(mod.SCENES, {"key_points": []})
        self.assertGreaterEqual(len({s.get("emotion") for s in [mod.HOOK] + mod.SCENES}), 2)
        lines = [s["narration"] for s in [mod.HOOK] + mod.SCENES]
        self.assertLessEqual(sum(l.count("?") for l in lines), 1)
        self.assertLessEqual(sum(l.count("!") for l in lines), 1)


class VoiceLikeHimTests(TempState):
    def _voice(self, hz, sec=6.0, swing=0.0):
        t = np.arange(int(24000 * sec)) / 24000
        f = hz * 2 ** (swing / 12 * np.sin(2 * np.pi * 0.5 * t))
        phase = 2 * np.pi * np.cumsum(f) / 24000
        env = 0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 4 * t))  # four "syllables" a second
        return (0.3 * np.sin(phase) * env).astype(np.float32)

    def test_profile_and_comparison(self):
        ref = FX.voice_profile(self._voice(120))
        self.assertAlmostEqual(ref["median_hz"], 120, delta=4)
        a = store.config()["audio"]
        ok, d = video_qa.like_reference(FX.voice_profile(self._voice(122)), ref, a)
        self.assertTrue(ok, d)
        ok, d = video_qa.like_reference(FX.voice_profile(self._voice(160)), ref, a)  # pitched up ~5 semitones
        self.assertFalse(ok)
        self.assertGreater(d["pitch_shift_st"], 4)
        self.assertEqual(video_qa.like_reference(None, ref, a)[0], True)
        r = video_qa.Report()
        r.add("voice_like_him", ok, d, category="audio")
        import json
        json.dumps(r.checks)  # numpy bools must not break the QA report

    def test_calm_punctuation_and_soft_moods(self):
        self.assertLess(tts.MOOD["excited"][0], 1.05)
        seen = {}

        def fake_cli(engine, jobs, work, ref, ref_text, budget):
            seen["texts"] = [j["text"] for j in jobs]
            for j in jobs:
                sf.write(j["out"], self._voice(120, 1.5), 24000)
        scenes = [{"narration": "Wow!", "say": "వావ్!", "emotion": "excited"}, {"narration": "Ok.", "say": "సరే.", "emotion": "calm"}]
        with mock.patch.dict(os.environ, {"VOICE_ENGINES": "indicf5"}), mock.patch.object(tts, "_run_cli", fake_cli), \
                mock.patch.object(tts, "_kokoro_te", lambda t, v, speed=None: (self._voice(120, 2.0), 24000)):
            tts.voice_reel(scenes, self.tmp / "v", {"engines": ["indicf5"], "indicf5_calm_punctuation": True})
        self.assertEqual(seen["texts"], ["వావ్.", "సరే."])


class HouseStyleTests(TempState):
    def test_reels_use_the_dataaitelugu_motion_template(self):
        cfg = store.config()
        self.assertEqual(R.template_for(cfg).name, "motion.html")
        html = R.template_for(cfg).read_text()
        for hook in ("window.initReel", "window.renderAtTime", "window.qaProbe", "window.__memes"):
            self.assertIn(hook, html)
        self.assertNotEqual(html, R.TEMPLATE.read_text())
        r = video_qa.Report()
        r.add("house_style", {"template": "template"}.get("template") == "motion", {}, category="visual")
        self.assertFalse(r.checks[-1]["ok"])
