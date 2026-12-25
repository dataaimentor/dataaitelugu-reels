"""Flow Monitor: failed, skipped, junk and provider problems; issue lifecycle; digest."""

from __future__ import annotations

from agents import flow_monitor as F
from tests.test_agents import TempState


def ev(agent, subject="L1", status="ok", decisions=None, calls=None, error=None):
    return {"agent": agent, "subject": subject, "status": status, "decisions": decisions or {},
            "model_calls": calls or [], **({"error": error} if error else {})}


def full_lesson(subject="L1", qa_checks=None, made=2):
    return [ev("hook_specialist", subject, decisions={"ab_test": {"mode": "explore"}}),
            ev("scriptwriter", subject, calls=[{"provider": "groq", "model": "m", "ok": True, "tokens": 900}]),
            ev("art_director", subject, decisions={"illustrations": {"made": made, "planned": 2}, "design_plate": {}}),
            ev("video_producer", subject),
            ev("video_qa", subject, decisions={"qa": {"checks": qa_checks or [{"check": "layout", "ok": True, "skipped": False}]}})]


class FlowMonitorTests(TempState):
    def keys(self, rep):
        return {p["key"] for p in rep["problems"]}

    def test_clean_run_has_no_problems(self):
        rep = F.analyse(full_lesson(), ["a"], {"a": {"title": "L1", "approved": True}})
        self.assertEqual(rep["problems"], [])
        self.assertEqual(rep["stats"]["tokens_per_approved"], 900)

    def test_skipped_vision_and_zero_illustrations_are_raised(self):
        checks = [{"check": "vision_review", "ok": True, "skipped": True}, {"check": "ocr_readability", "ok": False, "skipped": False}]
        rep = F.analyse(full_lesson(qa_checks=checks, made=0), ["a"], {"a": {"title": "L1", "approved": False}})
        self.assertTrue({"qa_skipped:vision_review", "junk:no_illustrations", "qa_rejects:ocr_readability",
                         "none:approved"} <= self.keys(rep))

    def test_missing_stage_without_failure_is_skipped_but_after_failure_is_not(self):
        evs = [e for e in full_lesson() if e["agent"] != "art_director"]
        self.assertIn("skipped:art_director", self.keys(F.analyse(evs, ["a"], {"a": {"title": "L1"}})))
        evs = [e if e["agent"] != "scriptwriter" else ev("scriptwriter", status="failed", error="LLMError: quota 123")
               for e in full_lesson() if e["agent"] not in ("art_director", "video_producer", "video_qa")]
        rep = F.analyse(evs, ["a"], {"a": {"title": "L1"}})
        self.assertIn("failed:scriptwriter", self.keys(rep))
        self.assertFalse(any(k.startswith("skipped:") for k in self.keys(rep)))

    def test_failing_provider_names_retired_models(self):
        calls = [{"provider": "nvidia", "model": "deepseek-v4.1-flash", "ok": False, "error": "HTTP 410: end of life"}] * 6
        evs = full_lesson() + [ev("scriptwriter", "L2", calls=calls)]
        rep = F.analyse(evs, ["a"], {"a": {"title": "L1", "approved": True}})
        p = next(p for p in rep["problems"] if p["key"] == "provider:nvidia")
        self.assertEqual(p["retired"], ["deepseek-v4.1-flash"])

    def test_problem_lifecycle_and_issue_actions(self):
        bad = F.analyse(full_lesson(made=0), ["a"], {"a": {"title": "L1", "approved": True}})
        state = F.update_state(bad)
        self.assertEqual(state["junk:no_illustrations"]["status"], "open")
        self.assertEqual(F.sync_issues(state, dry_run=True), ["open junk:no_illustrations"])
        good = F.analyse(full_lesson(), ["a"], {"a": {"title": "L1", "approved": True}})
        for _ in range(3):
            state = F.update_state(good)
        self.assertEqual(state["junk:no_illustrations"]["status"], "resolved")

    def test_digest_suggests_removing_retired_models(self):
        calls = [{"provider": "nvidia", "model": "old-model", "ok": False, "error": "HTTP 404 gone"}] * 6
        F.update_state(F.analyse(full_lesson() + [ev("scriptwriter", "L2", calls=calls)], ["a"],
                                 {"a": {"title": "L1", "approved": True}}))
        text = F.digest()
        self.assertIn("old-model", text)
        self.assertIn("approved: 1", text)
