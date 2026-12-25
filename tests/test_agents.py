"""Offline tests for the agent pipeline. No network: the model chain is faked."""

from __future__ import annotations

import contextlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents import curriculum as C
from agents import budget, events, hook_specialist, llm, pipeline, store, supervisor, topic_scout, video_qa
from engine import design as D
from engine import scenes as SC
from tests import fakes


class TempState(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(store, "STATE", self.tmp / "state"),
                        mock.patch.object(store, "CURRICULUM", self.tmp / "curriculum"),
                        mock.patch.object(store, "OUT", self.tmp / "out")]
        for p in self.patches:
            p.start()
        for d in ("ready", "posted", "claims", "agents"):
            (self.tmp / "state" / d).mkdir(parents=True)
        llm.set_fake(fakes.fake)

    def tearDown(self):
        llm.set_fake(None)
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp)


class DesignTests(unittest.TestCase):
    def test_every_palette_meets_contrast(self):
        for mood in ("dark", "light"):
            for hue in range(0, 360, 15):
                for off in (60, 150, 240):
                    pal = D.build_palette(hue, mood, off)
                    self.assertGreaterEqual(min(pal["checks"].values()), 4.5, (mood, hue, off, pal["checks"]))

    def test_variety_never_repeats_last_reel(self):
        recent = []
        for i in range(30):
            d = {"layout": "centered", "font_pair": "grotesk", "transition": "fade", "background": "grid",
                 "caption_style": "karaoke", "base_hue": 200}
            d, _ = D.enforce_variety(d, recent, f"s{i}")
            fp = D.fingerprint(d)
            if recent:
                for k in ("layout", "font_pair", "transition", "background", "hue_family"):
                    self.assertNotEqual(fp[k], recent[-1][k], k)
            self.assertNotIn(D.fingerprint_id(fp), {D.fingerprint_id(r) for r in recent})
            recent.append(fp)

    def test_batch_lanes_differ(self):
        lanes = D.allocate_lanes(4, [], "x")
        self.assertEqual(len({l["layout"] for l in lanes}), 4)
        self.assertEqual(len({l["font_pair"] for l in lanes}), 4)

    def test_all_fonts_exist(self):
        for name, rel in D.FONT_FILES.items():
            self.assertTrue((store.ROOT / "fonts" / rel).exists(), name)


