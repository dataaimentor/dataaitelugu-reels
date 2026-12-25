"""Editor critique round: A/B arm, budget switch-off, one revision, meta carried to the result."""

from __future__ import annotations

from unittest import mock

from agents import budget, editor, llm, scriptwriter
from tests import fakes
from tests.test_agents import TempState


class _Run:
    def __init__(self):
        self.d, self.logs = {}, []

    def decide(self, k, v):
        self.d[k] = v

    def log(self, m):
        self.logs.append(m)


LESSON = {"id": "x", "title": "Idempotent loads", "kind": "code_walkthrough", "module_title": "M", "topic_title": "T",
          "subtopic_title": "S", "key_points": ["Use a merge key", "Track a watermark"], "angle": "Reruns must not duplicate data.",
          "code_hint": "python upsert with a merge key"}
POS = {"number": 1, "prev": None, "next": "watermarks"}


def _lesson_in(arm_value):
    for i in range(100):
        if editor.arm(f"l{i}") == arm_value:
            return {**LESSON, "id": f"l{i}"}


class CritiqueTests(TempState):
    def test_arms_split_about_half_and_are_stable(self):
        on = sum(editor.arm(f"lesson-{i}") == "on" for i in range(1000))
        self.assertTrue(400 < on < 600)
        self.assertEqual(editor.arm("lesson-7"), editor.arm("lesson-7"))

    def test_on_arm_critiques_once_and_revises(self):
        kinds = []
        real = fakes.fake
        llm.set_fake(lambda a, p, k: (kinds.append(k), real(a, p, k))[1])
        run = _Run()
        with mock.patch("agents.events.current", return_value={"agent": "scriptwriter", "model_calls": []}):
            data = scriptwriter.write(_lesson_in("on"), POS, "Course", run)
        self.assertEqual(kinds, ["text", "critic", "text"])
        self.assertEqual(data["meta"]["critique"], "on")
        self.assertEqual(data["meta"]["critique_points"], 1)

    def test_off_arm_and_qa_revisions_skip_the_editor(self):
        kinds = []
        real = fakes.fake
        llm.set_fake(lambda a, p, k: (kinds.append(k), real(a, p, k))[1])
        with mock.patch("agents.events.current", return_value={"agent": "scriptwriter", "model_calls": []}):
            off = scriptwriter.write(_lesson_in("off"), POS, "Course", _Run())
            scriptwriter.write(_lesson_in("on"), POS, "Course", _Run(), feedback="layout: overflow")
        self.assertEqual(kinds, ["text", "text"])
        self.assertEqual(off["meta"]["critique"], "off")

    def test_low_budget_switches_critique_off(self):
        with mock.patch.object(budget, "left_for_lesson", return_value=5000), \
                mock.patch("agents.events.current", return_value={"agent": "scriptwriter", "model_calls": []}):
            data = scriptwriter.write(_lesson_in("on"), POS, "Course", _Run())
        self.assertEqual(data["meta"]["critique"], "skipped")
        self.assertIn("budget", data["meta"]["critique_reason"])

    def test_bad_verdict_is_rejected(self):
        with self.assertRaises(ValueError):
            editor.check({"verdict": "maybe", "points": []})
        with self.assertRaises(ValueError):
            editor.check({"verdict": "revise", "points": []})
        d = {"verdict": "Ship", "points": []}
        editor.check(d)
        self.assertEqual(d["verdict"], "ship")
