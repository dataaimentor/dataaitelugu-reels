"""Shared memory: what one agent learns, the next agent can recall.

Records live as text in memory/<kind>.jsonl, committed like the rest of the
state, so every memory is reviewable in a pull request and easy to undo. The
search index is rebuilt in memory on each call (SQLite FTS5, BM25 ranking);
no API tokens, no hosted database. Optional local embeddings (fastembed,
bge-small) can be switched on in config/pipeline.json -> memory.embeddings
once the store grows past a few hundred records.

Agents get two functions:

  remember(kind, text, ...)          store one short lesson, fact or rule
  recall(query, kinds, k=5)          the k most relevant records, capped at
                                     memory.recall_token_cap tokens in total

Reel jobs run on separate runners in parallel, so a record written during a
reel job goes to out/memory/pending.jsonl first; the collect step merges every
job's pending file into memory/ (merge_pending) and commits it. Records written
by single-runner jobs (publish, engagement) go straight to memory/.

Hygiene: each kind has a time to live; a near-duplicate of an existing record
refreshes that record instead of adding a new one; prune() drops expired rows.
"""

from __future__ import annotations

import glob
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import store

KINDS = {
    # kind:            (default ttl days, who writes it)
    "qa_lesson": (60, "Video QA, Flow Monitor"),
    "audience_insight": (45, "Engagement Analyst"),
    "fact": (30, "Research Agent after Copyright Guard approval"),
    "taught": (3650, "Publisher"),
    "style_rule": (3650, "you, Flow Monitor"),
    "hook_result": (90, "Engagement Analyst"),
}
DEFAULTS = {"recall_k": 5, "recall_token_cap": 600, "max_words": 60, "dedupe_similarity": 0.8,
            "embeddings": False, "embedding_model": "BAAI/bge-small-en-v1.5"}
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "with", "it", "this",
        "that", "be", "as", "at", "by", "from", "your", "you", "its", "was", "were", "not", "no"}


def cfg() -> dict:
    return {**DEFAULTS, **store.config().get("memory", {})}


def root() -> Path:
    return store.ROOT / "memory" if store.STATE == store.ROOT / "state" else store.STATE.parent / "memory"


def pending_path() -> Path:
    return store.OUT / "memory" / "pending.jsonl"


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if w not in STOP]


def similarity(a: str, b: str) -> float:
    wa, wb = set(_words(a)), set(_words(b))
    return len(wa & wb) / max(1, len(wa | wb))


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a torn line never breaks recall
    return out


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(path)


def _today() -> str:
    return store.now().strftime("%Y-%m-%d")


def _live(r: dict, today: str) -> bool:
    return not r.get("expires") or r["expires"] >= today


def load(kinds: list[str] | None = None, include_pending: bool = True) -> list[dict]:
    today = _today()
    rows = []
    for kind in kinds or list(KINDS):
        rows += _read(root() / f"{kind}.jsonl")
    if include_pending:
        rows += [r for r in _read(pending_path()) if not kinds or r.get("kind") in kinds]
    return [r for r in rows if _live(r, today)]


def make(kind: str, text: str, agent: str = "", subject: str = "", source: str = "",
         ttl_days: int | None = None, score: float = 1.0, **extra) -> dict:
    if kind not in KINDS:
        raise ValueError(f"unknown memory kind {kind}; use one of {sorted(KINDS)}")
    words = str(text).split()
    text = " ".join(words[:cfg()["max_words"]]).strip()
    if not text:
        raise ValueError("empty memory")
    ttl = KINDS[kind][0] if ttl_days is None else ttl_days
    rid = hashlib.sha1(f"{kind}:{text.lower()}".encode()).hexdigest()[:12]
    rec = {"id": rid, "kind": kind, "text": text, "agent": agent, "subject": subject, "source": source,
           "created": _today(), "expires": (store.now() + timedelta(days=ttl)).strftime("%Y-%m-%d"),
           "score": round(float(score), 3), "seen": 1}
    rec.update({k: v for k, v in extra.items() if v not in (None, "", [])})
    return rec


def _merge_into(rows: list[dict], rec: dict) -> tuple[list[dict], bool]:
    """Add rec to rows, or refresh a near-duplicate. Returns (rows, added)."""
    thr = cfg()["dedupe_similarity"]
    for r in rows:
        if r.get("kind") == rec["kind"] and (r["id"] == rec["id"] or similarity(r["text"], rec["text"]) >= thr):
            r["seen"] = int(r.get("seen", 1)) + 1
            r["expires"] = max(r.get("expires", ""), rec["expires"])
            r["score"] = max(float(r.get("score", 1)), float(rec.get("score", 1)))
            r["last_seen"] = rec["created"]
            return rows, False
    rows.append(rec)
    return rows, True


def remember(kind: str, text: str, *, agent: str = "", subject: str = "", source: str = "",
             ttl_days: int | None = None, score: float = 1.0, pending: bool | None = None, **extra) -> dict:
    """Store one record. pending=None writes to pending inside a reel job (AGENT_REEL_JOB) else to memory/."""
    import os
    rec = make(kind, text, agent, subject, source, ttl_days, score, **extra)
    if pending is None:
        pending = os.environ.get("AGENT_REEL_JOB") == "1"
    if pending:
        path = pending_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
        return rec
    path = root() / f"{kind}.jsonl"
    rows, _ = _merge_into(_read(path), rec)
    _write(path, rows)
    return rec