class ContractTests(unittest.TestCase):
    def test_fixture_script_passes_and_long_text_fails(self):
        for i, s in enumerate(fakes.script()["scenes"]):
            SC.check_scene(s, f"s{i}")
        bad = {"type": "points", "narration": "one two three four", "content": {"headline": "x" * 60, "items": ["a", "b"]}}
        with self.assertRaises(ValueError):
            SC.check_scene(bad, "bad")

    def test_only_open_weight_models_configured(self):
        cfg = store.config()["models"]
        for kind in ("text", "vision", "image", "critic"):
            for m in cfg[kind]:
                self.assertTrue(llm.is_open(m["model"]), m)
        self.assertFalse(llm.is_open("gemini-2.5-flash"))
        self.assertFalse(llm.is_open("gpt-4o"))

    def test_closed_model_in_config_is_refused(self):
        bad = {**store.config()}
        bad["models"] = {**bad["models"], "text": [{"provider": "github", "model": "openai/gpt-4o"}]}
        with mock.patch.object(store, "config", return_value=bad):
            with self.assertRaises(llm.LLMError):
                llm.allowed("text")

    def test_unconfigured_providers_are_skipped(self):
        calls = []
        with mock.patch.object(llm, "_token", lambda p: "t" if p == "openrouter" else None), \
                mock.patch.object(llm, "_openrouter_free", return_value=["meta-llama/llama-3.3-70b-instruct:free"]), \
                mock.patch.object(llm, "_listed", return_value=[]), \
                mock.patch.object(llm, "_call", lambda p, m, *a, **k: calls.append((p, m)) or '{"ok": 1}'):
            self.assertEqual(llm.ask_json("p"), {"ok": 1})
        self.assertEqual(calls[0][0], "openrouter")

    def test_daily_cap_skips_the_rest_of_that_provider(self):
        import io
        import urllib.error
        hosts = []

        def fake_post(url, token, body, timeout=180, extra=None):
            hosts.append((url.split("/")[2], body["model"]))
            if "cloudflare" in url:
                raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, io.BytesIO(
                    b'{"errors":[{"code":4006,"message":"you have used up your daily free allocation of 10,000 neurons"}]}'))
            return {"choices": [{"message": {"content": '{"ok": 1}'}}]}
        cfg = {**store.config()}
        cfg["models"] = {**cfg["models"], "text": [
            {"provider": "cloudflare", "model": "@cf/openai/gpt-oss-120b"},
            {"provider": "cloudflare", "model": "@cf/qwen/qwen3.8-27b"},
            {"provider": "groq", "model": "openai/gpt-oss-20b"}]}
        with mock.patch.object(store, "config", return_value=cfg), mock.patch.object(llm, "_exhausted", set()), \
                mock.patch.object(llm, "_token", return_value="t"), mock.patch.object(llm, "_post", fake_post):
            self.assertEqual(llm.ask_json("p"), {"ok": 1})
            self.assertIn("cloudflare", llm._exhausted)
        self.assertEqual(hosts, [("api.cloudflare.com", "@cf/openai/gpt-oss-120b"),
                                 ("api.groq.com", "openai/gpt-oss-20b")])

    def test_auto_entries_add_listed_open_chat_models(self):
        listed = ["meta/llama-3.3-70b-instruct", "nvidia/nv-embedqa-e5-v5", "gpt-4o",
                  "deepseek-ai/deepseek-v4.1-flash", "meta/llama-guard-4-12b", "qwen/qwen3-next-80b"]
        cfg = {**store.config()}
        cfg["models"] = {**cfg["models"], "text": [
            {"provider": "nvidia", "model": "deepseek-ai/deepseek-v4.1-flash"},
            {"provider": "nvidia", "model": "auto", "max": 5}]}
        with mock.patch.object(store, "config", return_value=cfg), mock.patch.object(llm, "_list_cache", {}), \
                mock.patch.object(llm, "_token", return_value="t"), \
                mock.patch("urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = json.dumps(
                {"data": [{"id": i} for i in listed]}).encode()
            models = [e["model"] for e in llm.allowed("text")]
        # explicit entry first, no duplicate, no embedding / guard / closed models
        self.assertEqual(models[0], "deepseek-ai/deepseek-v4.1-flash")
        self.assertEqual(sorted(models[1:]), ["meta/llama-3.3-70b-instruct", "qwen/qwen3-next-80b"])

    def test_auto_entry_without_key_adds_nothing(self):
        cfg = {**store.config()}
        cfg["models"] = {**cfg["models"], "text": [{"provider": "mistral", "model": "auto"}]}
        with mock.patch.object(store, "config", return_value=cfg), mock.patch.object(llm, "_list_cache", {}), \
                mock.patch.object(llm, "_token", return_value=None):
            self.assertEqual(llm.allowed("text"), [])

    def test_gemma_on_google_gets_no_system_message(self):
        sent = {}

        def fake_post(url, token, body, timeout=180, extra=None):
            sent.update(body)
            return {"choices": [{"message": {"content": "{}"}}]}
        with mock.patch.object(llm, "_token", return_value="t"), mock.patch.object(llm, "_post", fake_post):
            llm._call("google", "gemma-4-31b-it", [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
                      0.5, json_mode=True)
        self.assertEqual(sent["messages"], [{"role": "user", "content": "S\n\nU"}])

    def test_keyless_provider_sends_no_authorization(self):
        seen = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"choices": [{"message": {"content": "{}"}}]}'

        def fake_urlopen(req, timeout=0):
            seen.update({k.lower(): v for k, v in req.header_items()})
            return Resp()
        with mock.patch.dict("os.environ", {}, clear=True), mock.patch("urllib.request.urlopen", fake_urlopen):
            self.assertEqual(llm._token("ovh"), llm.ANON)
            self.assertIsNone(llm._token("nvidia"))
            llm._call("ovh", "gpt-oss-20b", [{"role": "user", "content": "x"}], 0.5, json_mode=True)
        self.assertNotIn("authorization", seen)

    def test_every_provider_in_config_has_an_endpoint(self):
        for kind in ("text", "vision"):
            for e in store.config()["models"][kind]:
                self.assertIn(e["provider"], llm.ENDPOINTS, e)

    def test_reasoning_tags_are_stripped(self):
        self.assertEqual(llm.parse_json('<think>maybe {"x": 0}?</think>\n{"x": 1}'), {"x": 1})

    def test_model_chain_falls_through_transport_errors(self):
        calls = []

        def fake_call(provider, model, messages, temperature, json_mode):
            calls.append(model)
            if len(calls) < 3:
                raise llm.LLMError("down")
            return '{"ok": true}'
        with mock.patch.object(llm, "_call", fake_call), mock.patch.object(llm, "_token", return_value="t"), \
                mock.patch.object(llm, "_openrouter_free", return_value=[]), mock.patch.object(llm, "_listed", return_value=[]):
            self.assertEqual(llm.ask_json("p"), {"ok": True})
        self.assertEqual(len(calls), 3)

    def test_wer(self):
        self.assertEqual(video_qa.wer("a b c".split(), "a b c".split()), 0)
        self.assertAlmostEqual(video_qa.wer("a b c d".split(), "a x c".split()), 0.5)


