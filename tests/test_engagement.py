"""Engagement Analyst: normalise, join, score, shrink and the hook A/B choice."""

from __future__ import annotations

from datetime import timedelta

from agents import engagement as E
from agents import memory, store
from tests.test_agents import TempState


def _row(i, line, skip, views=100, saves=1, days_ago=5, kind="REELS"):
    ts = (store.now() - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S+0000")
    return {"id": str(i), "ts": ts, "type": kind, "first_line": line, "reach": views * 0.9, "views": views,
            "likes": 1, "comments": 0, "saves": saves, "shares": 0, "reposts": None,
            "avg_watch_ms": 3000, "skip_rate": skip}


class EngagementTests(TempState):
    def _posted(self, lid, cover_title, pattern, style):
        store.write_json(store.STATE / "posted" / f"{lid}.json", {
            "lesson_id": lid, "title": cover_title, "posted": store.stamp(),
            "hook": {"spoken": "s", "pattern": pattern, "cover_style": style, "cover_title": cover_title},
            "meta": {"format": "Incident file", "critique": "on"}})

    def test_windsor_row_normalises(self):
        r = E.normalise({"media_id": 1, "media_type": "REELS", "media_caption": "Batch is cheaper? Think again.\n\nmore",
                         "media_reel_skip_rate": 79.1, "media_saved": "10", "timestamp": "2026-12-07T10:10:59+0000"})
        self.assertEqual(r["first_line"], "Batch is cheaper? Think again.")
        self.assertAlmostEqual(r["skip_rate"], 0.791)
        self.assertEqual(r["saves"], 10.0)

    def test_join_scores_and_feeds_memory(self):
        lid_a = "de--m01-t01-x--01"
        lid_b = "de--m02-t01-y--02"
        self._posted(lid_a, "Batch is cheaper? Think again.", "contrarian", "question")
        self._posted(lid_b, "You're still ignoring WLM limits", "costly_mistake", "negative")
        rows = [_row(1, "Batch is cheaper? Think again.", 0.79, 684, 10),
                _row(2, "You&#39;re still ignoring WLM limits", 0.89),
                _row(3, "💬 Comment 'DATA' below for the PDF", 0.95), _row(4, "💬 Comment 'SQL' for it", 0.93),
                _row(5, "How LLMs Output Clean JSON ⚡", 0.89), _row(6, "Polling vs Webhooks ⚡", 0.86),
                _row(7, "Fresh reel", 0.5, days_ago=0), _row(8, "Week 1", None, kind="CAROUSEL_ALBUM")]
        E.save_snapshot(rows, "test")
        res = E.analyse()
        self.assertEqual(res["pipeline"], 2)
        self.assertEqual(res["scored"], 6)  # fresh reel and the carousel are not scored
        hooks = store.read_json(store.STATE / "insights" / "hook_scores.json")
        self.assertEqual(next(iter(hooks["pattern"]["groups"])), "contrarian")
        exp = store.read_json(store.STATE / "insights" / "experiments.json")
        self.assertEqual(exp["arms"]["pattern"]["leader"], "contrarian")
        fmts = store.read_json(store.STATE / "insights" / "format_scores.json")
        self.assertIn("comment_keyword_pdf", fmts["by_format"]["groups"])
        self.assertIn("on", fmts["by_critique"]["groups"])
        self.assertTrue(memory.recall("hook past 3 seconds", ["audience_insight", "hook_result"]))

    def test_shrinkage_pulls_small_groups_to_the_mean(self):
        reels = [{"g": "big", "score": 0.5}] * 10 + [{"g": "lucky", "score": 1.0}]
        out = E.group(reels, "g")["groups"]
        self.assertLess(out["lucky"]["shrunk"], 0.65)
        self.assertEqual(out["lucky"]["mean"], 1.0)

    def _ranked(self):
        mk = lambda p, s, adj: (adj, 0.0, {"pattern": p, "cover": {"style": s}, "spoken": p})
        return [mk("contrarian", "question", 8.0), mk("costly_mistake", "negative", 8.2), mk("story", "warning", 7.0)]

    def test_hook_choice_explores_untried_arms(self):
        store.write_json(store.STATE / "insights" / "experiments.json", {"arms": {
            "pattern": {"arms": {"contrarian": {"reels": 3, "kept": 300, "skipped": 900},
                                 "costly_mistake": {"reels": 3, "kept": 100, "skipped": 1100}}},
            "cover_style": {"arms": {"question": {"reels": 3, "kept": 300, "skipped": 900},
                                     "negative": {"reels": 3, "kept": 100, "skipped": 1100}}}}})
        modes = {}
        for i in range(200):
            pick, ab = E.choose_hook(self._ranked(), f"lesson-{i}")
            modes.setdefault(ab["mode"], []).append(pick[2]["pattern"])
        self.assertTrue(0.2 < len(modes["explore"]) / 200 < 0.4)
        self.assertEqual(set(modes["explore"]), {"story"})  # never tried: explored first
        # exploiting, the arm that keeps more viewers wins despite a lower self-score
        self.assertGreater(modes["exploit"].count("contrarian"), modes["exploit"].count("costly_mistake"))

    def test_hook_choice_is_reproducible(self):
        a = E.choose_hook(self._ranked(), "same-seed")
        b = E.choose_hook(self._ranked(), "same-seed")
        self.assertEqual(a, b)


class WindsorRequestTests(TempState):
    """The daily pull 400'd for a week: select_accounts used the /all-endpoint
    "instagram__<id>" form on the /instagram endpoint, matching no account."""

    def test_fetch_windsor_sends_bare_account_id(self):
        import os
        import urllib.parse
        from unittest import mock

        seen = {}

        def fake_get_json(url, timeout=60):
            seen["url"] = url
            return {"data": [{"media_id": "1", "media_type": "REELS", "media_caption": "Hook",
                              "timestamp": "2026-12-17T10:00:00+0000", "media_views": 10}]}

        with mock.patch.dict(os.environ, {"WINDSOR_API_KEY": "test-key"}), \
                mock.patch.object(E, "_get_json", fake_get_json):
            rows = E.fetch_windsor()
        q = urllib.parse.parse_qs(urllib.parse.urlparse(seen["url"]).query)
        self.assertEqual(q["select_accounts"], ["17841476956181310"])  # bare, no instagram__ prefix
        self.assertEqual(q["date_preset"], ["last_30dT"])
        self.assertIn("media_reel_skip_rate", q["fields"][0].split(","))
        # Instagram Login rejects the whole pull if reposts is requested
        self.assertNotIn("media_reposts", q["fields"][0].split(","))
        self.assertIsNone(rows[0]["reposts"])  # absent field stays tolerant
        self.assertEqual(rows[0]["views"], 10.0)

    def test_http_error_body_is_logged_without_the_key(self):
        import io
        import os
        import urllib.error
        from unittest import mock

        err = urllib.error.HTTPError("https://connectors.windsor.ai/instagram", 400, "Bad Request", None,
                                     io.BytesIO(b'{"error":"account instagram__1 not connected, key test-key"}'))
        with mock.patch.dict(os.environ, {"WINDSOR_API_KEY": "test-key"}), \
                mock.patch.object(E.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as cm:
                E._get_json("https://connectors.windsor.ai/instagram?api_key=test-key")
        self.assertIn("not connected", str(cm.exception))
        self.assertNotIn("test-key", str(cm.exception))
