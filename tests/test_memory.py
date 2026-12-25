"""Shared memory: remember, recall, dedupe, expiry, pending merge."""

from __future__ import annotations

import json
import os
from datetime import timedelta
from unittest import mock

from agents import memory, pipeline, store
from tests.test_agents import TempState


class MemoryTests(TempState):
    def test_remember_and_recall_by_relevance(self):
        memory.remember("qa_lesson", "Flow nodes over 18 characters fail OCR on gradient backgrounds", pending=False)
        memory.remember("audience_insight", "Incident story reels get twice the saves of concept reels", pending=False)
        memory.remember("taught", "Posted 'Idempotent loads' with hook: your pipeline will run twice", pending=False)
        got = memory.recall("OCR on flow scene backgrounds", ["qa_lesson", "audience_insight"])
        self.assertTrue(got)
        self.assertEqual(got[0]["kind"], "qa_lesson")
        self.assertEqual(memory.recall("idempotent loads", ["taught"])[0]["kind"], "taught")

    def test_near_duplicates_refresh_instead_of_growing(self):
        memory.remember("qa_lesson", "Cover label under 30px fails layout", pending=False)
        memory.remember("qa_lesson", "Cover label under 30px fails the layout", pending=False)
        rows = memory.load(["qa_lesson"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["seen"], 2)

    def test_style_rules_always_come_first_and_cap_holds(self):
        memory.remember("style_rule", "Never open with a question twice in a row", pending=False)
        for i in range(20):
            memory.remember("fact", f"Unrelated fact number {i} about kafka partitions and offsets topic{i}", pending=False)
        got = memory.recall("kafka partitions", None, k=5, token_cap=600)
        self.assertEqual(got[0]["kind"], "style_rule")
        self.assertLessEqual(len(got), 5)
        self.assertLessEqual(sum(len(r["text"]) // 4 + 4 for r in got), 600)

    def test_expired_records_are_hidden_and_pruned(self):
        memory.remember("fact", "Old fact about spark 2", pending=False, ttl_days=1)
        with mock.patch.object(store, "now", return_value=store.now() + timedelta(days=3)):
            self.assertEqual(memory.recall("spark", ["fact"]), [])
            self.assertEqual(memory.prune(), 1)

    def test_reel_jobs_write_pending_and_collect_merges(self):
        with mock.patch.dict(os.environ, {"AGENT_REEL_JOB": "1"}):
            memory.remember("qa_lesson", "Terminal scenes with more than 8 lines overflow", agent="video_qa")
        self.assertEqual(memory.stats()["qa_lesson"], 0)
        self.assertTrue(memory.pending_path().exists())
        self.assertEqual(memory.merge_pending(str(memory.pending_path())), 1)
        self.assertEqual(memory.stats()["qa_lesson"], 1)
        self.assertEqual(memory.merge_pending(str(memory.pending_path())), 0)  # idempotent

    def test_text_is_capped_and_kind_is_checked(self):
        rec = memory.make("fact", " ".join(["word"] * 200))
        self.assertEqual(len(rec["text"].split()), memory.cfg()["max_words"])
        with self.assertRaises(ValueError):
            memory.make("gossip", "nope")

    def test_qa_rejection_becomes_a_lesson(self):
        rep = {"approved": False, "checks": [
            {"check": "layout", "ok": False, "skipped": False,
             "detail": [{"kind": "content_overflow", "scene": 2, "text": "A very long headline that did not fit"}]},
            {"check": "scene_sync", "ok": False, "skipped": False, "advisory": True, "detail": "drift"}]}
        plan = {"scenes": [{"type": "cover"}, {"type": "points"}, {"type": "flow"}]}
        notes = pipeline.remember_qa(rep, plan, "Lesson")
        self.assertEqual(len(notes), 1)
        self.assertIn("flow scene", notes[0])
        self.assertEqual(memory.recall("flow scene text", ["qa_lesson"])[0]["agent"], "video_qa")

    def test_recall_never_raises_on_a_torn_file(self):
        p = memory.root() / "fact.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('{"broken": \n' + json.dumps(memory.make("fact", "Delta Lake supports time travel")) + "\n")
        self.assertEqual(len(memory.recall("delta lake time travel", ["fact"])), 1)