class LoopTests(TempState):
    def test_month_rotation(self):
        d1 = C.domain_for_month("2026-12")
        d2 = C.domain_for_month("2027-01")
        self.assertNotEqual(d1["slug"], d2["slug"])
        self.assertEqual(C.domain_for_month("2026-12")["slug"], d1["slug"])

    def test_backlog_is_never_empty(self):
        with mock.patch.object(store, "month_key", return_value="2026-12"):
            out = topic_scout.ensure_backlog(10)
            self.assertGreaterEqual(len(out["queue"]), 10)
            slug = out["domain"]["slug"]
            course = C.load_course(slug)
            # plan every topic and post every lesson: the scout must extend the course
            for t in C.ordered_topics(course):
                if not C.topic_path(slug, t["id"]).exists():
                    store.write_json(C.topic_path(slug, t["id"]), {"topic_id": t["id"], "subtopics": []})
            for l in C.lessons_of(slug):
                store.write_json(store.STATE / "posted" / f"{l['id']}.json", {"lesson_id": l["id"]})
            before = len(course["modules"])
            out = topic_scout.ensure_backlog(5)
            self.assertGreater(len(C.load_course(slug)["modules"]), before)
            self.assertGreaterEqual(len(out["queue"]), 5)

    def test_claims_hide_lessons_and_failures_park(self):
        with mock.patch.object(store, "month_key", return_value="2026-12"):
            q = topic_scout.ensure_backlog(5)["queue"]
            lid = q[0]["id"]
            C.claim(lid)
            self.assertEqual(C.stage_of(lid), "in_production")
            for _ in range(3):
                C.claim(lid)
                C.release_claim(lid, failed=True)
            self.assertEqual(C.stage_of(lid), "parked")

    def test_collect_moves_approved_reels_to_buffer(self):
        with mock.patch.object(store, "month_key", return_value="2026-12"):
            q = topic_scout.ensure_backlog(5)["queue"]
            ok, bad = q[0]["id"], q[1]["id"]
            for lid in (ok, bad):
                C.claim(lid)
            res = self.tmp / "dl" / "result-a" / "results"
            res.mkdir(parents=True)
            store.write_json(res / f"{ok}.json", {"lesson_id": ok, "title": "T", "domain": "d", "approved": True,
                                                  "run_id": "1", "finished": store.stamp(), "sha256": "x", "artifact": "reel-x",
                                                  "fingerprint": {"layout": "poster"}, "hook": {"spoken": "h", "pattern": "story"},
                                                  "caption_preview": "c", "series_label": "S"})
            supervisor.collect([ok, bad], str(self.tmp / "dl/*/results/*.json"), str(self.tmp / "dl/*/events.jsonl"))
            self.assertEqual(C.stage_of(ok), "ready")
            self.assertEqual(C.stage_of(bad), "planned")
            health = json.loads((store.STATE / "health.json").read_text())
            self.assertEqual(health["ready"], 1)


class HookTests(unittest.TestCase):
    def test_similar_hooks_are_penalised(self):
        self.assertGreater(hook_specialist.similarity("Your pipeline will run twice tonight",
                                                      "Your pipeline runs twice tonight"), 0.45)

    def test_registry_is_complete(self):
        self.assertGreaterEqual(len(events.REGISTRY), 10)
        self.assertEqual(len(events.REGISTRY), len(events.IDS))


if __name__ == "__main__":
    unittest.main()


