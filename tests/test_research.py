"""Research Agent + Copyright Guard: sources, paraphrase, overlap block, credits in the caption."""

from __future__ import annotations

from unittest import mock

from agents import copyright_guard as G
from agents import memory, research, scriptwriter
from tests import fakes
from tests.test_agents import TempState
from tests.test_critique import LESSON, POS, _Run

KAFKA = ("Apache Kafka is a distributed event store and stream-processing platform. It is an open-source system "
         "developed by the Apache Software Foundation written in Java and Scala.")


def _sources(q, n):
    return [{"title": "Apache Kafka", "url": "https://en.wikipedia.org/wiki/Apache_Kafka", "publisher": "Wikipedia",
             "date": "2026-11-01", "licence": "CC BY-SA 4.0", "text": KAFKA}]


def _tiktok(q, n):
    return [{"title": "x", "url": "https://www.tiktok.com/@a/video/1", "publisher": "tiktok", "date": "",
             "licence": "unknown", "text": "Kafka is fast"}]


class ResearchTests(TempState):
    def test_source_verdicts(self):
        self.assertEqual(G.verdict({"url": "https://en.wikipedia.org/wiki/X"}), "open")
        self.assertEqual(G.verdict({"url": "https://www.nytimes.com/a"}), "facts_only")
        self.assertEqual(G.verdict({"url": "https://youtube.com/watch?v=1"}), "drop")
        self.assertEqual(G.verdict({"url": "https://someblog.dev/post"}), "facts_only")

    def test_longest_shared_run(self):
        self.assertEqual(G.longest_shared_run("a b c d e", "x b c d y"), 3)
        self.assertGreaterEqual(G.longest_shared_run(KAFKA, KAFKA), 25)

    def test_research_drafts_facts_and_guard_approves(self):
        cfg = {**research.cfg(), "sources": ["wikipedia", "tiktok"]}
        with mock.patch.object(research, "SOURCES", {"wikipedia": _sources, "tiktok": _tiktok}), \
                mock.patch.object(research, "cfg", return_value=cfg), \
                mock.patch("agents.events.current", return_value={"agent": "research_agent", "model_calls": []}):
            pack = research.research(LESSON, _Run())
        self.assertEqual([s["publisher"] for s in pack["sources"]], ["Wikipedia"])  # tiktok dropped
        pack = G.approve_pack(pack, "Kafka")
        self.assertEqual(len(pack["facts"]), 1)
        self.assertTrue(memory.recall("kafka partitions log", ["fact"]))
        # cached: a second run makes no request
        with mock.patch.object(research, "SOURCES", {"wikipedia": lambda q, n: self.fail("cache miss")}), \
                mock.patch.object(research, "cfg", return_value=cfg), \
                mock.patch("agents.events.current", return_value={"agent": "research_agent", "model_calls": []}):
            self.assertTrue(research.research(LESSON, _Run())["sources"])

    def test_copied_fact_is_rejected(self):
        chk = research._facts_check(1, {"S1": KAFKA})
        with self.assertRaises(ValueError):
            chk({"facts": [{"text": "Apache Kafka is a distributed event store and stream-processing platform.", "source": "S1"}]})
        with self.assertRaises(ValueError):
            chk({"facts": [{"text": "Kafka stores events.", "source": "S9"}]})

    def test_script_copying_a_source_is_blocked(self):
        pack = {"sources": [{"id": "S1", "publisher": "Wikipedia", "text": KAFKA}], "facts": []}
        script = fakes.script()
        G.check_script(script, pack)  # original wording passes
        script["scenes"][1]["narration"] = KAFKA[:150]
        with self.assertRaises(ValueError):
            G.check_script(script, pack)

    def test_credits_go_into_the_caption_within_limit(self):
        pack = {"sources": [{"id": "S1", "title": "Apache Kafka", "publisher": "Wikipedia", "licence": "CC BY-SA 4.0",
                             "url": "https://en.wikipedia.org/wiki/Apache_Kafka", "text": KAFKA}],
                "facts": [{"text": "Kafka keeps records in an append-only partitioned log.", "source": "S1"}]}
        script = {**fakes.script(), "sources": ["S1"]}
        creds = G.credits(script, pack)
        self.assertEqual(len(creds), 1)
        cap = G.caption_with_credits("x" * 2150, creds)
        self.assertLessEqual(len(cap), 2200)
        self.assertIn("Sources: Wikipedia", cap)
        self.assertEqual(G.credits(fakes.script(), pack), [])  # not used, not credited

    def test_scriptwriter_gets_research_and_may_use_its_numbers(self):
        prompts = []
        real = fakes.fake
        fakes_script = fakes.script()
        fakes_script["scenes"][1]["content"]["items"][0] = "Retries in 72% of jobs"
        llm_fake = lambda a, p, k: (prompts.append(p), fakes_script if a == "scriptwriter" else real(a, p, k))[1]
        from agents import llm
        llm.set_fake(llm_fake)
        pack = {"sources": [{"id": "S1", "publisher": "Wikipedia", "text": "unrelated text"}],
                "facts": [{"text": "A survey found retries in 72% of jobs.", "source": "S1"}]}
        lesson = {**LESSON, "id": "l-off", "research_text": research.as_text(pack)}
        with mock.patch("agents.editor.arm", return_value="off"), \
                mock.patch("agents.events.current", return_value={"agent": "scriptwriter", "model_calls": []}):
            scriptwriter.write(lesson, POS, "Course", _Run(), pack=pack)
        self.assertIn("FRESH RESEARCH", prompts[0])

    def test_offline_runs_never_touch_the_network(self):
        self.assertEqual(research.research(LESSON, _Run()), {})
