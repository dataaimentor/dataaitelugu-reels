"""Agent registry and the event log every agent writes while it works.

Each agent run appends one record to out/events.jsonl. The collect step folds
those records into state/agents/index.json, which the dashboard reads.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from contextlib import contextmanager

from . import store

REGISTRY = [
    {"id": "supervisor", "name": "Supervisor", "color": "#2f5bea",
     "role": "Pre-flight checks, budgets, hand-offs and the end-of-run audit"},
    {"id": "curriculum_architect", "name": "Curriculum Architect", "color": "#e0413a",
     "role": "Picks the domain of the month and designs its full course"},
    {"id": "topic_scout", "name": "Topic Scout", "color": "#8fbf1f",
     "role": "Keeps the lesson backlog full so the loop never ends"},
    {"id": "lesson_planner", "name": "Lesson Planner", "color": "#5a3de6",
     "role": "Breaks a topic into subtopics and reel-sized lessons with code, projects and incidents"},
    {"id": "content_strategist", "name": "Content Strategist", "color": "#b8860b",
     "role": "Picks each reel's content pillar for follower growth and agency credibility; plans news, business and trend reels"},
    {"id": "trend_scout", "name": "Trend Scout", "color": "#00897b",
     "role": "Watches fast-growing accounts and finds topics that beat their usual reach, as ideas only"},
    {"id": "research_agent", "name": "Research Agent", "color": "#3b8bd9",
     "role": "Finds fresh, sourced facts for each lesson (Wikipedia, arXiv, Hacker News, Tavily)"},
    {"id": "copyright_guard", "name": "Copyright Guard", "color": "#7a5c3e",
     "role": "Approves sources, blocks copied wording or code, writes the caption credits"},
    {"id": "scriptwriter", "name": "Scriptwriter", "color": "#d62f8a",
     "role": "Writes the narration and on-screen text for one lesson"},
    {"id": "hook_specialist", "name": "Hook Specialist", "color": "#f08a24",
     "role": "Writes and scores opening hooks for the first three seconds"},
    {"id": "art_director", "name": "Art Director", "color": "#1fa3a3",
     "role": "Writes the visual brief: layout, palette, type, motion, scene plan"},
    {"id": "video_producer", "name": "Video Producer", "color": "#9b4dff",
     "role": "Renders scenes, Kokoro voice-over and the final MP4"},
    {"id": "video_qa", "name": "Video QA", "color": "#c2185b",
     "role": "Frame-by-frame review of text, logo, audio and sync; approves or sends back"},
    {"id": "engagement_analyst", "name": "Engagement Analyst", "color": "#0f9d58",
     "role": "Scores reels from Instagram results and runs the hook A/B test"},
    {"id": "flow_monitor", "name": "Flow Monitor", "color": "#d93025",
     "role": "Watches every stage; raises failed, skipped or empty steps as one issue each"},
    {"id": "publisher", "name": "Publisher", "color": "#5c6b8a",
     "role": "Posts the next approved reel to Instagram through Meta's Graph API"},
]
IDS = {a["id"] for a in REGISTRY}

_current: dict | None = None


def current() -> dict | None:
    return _current


def _emit(record: dict) -> None:
    store.OUT.mkdir(parents=True, exist_ok=True)
    with (store.OUT / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


class AgentRun:
    def __init__(self, agent_id: str, subject: str = ""):
        if agent_id not in IDS:
            raise ValueError(f"unknown agent {agent_id}")
        self.rec = {"agent": agent_id, "subject": subject, "run_id": store.run_id(),
                    "started": store.stamp(), "status": "running", "log": [],
                    "decisions": {}, "outputs": [], "model_calls": []}
        self._t0 = time.time()

    def log(self, msg: str) -> None:
        line = str(msg)[:400]
        self.rec["log"].append(line)
        print(f"[{self.rec['agent']}] {line}", flush=True)

    def decide(self, key: str, value) -> None:
        self.rec["decisions"][key] = value

    def output(self, path) -> None:
        self.rec["outputs"].append(str(path))

    def model_call(self, provider: str, model: str, ok: bool, seconds: float) -> None:
        self.rec["model_calls"].append({"provider": provider, "model": model, "ok": ok, "sec": round(seconds, 2)})


@contextmanager
def agent(agent_id: str, subject: str = ""):
    global _current
    run = AgentRun(agent_id, subject)
    _current = run.rec
    gh = os.environ.get("GITHUB_ACTIONS") == "true"
    if gh:
        print(f"::group::{agent_id} {subject}", flush=True)
    try:
        yield run
        run.rec["status"] = "ok"
    except Exception as exc:
        run.rec["status"] = "failed"
        run.rec["error"] = f"{type(exc).__name__}: {exc}"[:600]
        traceback.print_exc(file=sys.stderr)
        raise
    finally:
        run.rec["finished"] = store.stamp()
        run.rec["seconds"] = round(time.time() - run._t0, 2)
        _emit(run.rec)
        _current = None
        if gh:
            print("::endgroup::", flush=True)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                icon = {"ok": "✅", "failed": "❌"}.get(run.rec["status"], "•")
                fh.write(f"| {icon} | {agent_id} | {subject[:60]} | {run.rec['seconds']}s | "
                         f"{'; '.join(run.rec['log'][-2:])[:160]} |\n")


def read_events(path=None) -> list[dict]:
    p = path or (store.OUT / "events.jsonl")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]