class RepairTests(unittest.TestCase):
    """Real model slips seen in the first live run must be repaired, not fatal."""

    def test_lesson_planner_fills_missing_scenario_and_kinds(self):
        from agents import lesson_planner
        d = {"subtopics": [{"title": f"S{i}", "lessons": [
            {"title": "Debug a stuck consumer", "kind": "Adhoc Incident", "key_points": ["lag grows", "rebalance loop"]},
            {"title": "Partition skew", "kind": "complex_problem", "angle": "one hot key", "key_points": "salt the key"},
            {"title": "Write a producer", "kind": "code_walkthrough", "key_points": ["acks=all", "idempotence"]},
            "Offsets explained"]} for i in range(3)]}
        lesson_planner.check(d)
        l = d["subtopics"][0]["lessons"]
        self.assertEqual(l[0]["kind"], "adhoc_incident")
        self.assertTrue(l[0]["scenario"] and l[1]["scenario"] and l[2]["code_hint"])
        self.assertGreaterEqual(len(l[1]["key_points"]), 2)

    def test_lesson_planner_rejects_bare_list_cleanly(self):
        from agents import lesson_planner
        with self.assertRaises(ValueError):
            lesson_planner.check([{"title": "x"}])

    def test_model_chain_feeds_back_any_check_error(self):
        answers = iter(['{"x": 1}', '{"x": 2}'])
        seen = []

        def check(d):
            seen.append(d["x"])
            if d["x"] == 1:
                raise AttributeError("'list' object has no attribute 'get'")
        with mock.patch.object(llm, "_call", lambda *a, **k: next(answers)), \
                mock.patch.object(llm, "_token", return_value="t"), mock.patch.object(llm, "_openrouter_free", return_value=[]), mock.patch.object(llm, "_listed", return_value=[]):
            self.assertEqual(llm.ask_json("p", check), {"x": 2})
        self.assertEqual(seen, [1, 2])

    def test_hook_repair_downgrades_broken_covers(self):
        d = fakes.hook()
        d["hooks"][3]["cover"] = {"style": "NUMBER", "title": "Why is this slow?"}  # number without big
        d["hooks"][0]["cover"]["sticker"] = "x" * 40
        hook_specialist.check(d)
        styles = [h["cover"]["style"] for h in d["hooks"]]
        self.assertIn("question", styles)
        self.assertNotIn("sticker", d["hooks"][0]["cover"])

    def test_art_director_repairs_enums(self):
        from agents import art_director
        d = {"layout": "Editorial", "font_pair": "grotesk", "mood": "DARK", "background": "gradient",
             "transition": "slide", "caption_style": "reveal", "motion": "fast", "logo_corner": "top right",
             "base_hue": "400", "accent_offset": None, "concept": "x", "brief": " ".join(["word"] * 40)}
        art_director.check(d)
        self.assertEqual((d["layout"], d["mood"], d["logo_corner"]), ("editorial", "dark", "top-right"))
        self.assertIn(d["background"], D.BACKGROUNDS)
        self.assertEqual(d["base_hue"], 359)


class HonestyAndArtTests(unittest.TestCase):
    def test_invented_cover_numbers_are_removed(self):
        from agents import facts
        allowed = facts.allowed_from({"title": "Data engineering overview", "key_points": ["three stages"]})
        d = fakes.hook()
        d["hooks"][3]["cover"] = {"style": "number", "big": "3x", "title": "Automation saves $50k?", "sticker": "Real savings"}
        d["hooks"][0]["cover"]["sticker"] = "90% get this wrong"
        hook_specialist.check(d, allowed)
        titles = [h["cover"]["title"] for h in d["hooks"]]
        self.assertNotIn("Automation saves $50k?", titles)
        self.assertNotIn("sticker", d["hooks"][0]["cover"])

    def test_scene_plan_rules(self):
        from agents import art_director
        scenes = [{"type": t} for t in ("cover", "points", "code", "scenario", "recap")]
        d = {"world": "a data centre", "scenes": [{"art": "x", "mascot": "big"}] * 5}
        plan = art_director.plan_scenes(d, scenes, max_images=3)
        self.assertEqual(plan[0]["mascot"], "big")
        self.assertIsNone(plan[2]["art"])
        self.assertEqual(plan[2]["mascot"], "none")
        self.assertLessEqual(sum(bool(p["art"]) for p in plan), 3)
        self.assertLessEqual(sum(p["mascot"] == "big" for p in plan), 2)

    def test_terminal_layout_is_always_dark(self):
        d = {"layout": "terminal", "font_pair": "grotesk", "transition": "fade", "background": "grid",
             "caption_style": "reveal", "base_hue": 10, "mood": "light"}
        d, _ = D.enforce_variety(d, [], "s")
        self.assertEqual(d["mood"], "dark")


