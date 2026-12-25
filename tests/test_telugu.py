"""Telugu channel: Tinglish rules, series and Day N/100, the voice chain, Meta publishing, DMs."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

from agents import dm_responder, hook_specialist, lead_magnet, meta_publish, publisher, scriptwriter, series, store
from agents import video_qa
from engine import tinglish as TG
from engine import tts
from tests import fakes
from tests.test_agents import TempState

SAY = "పైప్‌లైన్ అంటే డేటా ని ఒక చోట నుంచి ఇంకో చోటకి తీసుకెళ్ళే రోడ్డు."


class TinglishTests(TempState):
    def test_say_must_be_telugu_script_only(self):
        TG.check_say(SAY, "s")
        for bad in ("Pipeline ante data road", "పైప్‌లైన్ SQL తో", "మూడు 3 స్టెప్స్", "", None):
            with self.assertRaises(ValueError):
                TG.check_say(bad, "s")

    def test_plain_english_narration_is_rejected_tinglish_passes(self):
        TG.check_tinglish("Pipeline ante data ni oka chota nunchi inko chotaki teesukelle road.", "s")
        with self.assertRaises(ValueError):
            TG.check_tinglish("A pipeline moves data from one place to another every night.", "s")
        TG.check_tinglish("Use MERGE.", "s")  # too short to judge

    def test_reel_mix_needs_telugu_across_the_reel(self):
        scenes = fakes.script()["scenes"]
        TG.check_reel_mix(scenes)
        english = [{"narration": "Retries are normal and merges keep the data correct for every rerun."}] * 5
        with self.assertRaises(ValueError):
            TG.check_reel_mix(english)

    def test_spell_and_numbers_read_in_telugu_letters(self):
        self.assertEqual(TG.spell("SQL"), "ఎస్ క్యూ ఎల్")
        self.assertEqual(TG.spell("etl2"), "ఈ టీ ఎల్ టూ")
        self.assertEqual(TG.number_te(7), "సెవెన్")
        self.assertEqual(TG.number_te(42), "ఫార్టీ టూ")
        self.assertEqual(TG.number_te(100), "వన్ హండ్రెడ్")
        for n in range(1, 101):
            self.assertFalse(any(c.isascii() and c.isalnum() for c in TG.number_te(n)), n)

    def test_character_error_rate(self):
        self.assertEqual(TG.cer(SAY, SAY), 0.0)
        self.assertEqual(TG.cer(SAY, ""), 1.0)
        self.assertLess(TG.cer(SAY, SAY.replace("రోడ్డు", "రోడు")), 0.1)


class ScriptRulesTests(TempState):
    lesson = {"id": "l--01", "title": "Idempotent loads", "topic_title": "Pipelines", "kind": "adhoc_incident",
              "key_points": ["Use a merge key", "Track a watermark"], "series": "explainer"}

    def test_fake_script_passes_and_gets_both_ctas(self):
        d = fakes.script()
        scriptwriter.check(self.lesson)(d)
        recap = d["scenes"][-1]
        self.assertIn("ani comment cheyyandi", recap["narration"])
        self.assertIn(lead_magnet.spoken_cta_te(self.lesson), recap["say"])

    def test_missing_say_or_english_narration_is_rejected(self):
        d = fakes.script()
        del d["scenes"][1]["say"]
        with self.assertRaisesRegex(ValueError, "say"):
            scriptwriter.check(self.lesson)(d)
        d = fakes.script()
        d["scenes"][1]["narration"] = "An idempotent load gives the same result every single time it runs."
        with self.assertRaisesRegex(ValueError, "plain English"):
            scriptwriter.check(self.lesson)(d)

    def test_word_budget_follows_the_series(self):
        lo_c, hi_c = scriptwriter.word_range({"series": "challenge"})
        lo_e, hi_e = scriptwriter.word_range({"series": "explainer"})
        self.assertGreater(hi_c, hi_e)
        self.assertLess(hi_c, 154)  # shorter than the English channel: reels stay under a minute
        d = fakes.script()
        d["scenes"] = d["scenes"][:4] + [d["scenes"][1]] * 6 + [d["scenes"][2], d["scenes"][-1]]  # 60-90s story budget
        with self.assertRaisesRegex(ValueError, "total narration"):
            scriptwriter.check(self.lesson)(d)


class SeriesTests(TempState):
    def _lessons(self, n):
        return [{"id": f"l{i}", "title": f"T{i}"} for i in range(n)]

    def test_rotation_and_day_numbers(self):
        out = series.assign(self._lessons(4))
        self.assertEqual([l["series"] for l in out], ["challenge", "explainer", "challenge", "explainer"])
        self.assertEqual([l.get("day") for l in out], [1, None, 2, None])
        self.assertEqual(series.label(out[2]), "Day 2/100")

    def test_failed_day_is_reused_first(self):
        series.assign(self._lessons(3))  # l0 day 1, l2 day 2
        series.release("l0")
        nxt = series.assign([{"id": "x"}, {"id": "y"}])  # rotation continues: explainer, challenge
        self.assertEqual(nxt[0]["series"], "explainer")
        self.assertEqual(nxt[1]["day"], 1)
        again = series.assign([{"id": "z"}, {"id": "w"}])
        self.assertEqual(again[1]["day"], 3)

    def test_season_two_after_day_100(self):
        s = series.load()
        s["next_day"] = 101
        series.save(s)
        out = series.assign([{"id": "a"}])
        self.assertEqual((out[0]["day"], out[0]["season"]), (1, 2))
        self.assertEqual(series.label(out[0]), "S2 Day 1/100")

    def test_publish_order_counts_up_and_alternates(self):
        items = [{"lesson_id": "c3", "series": "challenge", "day": 3, "created": "1"},
                 {"lesson_id": "c2", "series": "challenge", "day": 2, "created": "2"},
                 {"lesson_id": "e1", "series": "explainer", "created": "0"}]
        self.assertEqual([i["lesson_id"] for i in series.publish_order(items)], ["c2", "c3", "e1"])
        series.mark_published({"lesson_id": "c2", "series": "challenge"})
        self.assertEqual(series.publish_order(items)[0]["lesson_id"], "e1")

    def test_hook_says_the_day(self):
        lesson = {"series": "challenge", "day": 7}
        spoken, say = hook_specialist.with_day(lesson, "Mee data ready ga undha?", "మీ డేటా రెడీ గా ఉందా?")
        self.assertIn("Day 7", spoken)
        self.assertIn("డే సెవెన్", say)
        TG.check_say(say, "hook")
        self.assertEqual(hook_specialist.with_day(lesson, "Day 7 lo JOIN nerchukundam", "డే సెవెన్ లో జాయిన్"),
                         ("Day 7 lo JOIN nerchukundam", "డే సెవెన్ లో జాయిన్"))
        self.assertEqual(hook_specialist.with_day({"series": "explainer"}, "a", "b"), ("a", "b"))

    def test_hook_specialist_end_to_end_with_fake_model(self):
        lesson = {"id": "l1", "title": "Idempotent loads", "topic_title": "Pipelines", "kind": "concept",
                  "key_points": ["Use a merge key"], "series": "challenge", "day": 12}
        from agents.events import agent
        with agent("hook_specialist", lesson["title"]) as run:
            hook = hook_specialist.write(lesson, fakes.script(), [], run)
        self.assertEqual(hook["content"]["sticker"], "Day 12/100")
        self.assertIn("Day 12", hook["narration"])
        TG.check_say(hook["say"], "hook")


def _tone(seconds=1.5, sr=24000):
    t = np.arange(int(sr * seconds)) / sr
    return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sr


class VoiceChainTests(TempState):
    scenes = [{"narration": "Pipeline ante data road.", "say": SAY}, {"narration": "Inka JOIN chuddam.", "say": "ఇంకా జాయిన్ చూద్దాం."}]

    def test_engine_order_and_text_per_engine(self):
        self.assertEqual(tts.engine_order({"engines": ["indicf5", "chatterbox", "kokoro"]}), ["indicf5", "kokoro"])
        self.assertEqual(tts.engine_order({}), ["indicf5", "kokoro"])
        with mock.patch.dict(os.environ, {"VOICE_ENGINES": "chatterbox"}):
            self.assertEqual(tts.engine_order({}), ["indicf5", "kokoro"])
        with mock.patch.dict(os.environ, {"VOICE_ENGINES": "kokoro,bogus,indicf5"}):
            self.assertEqual(tts.engine_order({}), ["kokoro", "indicf5"])
        self.assertEqual(tts.engine_text("indicf5", self.scenes[0]), SAY)
        with self.assertRaises(tts.VoiceError):
            tts.engine_text("chatterbox", {"narration": "Follow @dataaitelugu", "say": SAY})
        with self.assertRaises(tts.VoiceError):
            tts.engine_text("kokoro", {"narration": "no say"})

    def test_falls_through_to_the_first_engine_that_voices_the_whole_reel(self):
        def fake_cli(engine, jobs, work, ref, ref_text, budget):
            if engine == "indicf5":
                raise tts.VoiceError("gated model, no access")
            for j in jobs:
                sf.write(j["out"], *_tone())
        with mock.patch.dict(os.environ, {"VOICE_ENGINES": ""}), \
                mock.patch.object(tts, "_run_cli", fake_cli), mock.patch.object(tts, "_kokoro_te", lambda t, v, speed=None: _tone()):
            info = tts.voice_reel(self.scenes, self.tmp / "v", {"engines": ["indicf5", "chatterbox", "kokoro"]})
        self.assertEqual(info["engine"], "kokoro")
        self.assertEqual([t["engine"] for t in info["tried"]], ["indicf5", "kokoro"])
        self.assertEqual(len(info["files"]), 2)

    def test_indicf5_without_secret_clones_a_kokoro_clip_with_known_words(self):
        seen = {}

        def fake_cli(engine, jobs, work, ref, ref_text, budget):
            seen.update(ref=ref, ref_text=ref_text, texts=[j["text"] for j in jobs])
            for j in jobs:
                sf.write(j["out"], *_tone())
        with mock.patch.dict(os.environ, {"VOICE_REF_B64": "", "VOICE_REF_PATH": ""}), \
                mock.patch.object(tts, "_run_cli", fake_cli), mock.patch.object(tts, "_kokoro_te", lambda t, v, speed=None: _tone()):
            info = tts.voice_reel(self.scenes, self.tmp / "v", {"engines": ["indicf5"]})
        self.assertEqual((info["engine"], info["reference"]), ("indicf5", "kokoro"))
        self.assertEqual(seen["ref_text"], tts.FALLBACK_REF_TEXT)
        self.assertEqual(seen["texts"], [SAY, "ఇంకా జాయిన్ చూద్దాం."])

    def test_silent_output_moves_on_and_all_failing_raises(self):
        quiet = (np.zeros(24000, dtype=np.float32), 24000)
        with mock.patch.object(tts, "_kokoro_te", lambda t, v, speed=None: quiet), mock.patch.object(tts, "_run_cli",
                                                                                       side_effect=tts.VoiceError("x")):
            with self.assertRaises(tts.VoiceError):
                tts.voice_reel(self.scenes, self.tmp / "v", {"engines": ["indicf5", "kokoro"]})

    def test_reference_secret_is_decoded_and_cleaned(self):
        import base64
        wav = self.tmp / "ref.wav"
        t, _ = _tone(2.0, 16000)
        sf.write(wav, t, 16000, subtype="PCM_16")  # small: one env var holds at most 128 KB
        with mock.patch.dict(os.environ, {"VOICE_REF_B64": base64.b64encode(wav.read_bytes()).decode(),
                                          "VOICE_REF_TEXT": "namaskaram"}):
            ref, text = tts.prepare_reference(self.tmp / "work")
        self.assertTrue(ref and ref.exists())
        self.assertEqual(text, "namaskaram")
        with mock.patch.dict(os.environ, {"VOICE_REF_B64": "bm90IGF1ZGlv"}):
            self.assertEqual(tts.prepare_reference(self.tmp / "w2"), (None, ""))

    def test_voice_worker_splits_long_telugu_lines(self):
        from engine import voice_cli
        parts = voice_cli.sentences(SAY * 6, limit=200)
        self.assertTrue(all(len(p) <= 201 for p in parts))
        self.assertEqual("".join(parts).replace(" ", ""), (SAY * 6).replace(" ", ""))

    def test_kokoro_telugu_call_uses_espeak_telugu(self):
        calls = []

        class FakeEngine:
            def create(self, text, voice, speed, lang):
                calls.append(lang)
                return _tone()
        with mock.patch.object(tts, "_engine", lambda: FakeEngine()):
            tts._kokoro_te(SAY, "hf_alpha")
        self.assertEqual(calls, ["te"])


class SpeechLengthTests(TempState):
    def test_scene_far_shorter_than_its_line_fails(self):
        cfg = store.config()
        plan = {"scenes": [{"narration": "a b c d", "say": SAY}, {"narration": "a b c d", "say": SAY}]}
        meta = {"voice_engine": "indicf5", "timings": [{"speech": [0.3, 4.0]}, {"speech": [4.3, 4.6]}]}
        got = video_qa.speech_lengths(meta, plan, cfg)
        self.assertEqual([g["ok"] for g in got], [True, False])
        meta["voice_engine"] = "piper"  # an engine reading the Roman line is judged by words
        self.assertTrue(video_qa.speech_lengths(meta, plan, cfg)[0]["ok"])


class FakeGraph:
    """Records Graph API calls and answers like Meta."""

    def __init__(self, statuses=("IN_PROGRESS", "FINISHED")):
        self.calls, self.statuses = [], list(statuses)

    def __call__(self, method, url, headers, data, timeout):
        self.calls.append((method, url, headers, data))
        if "rupload.facebook.com" in url:
            return 200, {"success": True, "message": "Upload successful."}
        if method == "POST" and url.endswith("/media"):
            return 200, {"id": "C1"}
        if method == "GET" and "/C1?" in url:
            return 200, {"status_code": self.statuses.pop(0) if self.statuses else "FINISHED"}
        if url.endswith("/media_publish"):
            return 200, {"id": "M1"}
        if "/M1?" in url:
            return 200, {"id": "M1", "permalink": "https://www.instagram.com/reel/abc/", "timestamp": "t"}
        if url.endswith("/messages"):
            return 200, {"recipient_id": "r", "message_id": "m"}
        if method == "GET" and "/178?" in url:
            return 200, {"id": "178", "username": "dataaitelugu"}
        return 400, {"error": {"message": "unexpected", "code": 100}}


class MetaPublishTests(TempState):
    def _ig(self, flow="unified_login", graph=None):
        return meta_publish.MetaPublisher("178", "Bearer secret-token", flow, "v27.0", poll_interval=0,
                                          transport=graph or FakeGraph(), sleep_fn=lambda s: None)

    def test_public_url_flow(self):
        g = FakeGraph()
        res = self._ig("instagram_login", g).publish_reel("cap", video_url="https://raw.example.com/a.mp4")
        self.assertEqual((res["instagram_media_id"], res["permalink"]), ("M1", "https://www.instagram.com/reel/abc/"))
        method, url, headers, data = g.calls[0]
        self.assertEqual(url, "https://graph.instagram.com/v27.0/178/media")
        self.assertEqual((data["media_type"], data["video_url"], data["share_to_feed"]),
                         ("REELS", "https://raw.example.com/a.mp4", "true"))
        self.assertEqual(headers["Authorization"], "Bearer secret-token")  # "Bearer " not doubled

    def test_file_upload_flow_on_facebook_host(self):
        g = FakeGraph()
        video = self.tmp / "reel.mp4"
        video.write_bytes(b"0" * 2048)
        made = []
        self._ig("unified_login", g).publish_reel("cap", video_file=video, on_container_created=made.append)
        self.assertEqual(made, ["C1"])
        create = g.calls[0]
        self.assertEqual(create[3]["upload_type"], "resumable")
        self.assertNotIn("video_url", create[3])
        up = next(c for c in g.calls if "rupload" in c[1])
        self.assertEqual(up[1], "https://rupload.facebook.com/ig-api-upload/v27.0/C1")
        self.assertEqual((up[2]["Authorization"], up[2]["offset"], up[2]["file_size"]),
                         ("OAuth secret-token", "0", "2048"))
        self.assertEqual(up[3], b"0" * 2048)

    def test_instagram_login_cannot_upload_a_file(self):
        with self.assertRaisesRegex(meta_publish.MetaPublishError, "public video URL"):
            self._ig("instagram_login").publish_reel("cap", video_file=self.tmp / "x.mp4")

    def test_errors_are_classified_and_tokens_redacted(self):
        def denied(method, url, headers, data, timeout):
            return 400, {"error": {"message": "Invalid OAuth access_token=abc123", "code": 190}}
        with self.assertRaises(meta_publish.MetaAuthError) as cm:
            self._ig(graph=denied).validate_credentials()
        self.assertNotIn("abc123", str(cm.exception))
        self.assertEqual(meta_publish.redact("Bearer xyz123456"), "Bearer [redacted]")
        self.assertEqual(meta_publish.redact("OAuth access_token=abc"), "OAuth access_token=[redacted]")

    def test_facebook_login_user_token_passes_the_check_without_a_variable(self):
        def graph(method, url, headers, data, timeout):
            if "/me?" in url:
                return 200, {"id": "999"}
            if "assigned_instagram_accounts" in url:
                return 400, {"error": {"message": "Unsupported get request", "code": 100}}
            if "/178?" in url:
                return 200, {"id": "178", "username": "dataaitelugu"}
            return 400, {"error": {"message": "unexpected", "code": 100}}
        got = self._ig(graph=graph).validate_credentials()
        self.assertEqual((got["username"], got["login_flow"]), ("dataaitelugu", "facebook_login"))

        def wrong_account(method, url, headers, data, timeout):
            if "/me?" in url:
                return 200, {"id": "999"}
            return 400, {"error": {"message": "Unsupported get request", "code": 100}}
        with self.assertRaises(meta_publish.MetaPublishError):
            self._ig(graph=wrong_account).validate_credentials()

    def test_container_error_stops(self):
        with self.assertRaises(meta_publish.MetaMediaProcessingError):
            self._ig(graph=FakeGraph(statuses=("ERROR",))).publish_reel("cap", video_url="https://x.example/a.mp4")


class PublisherTests(TempState):
    def setUp(self):
        super().setUp()
        self.item = {"lesson_id": "l--07", "title": "ETL vs ELT Paradigm Shift", "domain": "data-engineering",
                     "run_id": "1", "artifact": "reel-l--07", "series": "challenge", "day": 4,
                     "created": store.stamp(), "hook": {"spoken": "Day 4"}}
        self.reel = b"fake mp4 bytes" * 100
        import hashlib
        self.item["sha256"] = hashlib.sha256(self.reel).hexdigest()
        store.write_json(store.STATE / "ready" / "l--07.json", self.item)
        self.root = mock.patch.object(store, "ROOT", self.tmp)
        self.root.start()

    def tearDown(self):
        self.root.stop()
        super().tearDown()

    def _gh(self, *args, check=True):
        dest = Path(args[args.index("-D") + 1])
        (dest / "reel.mp4").write_bytes(self.reel)
        (dest / "qa_report.json").write_text(json.dumps({"approved": True}))
        (dest / "caption.txt").write_text("Hook line\n\nBody\n\n#etl")
        return subprocess.CompletedProcess(args, 0, "", "")

    def test_posts_by_file_upload_and_records_the_media_id(self):
        g = FakeGraph()
        ig = meta_publish.MetaPublisher("178", "tok", "unified_login", "v27.0", poll_interval=0, transport=g,
                                        sleep_fn=lambda s: None)
        with mock.patch.object(publisher, "_gh", self._gh), mock.patch.dict(os.environ, {"PUBLIC_MEDIA_BASE_URL": ""}):
            publisher.publish(ig=ig)
        posted = store.read_json(store.STATE / "posted" / "l--07.json")
        self.assertEqual(posted["ig_media_id"], "M1")
        self.assertEqual(posted["instagram"]["permalink"], "https://www.instagram.com/reel/abc/")
        self.assertFalse((store.STATE / "ready" / "l--07.json").exists())
        self.assertFalse((store.STATE / "publishing" / "l--07.json").exists())
        self.assertEqual(series.load()["last_published"], "challenge")
        caption = next(c[3]["caption"] for c in g.calls if c[1].endswith("/media"))
        self.assertTrue(caption.startswith("📘 Comment ETL cheyyandi"))

    def test_public_url_mode_pushes_the_archive_then_posts_its_url(self):
        g = FakeGraph()
        ig = meta_publish.MetaPublisher("178", "tok", "instagram_login", "v27.0", poll_interval=0, transport=g,
                                        sleep_fn=lambda s: None)
        pushed = []
        with mock.patch.object(publisher, "_gh", self._gh), \
                mock.patch.dict(os.environ, {"PUBLIC_MEDIA_BASE_URL": "https://raw.githubusercontent.com/o/r/main/"}), \
                mock.patch.object(publisher, "push_archive", pushed.append), \
                mock.patch.object(publisher, "wait_public", lambda url: None):
            publisher.publish(ig=ig)
        self.assertEqual(len(pushed), 1)
        url = next(c[3]["video_url"] for c in g.calls if c[1].endswith("/media"))
        self.assertTrue(url.startswith("https://raw.githubusercontent.com/o/r/main/archive/reel-"))
        self.assertTrue((self.tmp / "archive").exists())

    def test_an_earlier_published_container_is_not_posted_twice(self):
        store.write_json(store.STATE / "publishing" / "l--07.json", {"creation_id": "C1", "tag": "t"})
        g = FakeGraph(statuses=("PUBLISHED",))
        ig = meta_publish.MetaPublisher("178", "tok", "unified_login", "v27.0", poll_interval=0, transport=g,
                                        sleep_fn=lambda s: None)
        with mock.patch.object(publisher, "_gh", self._gh):
            publisher.publish(ig=ig)
        self.assertFalse(any(c[1].endswith("/media") and c[0] == "POST" for c in g.calls))
        self.assertTrue(store.read_json(store.STATE / "posted" / "l--07.json")["instagram"]["recovered"])

    def test_no_secrets_means_nothing_is_posted(self):
        ig = meta_publish.MetaPublisher("", "", "unified_login", transport=FakeGraph())
        with self.assertRaisesRegex(RuntimeError, "META_ACCESS_TOKEN"):
            publisher.publish(ig=ig)
        self.assertTrue((store.STATE / "ready" / "l--07.json").exists())

    def test_dry_run_reads_only(self):
        g = FakeGraph()
        ig = meta_publish.MetaPublisher("178", "tok", "facebook_login", transport=g)
        with mock.patch.object(publisher, "_gh", self._gh):
            g.calls.clear()
            publisher.publish(dry_run=True, ig=ig)
        self.assertTrue(all(c[0] == "GET" for c in g.calls))
        self.assertTrue((store.STATE / "ready" / "l--07.json").exists())


class DMTests(TempState):
    def setUp(self):
        super().setUp()
        store.write_json(store.STATE / "posted" / "a.json", {"lesson_id": "a", "ig_media_id": "M1",
                                                              "lead_magnet": {"keyword": "ETL", "title": "ETL Guide",
                                                                              "pdf": "reel-etl.pdf", "specific": True}})
        now = store.stamp().replace("Z", "+0000")
        self.comments = [{"id": "c1", "text": "ETL please", "timestamp": now, "from": {"id": "u1"}},
                         {"id": "c2", "text": "nice video", "timestamp": now, "from": {"id": "u2"}},
                         {"id": "c3", "text": "etl", "timestamp": "2020-01-01T00:00:00+0000", "from": {"id": "u3"}},
                         {"id": "c4", "text": "ETL", "timestamp": now, "from": {"id": "178"}},
                         {"id": "c5", "text": "RETLX", "timestamp": now, "from": {"id": "u5"}}]
        self.sent = []

    def _transport(self, method, url, headers, data, timeout):
        if url.split("?")[0].endswith("/178/media"):
            return 200, {"data": [{"id": "M1", "caption": "📘 Comment ETL cheyyandi..."}]}
        if "/M1/comments" in url:
            return 200, {"data": self.comments}
        if url.endswith("/178/messages"):
            self.sent.append(data)
            return 200, {"message_id": "x"}
        return 400, {"error": {"message": url}}

    def test_one_private_reply_per_keyword_comment(self):
        ig = meta_publish.MetaPublisher("178", "tok", "instagram_login", transport=self._transport)
        out = dm_responder.run(ig=ig)
        self.assertEqual([s["comment"] for s in out["sent"]], ["c1"])
        body = self.sent[0]
        self.assertEqual(json.loads(body["recipient"]), {"comment_id": "c1"})
        text = json.loads(body["message"])["text"]
        self.assertIn("/reel-etl.pdf", text)
        self.assertNotRegex(text.replace("@dataaitelugu", ""), r"@\w")
        self.assertEqual(dm_responder.run(ig=ig)["sent"], [])  # remembered, never sent twice
        self.assertEqual(len(self.sent), 1)

    def test_dry_run_sends_nothing(self):
        ig = meta_publish.MetaPublisher("178", "tok", "instagram_login", transport=self._transport)
        out = dm_responder.run(dry_run=True, ig=ig)
        self.assertEqual(len(out["sent"]), 1)
        self.assertEqual(self.sent, [])
        self.assertEqual(dm_responder.load_handled(), {})

    def test_message_never_mentions_other_accounts(self):
        with mock.patch.object(dm_responder, "cfg", lambda: {"message": "Hi @someone, {title}: {url} @dataaitelugu"}):
            msg = dm_responder.message_for({"keyword": "ETL", "title": "ETL", "pdf": "reel-etl.pdf"})
        self.assertNotIn("@someone", msg)
        self.assertIn("@dataaitelugu", msg)


class AudioFeelTests(TempState):
    def _speechlike(self, seconds=12.0, glide=True, gaps=True):
        sr = 24000
        t = np.arange(int(sr * seconds)) / sr
        f0 = 140 + (40 * np.sin(2 * np.pi * 0.4 * t) if glide else np.zeros_like(t))   # intonation that rises and falls
        phase = 2 * np.pi * np.cumsum(f0) / sr
        x = 0.3 * (np.sin(phase) + 0.5 * np.sin(2 * phase) + 0.25 * np.sin(3 * phase))
        if gaps:
            for k in np.arange(1.5, seconds, 1.8):                     # a breath every ~2 s
                x[int(k * sr): int((k + 0.3) * sr)] = 0
        return x.astype(np.float32)

    def test_monotone_read_is_flat_and_intonation_is_not(self):
        from engine import audio_fx as FX
        self.assertLess(FX.pitch_spread(self._speechlike(glide=False)), 0.8)
        self.assertGreater(FX.pitch_spread(self._speechlike(glide=True)), 1.5)

    def test_pauses_are_found(self):
        from engine import audio_fx as FX
        self.assertGreaterEqual(len(FX.pauses(self._speechlike())), 5)
        self.assertEqual(FX.pauses(self._speechlike(gaps=False)), [])

    def test_mix_keeps_music_well_under_the_voice_and_adds_cues(self):
        from engine import audio_fx as FX
        voice = self._speechlike()
        timings = [{"start": 0.0}, {"start": 4.0}, {"start": 8.0}]
        out = FX.mix(voice, timings, "k", {})
        self.assertEqual(out["mix"].size, voice.size)
        self.assertGreater(FX.voice_over_music_db(voice, out["bed"]), 12)
        self.assertGreater(float(np.abs(out["cues"]).max()), 0.05)
        loud = FX.mix(voice, timings, "k", {"bgm_under_voice": 0.9, "bgm_in_pauses": 0.9})
        self.assertLess(FX.voice_over_music_db(voice, loud["bed"]), 12)
        self.assertEqual(float(np.abs(FX.mix(voice, timings, "k", {"bgm": False, "sfx": False})["bed"]).max()), 0.0)

    def test_pauses_vary_and_are_longer_after_questions(self):
        from engine import audio_fx as FX
        scenes = [{"narration": "Hook"}, {"narration": "Meeku telusa?"}, {"narration": "Simple ga."},
                  {"type": "code", "narration": "Code idi."}, {"narration": "Last."}]
        p = [FX.pause_after(s, i, len(scenes), "seed") for i, s in enumerate(scenes)]
        self.assertGreaterEqual(p[1], 0.55)
        self.assertLess(p[2], p[1])
        self.assertEqual(p[-1], 0.0)

    def test_quality_gate_rejects_flat_pauseless_or_drowned_audio(self):
        cfg = store.config()

        def run(voice, bed):
            sf.write(self.tmp / "v.wav", voice, 24000)
            sf.write(self.tmp / "b.wav", bed, 24000)
            r = video_qa.Report()
            video_qa.check_audio_feel({"voice_only": str(self.tmp / "v.wav"), "bed_track": str(self.tmp / "b.wav"),
                                       "voice_engine": "indicf5"}, cfg, r)
            return {c["check"]: c["ok"] for c in r.checks if not c["advisory"] and not c.get("skipped")}

        good = self._speechlike()
        quiet_bed = (0.01 * np.sin(np.arange(good.size) / 30)).astype(np.float32)
        self.assertEqual(run(good, quiet_bed), {"voice_natural": True, "bgm_level": True})
        self.assertFalse(run(self._speechlike(glide=False), quiet_bed)["voice_natural"])
        self.assertFalse(run(self._speechlike(gaps=False), quiet_bed)["voice_natural"])
        self.assertFalse(run(good, (0.3 * np.sin(np.arange(good.size) / 30)).astype(np.float32))["bgm_level"])
        self.assertFalse(run(good, np.zeros_like(good))["bgm_level"])  # no BGM at all


class ReferenceTrimTests(TempState):
    def test_long_clip_is_cut_at_its_quietest_moment(self):
        sr = 24000
        t = np.arange(int(sr * 15)) / sr
        a = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        a[int(sr * 7.2):int(sr * 7.5)] = 0.0  # the pause between two sentences
        p = self.tmp / "ref.wav"
        sf.write(p, a, sr)
        got = tts.trim_reference(p, 9.0)
        self.assertTrue(7.1 < got < 7.6, got)
        b, _ = sf.read(p)
        self.assertAlmostEqual(len(b) / sr, got, places=2)

    def test_short_clip_is_left_alone(self):
        sr = 24000
        p = self.tmp / "short.wav"
        sf.write(p, np.full(sr * 6, 0.2, dtype=np.float32), sr)
        self.assertAlmostEqual(tts.trim_reference(p, 9.0), 6.0, places=2)