def merge_pending(pattern: str) -> int:
    """Fold every reel job's pending records into memory/. Returns how many were new."""
    by_kind: dict[str, list[dict]] = {}
    added = 0
    for f in sorted(glob.glob(pattern)):
        for rec in _read(Path(f)):
            kind = rec.get("kind")
            if kind not in KINDS:
                continue
            if kind not in by_kind:
                by_kind[kind] = _read(root() / f"{kind}.jsonl")
            by_kind[kind], new = _merge_into(by_kind[kind], rec)
            added += new
    for kind, rows in by_kind.items():
        _write(root() / f"{kind}.jsonl", rows)
    return added


def prune() -> int:
    """Drop expired records. Returns how many were removed."""
    today, removed = _today(), 0
    for kind in KINDS:
        path = root() / f"{kind}.jsonl"
        rows = _read(path)
        keep = [r for r in rows if _live(r, today)]
        if len(keep) != len(rows):
            removed += len(rows) - len(keep)
            _write(path, keep)
    return removed


def _fts_rank(query: str, rows: list[dict]) -> list[tuple[float, dict]]:
    terms = sorted(set(_words(query)))
    if not terms or not rows:
        return []
    try:
        db = sqlite3.connect(":memory:")
        db.execute("CREATE VIRTUAL TABLE m USING fts5(text, subject, tokenize='porter')")
        db.executemany("INSERT INTO m(rowid, text, subject) VALUES (?, ?, ?)",
                       [(i, r["text"], r.get("subject", "")) for i, r in enumerate(rows)])
        match = " OR ".join(f'"{t}"' for t in terms)
        hits = db.execute("SELECT rowid, bm25(m) FROM m WHERE m MATCH ? ORDER BY bm25(m) LIMIT 50", (match,)).fetchall()
        db.close()
        return [(-score, rows[i]) for i, score in hits]  # bm25: lower is better
    except sqlite3.OperationalError:  # SQLite built without FTS5: plain word overlap
        q = set(terms)
        scored = [(len(q & set(_words(r["text"] + " " + r.get("subject", "")))) / len(q), r) for r in rows]
        return sorted([s for s in scored if s[0] > 0], key=lambda x: -x[0])


def _embed_rank(query: str, rows: list[dict]) -> list[tuple[float, dict]]:
    try:
        from fastembed import TextEmbedding  # optional dependency
        import numpy as np
    except ImportError:
        return []
    model = TextEmbedding(cfg()["embedding_model"])
    vecs = list(model.embed([query] + [r["text"] for r in rows]))
    q, docs = np.asarray(vecs[0]), np.asarray(vecs[1:])
    sims = docs @ q / (np.linalg.norm(docs, axis=1) * np.linalg.norm(q) + 1e-9)
    return sorted(((float(s), r) for s, r in zip(sims, rows) if s > 0.35), key=lambda x: -x[0])[:50]


def recall(query: str, kinds: list[str] | None = None, k: int | None = None,
           token_cap: int | None = None) -> list[dict]:
    """The most relevant live records for query, within a token cap. Never raises."""
    c = cfg()
    k = k or c["recall_k"]
    token_cap = token_cap or c["recall_token_cap"]
    try:
        rows = load(kinds)
    except Exception:  # noqa: BLE001 - memory must never stop a reel
        return []
    if not rows:
        return []
    ranked: dict[str, float] = {}
    lists = [_fts_rank(query, rows)]
    if c["embeddings"]:
        try:
            lists.append(_embed_rank(query, rows))
        except Exception:  # noqa: BLE001
            pass
    for lst in lists:  # reciprocal rank fusion of keyword and vector results
        for pos, (_, r) in enumerate(lst):
            ranked[r["id"]] = ranked.get(r["id"], 0) + 1 / (60 + pos)
    by_id = {r["id"]: r for r in rows}
    # style rules always apply; add them first when asked for
    picked = [r for r in rows if r["kind"] == "style_rule"] if not kinds or "style_rule" in kinds else []
    for rid, _ in sorted(ranked.items(), key=lambda x: -(x[1] + 0.001 * float(by_id[x[0]].get("score", 1)))):
        if by_id[rid] not in picked:
            picked.append(by_id[rid])
    out, used = [], 0
    for r in picked:
        cost = len(r["text"]) // 4 + 4
        if len(out) >= k or used + cost > token_cap:
            break
        out.append(r)
        used += cost
    return out


def as_prompt(records: list[dict], title: str = "What the team has learned (shared memory)") -> str:
    if not records:
        return ""
    return title + ":\n" + "\n".join(f"- [{r['kind']}] {r['text']}" for r in records)


def stats() -> dict:
    return {kind: len(_read(root() / f"{kind}.jsonl")) for kind in KINDS}


def backfill_taught() -> int:
    """Seed `taught` from reels already posted (state/posted/*.json)."""
    n = 0
    for p in sorted((store.STATE / "posted").glob("*.json")):
        item = store.read_json(p)
        hook = (item.get("hook") or {}).get("spoken", "")
        text = f"Posted '{item.get('title', '')}'" + (f" with hook: {hook}" if hook else "")
        remember("taught", text, agent="publisher", subject=item.get("title", ""), pending=False,
                 lesson_id=item.get("lesson_id"), posted=item.get("posted"))
        n += 1
    return n


def parse_date(s: str) -> datetime | None:
    try:
        return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
