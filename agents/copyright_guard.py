"""Copyright Guard: approves what the Research Agent brings and checks the finished script.

Mostly rules, no model:
  1. sources   official docs, standards bodies, government data, arXiv, Wikipedia and
               permissively licensed code pass; known paywalled or all-rights-reserved
               media is used for facts only, never wording; social video platforms
               are dropped (provenance can't be checked)
  2. overlap   the script (narration, on-screen text, caption) may not share a run of
               `max_shared_words` words with any source, and a code scene may not copy
               more than `max_copied_code_lines` lines from one
  3. credits   every source the script relied on is listed; the Publisher appends a
               short "Sources" block to the caption, within Instagram's 2,200 characters

Crediting a source does not make copying lawful, so the guard's main job is to
prevent copying; credits are courtesy and traceability on top. This is a
practical safeguard, not legal advice.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from engine import scenes as SC

from . import memory, store

DEFAULTS = {"max_shared_words": 15, "max_copied_code_lines": 10, "caption_limit": 2200}
OPEN = ("wikipedia.org", "arxiv.org", "python.org", "apache.org", "postgresql.org", "kubernetes.io", "docs.",
        "developer.", "learn.microsoft.com", "cloud.google.com", "aws.amazon.com", "github.com", "githubusercontent.com",
        ".gov", ".edu", "w3.org", "ietf.org", "rfc-editor.org", "mozilla.org", "readthedocs.io", "pytorch.org",
        "huggingface.co", "databricks.com", "snowflake.com", "dbt.com", "getdbt.com", "confluent.io")
FACTS_ONLY = ("nytimes.com", "wsj.com", "ft.com", "bloomberg.com", "economist.com", "theinformation.com",
              "medium.com", "substack.com", "oreilly.com", "gartner.com", "statista.com")
DROP = ("youtube.com", "youtu.be", "tiktok.com", "instagram.com", "facebook.com", "x.com", "twitter.com", "reddit.com")


def cfg() -> dict:
    return {**DEFAULTS, **store.config().get("copyright", {})}


def _domain(url: str) -> str:
    return urlparse(url or "").netloc.lower().removeprefix("www.")


def verdict(source: dict) -> str:
    """'open' (facts + short quotes with credit), 'facts_only' (never wording) or 'drop'."""
    d = _domain(source.get("url", ""))
    if not d or any(d == x or d.endswith("." + x) for x in DROP):
        return "drop"
    if any(x in d for x in FACTS_ONLY):
        return "facts_only"
    if any(x in d for x in OPEN):
        return "open"
    return "facts_only"


def review_sources(found: list[dict]) -> list[dict]:
    out = []
    for s in found:
        v = verdict(s)
        if v != "drop":
            out.append({**s, "use": v})
    return sorted(out, key=lambda s: s["use"] != "open")  # open sources first


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(text).lower())


def longest_shared_run(a: str, b: str) -> int:
    """Length of the longest run of consecutive words that a and b share."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0
    best, prev = 0, [0] * (len(wb) + 1)
    for x in wa:
        cur = [0] * (len(wb) + 1)
        for j, y in enumerate(wb, 1):
            if x == y:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def approve_pack(pack: dict, subject: str = "") -> dict:
    """Keep facts whose source passed and that are not copied; remember the approved ones."""
    by = {s["id"]: s for s in pack.get("sources", [])}
    facts = []
    for f in pack.get("facts", []):
        s = by.get(f["source"])
        if not s or longest_shared_run(f["text"], s["text"]) >= 8:
            continue
        facts.append(f)
        try:
            memory.remember("fact", f["text"], agent="copyright_guard", subject=subject, source=s["url"],
                            pending=None, publisher=s["publisher"], licence=s.get("licence"))
        except Exception:  # noqa: BLE001
            pass
    used = {f["source"] for f in facts}
    return {**pack, "facts": facts, "sources": [s for s in pack.get("sources", []) if s["id"] in used]}


def script_text(script: dict) -> str:
    parts = []
    for s in script.get("scenes", []):
        parts.append(s.get("narration", ""))
        if s.get("type") not in ("code", "terminal"):
            parts += SC.on_screen_text(s)
    parts.append(script.get("caption", ""))
    return " ".join(str(p) for p in parts)


def check_script(script: dict, pack: dict) -> None:
    """Raise ValueError if the script copies wording or code from any source."""
    if not pack or not pack.get("sources"):
        return
    c = cfg()
    text = script_text(script)
    for s in pack["sources"]:
        run = longest_shared_run(text, s["text"])
        if run >= c["max_shared_words"]:
            raise ValueError(f"Copyright Guard: {run} words in a row copied from {s['publisher']} ({s['id']}); "
                             "say it in your own words")
        src_lines = {ln.strip() for ln in s["text"].splitlines() if len(ln.strip()) > 8}
        for sc in script.get("scenes", []):
            if sc.get("type") == "code":
                same = sum(ln.strip() in src_lines for ln in sc.get("content", {}).get("lines", []))
                if same > c["max_copied_code_lines"]:
                    raise ValueError(f"Copyright Guard: code copied from {s['publisher']}; write your own example")


def credits(script: dict, pack: dict) -> list[dict]:
    """Sources the script relied on: the ids it listed, plus any whose fact it clearly used."""
    if not pack or not pack.get("sources"):
        return []
    listed = {str(x).upper() for x in script.get("sources") or []}
    text = set(_words(script_text(script)))
    used = set(listed)
    for f in pack.get("facts", []):
        content = {w for w in _words(f["text"]) if len(w) > 3}
        if content and len(content & text) / len(content) >= 0.5:
            used.add(f["source"])
    return [{"title": s["title"], "publisher": s["publisher"], "url": s["url"], "licence": s.get("licence", "")}
            for s in pack["sources"] if s["id"] in used]


def caption_with_credits(caption: str, creds: list[dict]) -> str:
    if not creds:
        return caption
    block = "Sources: " + "; ".join(
        f"{c['publisher']}" + (f" ({c['licence']})" if c.get("licence", "").startswith("CC") else "")
        + f" {c['url']}" for c in creds)
    limit = cfg()["caption_limit"]
    out = caption.rstrip() + "\n\n" + block
    if len(out) > limit:  # keep the caption, shorten the credits to publishers only
        out = caption.rstrip() + "\n\nSources: " + ", ".join(dict.fromkeys(c["publisher"] for c in creds))
    return out[:limit]