class BudgetAndRevisionTests(TempState):
    """Token limits and the routed revision loop (see agents/budget.py, pipeline.step_revise)."""

    def _chain(self, call):
        stack = contextlib.ExitStack()
        for p in (mock.patch.object(llm, "_call", call), mock.patch.object(llm, "_token", return_value="t"),
                  mock.patch.object(llm, "_openrouter_free", return_value=[]),
                  mock.patch.object(llm, "_listed", return_value=[])):
            stack.enter_context(p)
        return stack

    def test_one_ask_stops_after_max_requests(self):
        llm.set_fake(None)
        calls = []

        def bad(*a, **k):
            calls.append(1)
            return '{"x": 1}'

        def never(d):
            raise ValueError("nope")
        with self._chain(bad):
            with self.assertRaises(llm.LLMError):
                llm.ask_json("p", never)
        self.assertEqual(len(calls), budget.cfg()["max_requests_per_ask"])

    def test_lesson_budget_stops_model_calls(self):
        llm.set_fake(None)
        budget.scope("L1")
        try:
            def big(*a, **k):
                llm._last_usage = 999999
                return '{"x": 1}'
            with self._chain(big):
                self.assertEqual(llm.ask_json("p"), {"x": 1})   # first call allowed, then over budget
                with self.assertRaises(budget.BudgetExceeded):
                    llm.ask_json("p")
            self.assertGreaterEqual(budget.spent("L1"), 999999)
        finally:
            budget.scope(None)

    def test_plan_fits_daily_budget(self):
        c = budget.cfg()
        budget.record_day(c["daily_tokens"] - c["max_tokens_per_lesson"] * 2 + 1, 1)
        self.assertEqual(budget.reels_that_fit(4)[0], 1)

    def test_events_feed_daily_usage(self):
        tokens, n = budget.tokens_in_events([{"model_calls": [{"tokens": 10}, {"tokens": 5, "ok": False}]}])
        self.assertEqual((tokens, n), (15, 2))

    def test_route_patches_only_overflowing_scenes(self):
        rep = {"checks": [
            {"check": "layout", "ok": False, "skipped": False, "detail": [
                {"scene": 3, "type": "points", "kind": "content_overflow", "text": "x"},
                {"scene": 0, "type": "cover", "kind": "font_too_small", "text": "Lesson 4"}]},
            {"check": "scene_sync", "ok": False, "skipped": False, "advisory": True, "detail": []},
            {"check": "vision_review", "ok": True, "skipped": True, "detail": "skipped"}]}
        fix = pipeline.route(rep)
        self.assertEqual(sorted(fix["patch"]), [2])   # plan scene 3 = script scene 2; cover needs no rewrite
        self.assertFalse(fix["rewrite"] or fix["redesign"] or fix["revoice"])

    def test_route_contrast_redesigns_and_length_rewrites(self):
        rep = {"checks": [
            {"check": "layout", "ok": False, "skipped": False, "detail": [{"scene": 2, "kind": "low_contrast"}]},
            {"check": "length", "ok": False, "skipped": False, "detail": "90s"}]}
        fix = pipeline.route(rep)
        self.assertTrue(fix["redesign"] and fix["rewrite"])
        self.assertEqual(fix["patch"], {})

    def test_scene_sync_is_advisory(self):
        r = video_qa.Report()
        r.add("scene_sync", False, [{"scene": 1, "drift": -1.1}], category="audio", advisory=True)
        self.assertEqual(r.issues, [])

    def test_hidden_fields_are_not_expected_on_screen(self):
        sc = {"type": "cover", "content": {"style": "warning", "title": "Stop this"}}
        self.assertEqual(SC.on_screen_text(sc), ["Stop this"])

    def test_crashed_runs_do_not_park_lessons_early(self):
        with mock.patch.object(store, "month_key", return_value="2026-12"):
            lid = topic_scout.ensure_backlog(5)["queue"][0]["id"]
            for _ in range(5):
                C.claim(lid)
                C.release_claim(lid, failed=True, infra=True)
            self.assertEqual(C.stage_of(lid), "planned")
            for _ in range(3):
                C.claim(lid)
                C.release_claim(lid, failed=True)
            self.assertEqual(C.stage_of(lid), "parked")
            self.assertEqual(C.unpark(), 1)
            self.assertEqual(C.stage_of(lid), "planned")
