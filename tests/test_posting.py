"""Every approved reel must reach Instagram: caption CTA, stranded reels, IG read-back, posting audit."""

from __future__ import annotations

import subprocess
from datetime import timedelta
from unittest import mock

from agents import engagement as E
from agents import flow_monitor as F
from agents import lead_magnet, publisher, store
from tests.test_agents import TempState


def _cp(out="", rc=0):
    return subprocess.CompletedProcess([], rc, out, "")


class PostingTests(TempState):
    def _posted(self, lid, title, hours_ago):
        store.write_json(store.STATE / "posted" / f"{lid}.json", {
            "lesson_id": lid, "title": title, "tag": f"reel-{lid}",
            "posted": (store.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "hook": {"cover_title": title}})

    def test_buffered_caption_gets_cta_at_publish(self):
        # Lesson buffered before the comment-to-DM CTA existed (pre-PR #62).
        dest = self.tmp / "publish"
        dest.mkdir()
        (dest / "caption.txt").write_text(
            "5× fewer copies with ELT\n\nSwitching to ELT means raw data lands first.\n\n"
            "How do you handle schema drift?\n\n#etl #elt #dataengineering")
        item = {"lesson_id": "data-engineering--m01-t02-data-lifecycle--07",
                "title": "ETL vs ELT Paradigm Shift", "domain": "data-engineering"}
        with mock.patch.object(store, "ROOT", self.tmp):
            out = publisher.ensure_caption_cta(dest, item)
            # Lesson 20 gets its specific keyword, not the generic ROADMAP.
            self.assertEqual(
                out.splitlines()[0],
                "📘 Comment ETL cheyyandi, free 30-page "
                "ETL vs ELT Paradigm Shift Guide PDF DM lo pampistha.")
            self.assertEqual((dest / "caption.txt").read_text(), out)
            # Its per-reel PDF was generated for docs/ (Pages -> DM poller).
            pdf = self.tmp / "docs" / "reel-etl.pdf"
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF-"))
            # Idempotent: a second publish pass adds no second ask.
            self.assertEqual(publisher.ensure_caption_cta(dest, item), out)
        self.assertEqual(out.count("Comment ETL"), 1)

    def test_caption_with_cta_moved_to_first_line_at_publish(self):
        dest = self.tmp / "publish"
        dest.mkdir()
        caption = ("Hook\n\n📘 Comment SPARK and I'll DM you the free 20-page "
                   "Apache Spark and PySpark PDF.\n\n#spark #data")
        (dest / "caption.txt").write_text(caption)
        item = {"lesson_id": "x--01", "title": "Delta Lake on S3 with PySpark",
                "domain": "data-engineering"}
        with mock.patch.object(store, "ROOT", self.tmp):
            out = publisher.ensure_caption_cta(dest, item)
            # A generic SPARK ask is replaced by the lesson-specific keyword.
            self.assertTrue(out.splitlines()[0].startswith("📘 Comment DELTA "))
            self.assertEqual(out.count("Comment "), 1)
            self.assertNotIn("Comment SPARK", out)
            self.assertEqual(publisher.ensure_caption_cta(dest, item), out)

    def test_publish_pdf_failure_falls_back_to_catalog_not_missing_pdf(self):
        dest = self.tmp / "publish"
        dest.mkdir()
        (dest / "caption.txt").write_text("Hook\n\nBody\n\n#etl")
        item = {"lesson_id": "data-engineering--m01-t02-data-lifecycle--07",
                "title": "ETL vs ELT Paradigm Shift", "domain": "data-engineering"}
        with mock.patch.object(store, "ROOT", self.tmp), \
                mock.patch.object(lead_magnet, "ensure_reel_pdf",
                                  side_effect=OSError("disk full")):
            out = publisher.ensure_caption_cta(dest, item)
        # Caption promises only the generic catalog PDF that exists, and the
        # specific keyword was not registered as if its PDF were live.
        self.assertTrue(out.splitlines()[0].startswith("📘 Comment ROADMAP "))
        self.assertNotIn("Comment ETL", out)
        self.assertEqual(lead_magnet.load_registry(store.STATE), {})

    def test_dry_run_validates_caption_and_pdf_without_writing(self):
        dest = self.tmp / "publish"
        dest.mkdir()
        original = "Manual DAGs vs Dynamic mapping\n\nStatic DAGs fail.\n\n#airflow"
        (dest / "caption.txt").write_text(original)
        item = {"lesson_id": "data-engineering--m01-t02-data-lifecycle--11",
                "title": "Dynamic Task Mapping for Per-Customer Pipelines",
                "domain": "data-engineering",
                "hook": {"spoken": "Dynamic mapping saves manual DAG edits."}}
        with mock.patch.object(store, "ROOT", self.tmp):
            out = publisher.ensure_caption_cta(dest, item, validate_only=True)
        self.assertTrue(out.splitlines()[0].startswith("📘 Comment DYNAMIC "))
        self.assertIn("30-page", out.splitlines()[0])
        # Nothing written: caption, registry and docs/ untouched.
        self.assertEqual((dest / "caption.txt").read_text(), original)
        self.assertEqual(lead_magnet.load_registry(store.STATE), {})
        self.assertFalse((self.tmp / "docs").exists())
        # And publish(dry_run=True) routes through this validation.
        src = (store.ROOT / "agents" / "publisher.py").read_text() \
            if (store.ROOT / "agents" / "publisher.py").exists() else ""
        if src:
            self.assertIn("ensure_caption_cta(dest, item, validate_only=True)", src)

    def test_instagram_read_back_confirms_or_flags(self):
        self._posted("a", "Batch is cheaper? Think again.", 30)
        self._posted("b", "Never made it", 30)
        self._posted("c", "Too recent", 2)
        E.save_snapshot([{"id": "9", "ts": "", "type": "REELS", "first_line": "Batch is cheaper? Think again."}], "t")
        out = E.confirm_posts()
        self.assertEqual((out["confirmed"], out["missing"], out["waiting"]), (["a"], ["b"], ["c"]))
        self.assertEqual(store.read_json(store.STATE / "posted" / "a.json")["ig_media_id"], "9")
        keys = {p["key"] for p in F.posting_problems()}
        self.assertEqual(keys, {"unposted:b"})

    def test_stranded_and_expiring_reels_are_raised_and_close_when_fixed(self):
        item = {"lesson_id": "s", "title": "Stuck", "created": store.stamp()}
        store.write_json(store.STATE / "ready" / "s.json", item)
        publisher.strand(item, "artifact unavailable")
        old = {"lesson_id": "o", "title": "Old", "created": (store.now() - timedelta(days=29)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        store.write_json(store.STATE / "ready" / "o.json", old)
        res = F.posting_audit(issues=False)
        self.assertEqual(res["problems"], ["expiring:o", "stranded:s"])
        (store.STATE / "stranded" / "s.json").unlink()
        (store.STATE / "ready" / "o.json").unlink()
        F.posting_audit(issues=False)
        state = store.read_json(F.flow_dir() / "posting.json")
        self.assertTrue(all(v["status"] == "resolved" for v in state.values()))
