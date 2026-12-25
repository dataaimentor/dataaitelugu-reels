"""Token budget: how many model tokens one lesson, one model request and one day may use.

Free model quotas are counted in tokens per day, so one bad night (a script that
keeps failing validation, a QA loop that keeps rewriting) used to burn the whole
day's allowance. Every model call is charged here:

  per request   a single ask_json() makes at most `max_requests_per_ask` model
                requests across the whole chain, and at most
                `repairs_per_model` repair attempts on one model
  per lesson    once a lesson has used `max_tokens_per_lesson`, further calls
                for it raise BudgetExceeded and the lesson stops for this run
  per day       the Supervisor plans only as many reels as fit into what is left
                of `daily_tokens` (usage is kept in state/token_usage.json)

Provider replies carry exact usage; when one does not, tokens are estimated at
four characters each.
"""

from __future__ import annotations

import json
from datetime import timedelta

from . import store

DEFAULTS = {"max_tokens_per_lesson": 60000, "daily_tokens": 500000, "max_requests_per_ask": 8,
            "repairs_per_model": 1, "keep_days": 14}

_scope: str | None = None


class BudgetExceeded(RuntimeError):
    pass


def cfg() -> dict:
    return {**DEFAULTS, **store.config().get("budget", {})}


def scope(lesson_id: str | None) -> None:
    """Charge the following model calls to this lesson (None: unscoped, e.g. planning)."""
    global _scope
    _scope = lesson_id


def current_scope() -> str | None:
    return _scope


def _ledger_path():
    return store.OUT / "token_ledger.json"


def ledger() -> dict:
    return store.read_json(_ledger_path(), {"total": 0, "lessons": {}})


def spent(lesson_id: str | None = None) -> int:
    led = ledger()
    return led["total"] if lesson_id is None else int(led["lessons"].get(lesson_id, 0))


def estimate(*texts) -> int:
    return sum(len(t if isinstance(t, str) else json.dumps(t)) for t in texts) // 4 + 1


def charge(tokens: int) -> int:
    led = ledger()
    tokens = max(0, int(tokens))
    led["total"] = int(led.get("total", 0)) + tokens
    if _scope:
        led["lessons"][_scope] = int(led["lessons"].get(_scope, 0)) + tokens
    store.write_json(_ledger_path(), led)
    return tokens


def check() -> None:
    """Raise before a model request if the current lesson has used its budget."""
    if not _scope:
        return
    cap = int(cfg()["max_tokens_per_lesson"])
    used = spent(_scope)
    if used >= cap:
        raise BudgetExceeded(f"lesson {_scope} used {used} of its {cap} model tokens; stopping it for this run")


def left_for_lesson(lesson_id: str) -> int:
    return max(0, int(cfg()["max_tokens_per_lesson"]) - spent(lesson_id))


# --- daily usage, kept in state so it survives between workflow runs ---------

def _usage_path():
    return store.STATE / "token_usage.json"


def today() -> str:
    return store.now().strftime("%Y-%m-%d")


def used_today() -> int:
    return int(store.read_json(_usage_path(), {}).get(today(), {}).get("tokens", 0))


def record_day(tokens: int, requests: int = 0) -> dict:
    usage = store.read_json(_usage_path(), {})
    day = usage.setdefault(today(), {"tokens": 0, "requests": 0})
    day["tokens"] = int(day.get("tokens", 0)) + int(tokens)
    day["requests"] = int(day.get("requests", 0)) + int(requests)
    oldest = (store.now() - timedelta(days=int(cfg()["keep_days"]))).strftime("%Y-%m-%d")
    usage = {k: v for k, v in sorted(usage.items()) if k >= oldest}
    store.write_json(_usage_path(), usage)
    return usage


def reels_that_fit(want: int) -> tuple[int, int]:
    """How many of `want` reels fit in what is left of today's token budget."""
    c = cfg()
    left = max(0, int(c["daily_tokens"]) - used_today())
    return min(want, left // max(1, int(c["max_tokens_per_lesson"]))), left


def tokens_in_events(events: list[dict]) -> tuple[int, int]:
    calls = [m for e in events for m in e.get("model_calls", [])]
    return sum(int(m.get("tokens", 0)) for m in calls), len(calls)
