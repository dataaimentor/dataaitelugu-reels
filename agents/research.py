"""Research Agent: fresh, sourced facts for one lesson, before the Scriptwriter.

Runs in the plan job for each claimed lesson, so its cache is committed with the
rest of the state. Queries are built from the lesson itself (no model call).
Keyless sources go first (Wikipedia, arXiv, Hacker News); Tavily is used only
when TAVILY_API_KEY is set. Every result keeps its URL, publisher, date and
licence. One small model call turns the snippets into at most 4 short facts in
its own words, each tied to a source; the Copyright Guard then approves or
drops each source and fact before anything reaches the Scriptwriter.

Text only: it never downloads images or video. A miss is fine: the lesson
ships on its key points alone.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timedelta

from . import budget, copyright_guard, llm, store
from .curriculum import need

DEFAULTS = {"enabled": True, "sources": ["wikipedia", "arxiv", "hackernews", "tavily"], "per_source": 2,
            "max_sources": 6, "max_facts": 4, "cache_days": 14, "day_budget_share": 0.7, "snippet_chars": 700}
UA = {"User-Agent": "dataaitelugu-agents (educational reels; github.com/dataaimentor/dataaitelugu-reels)"}
SYSTEM = ("You are a careful technical researcher. You extract short, accurate facts and always restate them in "
          "your own words. You never copy a sentence from a source.")


def cfg() -> dict:
    return {**DEFAULTS, **store.config().get("research", {})}


def _get(url: str, timeout: int = 20) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(text or ""))).strip()


def queries(lesson: dict) -> list[str]:
    title = re.sub(r"[^\w\s+#.-]", " ", lesson["title"]).strip()
    topic = re.sub(r"[^\w\s+#.-]", " ", lesson.get("topic_title", "")).strip()
    q = [title]
    if topic and topic.lower() not in title.lower():
        q.append(f"{topic} {title.split()[0] if title else ''}".strip())
    return q[:2]


# --- sources ------------------------------------------------------------------

def wikipedia(q: str, n: int) -> list[dict]:
    hits = json.loads(_get("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": q, "srlimit": n, "format": "json"})))["query"]["search"]
    out = []
    for h in hits:
        title = h["title"]
        s = json.loads(_get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"))))
        out.append({"title": title, "url": (s.get("content_urls") or {}).get("desktop", {}).get("page", ""),
                    "publisher": "Wikipedia", "date": s.get("timestamp", "")[:10], "licence": "CC BY-SA 4.0",
                    "text": s.get("extract", "")})
    return out


def arxiv(q: str, n: int) -> list[dict]:
    raw = _get("https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"search_query": f"all:{q}", "max_results": n, "sortBy": "relevance"}))
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ET.fromstring(raw).findall("a:entry", ns):
        out.append({"title": _clean(e.findtext("a:title", "", ns)), "url": e.findtext("a:id", "", ns),
                    "publisher": "arXiv", "date": e.findtext("a:published", "", ns)[:10],
                    "licence": "arXiv abstract (metadata)", "text": _clean(e.findtext("a:summary", "", ns))})
    return out


def hackernews(q: str, n: int) -> list[dict]:
    since = int((store.now() - timedelta(days=365)).timestamp())
    hits = json.loads(_get("https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
        {"query": q, "tags": "story", "numericFilters": f"created_at_i>{since},points>50", "hitsPerPage": n})))["hits"]
    return [{"title": h.get("title", ""), "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
             "publisher": urllib.parse.urlparse(h.get("url") or "https://news.ycombinator.com").netloc.removeprefix("www."),
             "date": h.get("created_at", "")[:10], "licence": "unknown", "text": h.get("title", "")} for h in hits]


def tavily(q: str, n: int) -> list[dict]:
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return []
    req = urllib.request.Request("https://api.tavily.com/search", method="POST",
                                 data=json.dumps({"query": q, "max_results": n, "search_depth": "basic"}).encode(),
                                 headers={**UA, "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.loads(r.read().decode()).get("results", [])
    return [{"title": x.get("title", ""), "url": x.get("url", ""),
             "publisher": urllib.parse.urlparse(x.get("url", "")).netloc.removeprefix("www."),
             "date": (x.get("published_date") or "")[:10], "licence": "unknown", "text": x.get("content", "")} for x in res]


SOURCES = {"wikipedia": wikipedia, "arxiv": arxiv, "hackernews": hackernews, "tavily": tavily}
LIVE = SOURCES  # with a faked model chain (tests, dry runs) live sources are never called


def _cache_path(q: str):
    return store.STATE / "research" / "cache" / (hashlib.sha1(q.lower().encode()).hexdigest()[:16] + ".json")


def search(q: str, log=print) -> list[dict]:
    c = cfg()
    p = _cache_path(q)
    hit = store.read_json(p, {})
    if hit and hit.get("fetched", "") >= (store.now() - timedelta(days=c["cache_days"])).strftime("%Y-%m-%dT"):
        return hit["results"]
    results = []
    for name in c["sources"]:
        try:
            got = SOURCES[name](q, c["per_source"])
        except Exception as exc:  # noqa: BLE001 - one source down never stops research
            log(f"{name} failed for '{q}': {type(exc).__name__}: {str(exc)[:100]}")
            continue
        for r in got:
            r["text"] = _clean(r["text"])[:c["snippet_chars"]]
            r["source"] = name
            if r["url"] and r["text"]:
                results.append(r)
    store.write_json(p, {"query": q, "fetched": store.stamp(), "results": results})
    return results


def _facts_check(n_sources: int, snippets: dict[str, str]):
    def check(d: dict) -> None:
        facts = d.get("facts")
        need(isinstance(facts, list), "facts must be a list")
        good = []
        for f in facts[:cfg()["max_facts"]]:
            if not isinstance(f, dict):
                continue
            sid = str(f.get("source", "")).strip().upper()
            text = str(f.get("text", "")).strip()
            need(sid in snippets, f"fact source must be one of {sorted(snippets)}")
            need(0 < len(text.split()) <= 30, "each fact at most 30 words")
            run = copyright_guard.longest_shared_run(text, snippets[sid])
            need(run < 8, f"fact copies {run} words in a row from {sid}; restate it in your own words")
            good.append({"text": text, "source": sid})
        d["facts"] = good
    return check


def research(lesson: dict, run) -> dict:
    """Search and draft facts for one lesson ({} when skipped). The Copyright Guard approves them next."""
    c = cfg()
    if not c["enabled"]:
        return {}
    if budget.used_today() > budget.cfg()["daily_tokens"] * c["day_budget_share"]:
        run.log("daily token budget low: skipping research (the lesson ships on its key points)")
        run.decide("skipped", "daily token budget low")
        return {}
    if llm._fake is not None and SOURCES is LIVE:
        run.log("offline run: research skipped")
        return {}
    found, seen = [], set()
    for q in queries(lesson):
        for r in search(q, run.log):
            if r["url"] not in seen:
                seen.add(r["url"])
                found.append(r)
    sources = copyright_guard.review_sources(found)[:c["max_sources"]]
    run.decide("sources", {"found": len(found), "approved": len(sources)})
    if not sources:
        run.log("no usable sources found")
        return {"queries": queries(lesson), "sources": [], "facts": []}
    for i, s in enumerate(sources, 1):
        s["id"] = f"S{i}"
    snippets = {s["id"]: s["text"] for s in sources}
    prompt = (f"Lesson: {lesson['title']}\nKey points: {'; '.join(lesson.get('key_points', []))}\n\n"
              "Sources:\n" + "\n".join(f"{s['id']} ({s['publisher']}, {s['date'] or 'n.d.'}): {s['text']}" for s in sources)
              + f"\n\nExtract up to {c['max_facts']} facts that would make this lesson more concrete or current "
              "(a real release, incident, benchmark or definition). Each fact: at most 25 words, in your own words, "
              "tied to exactly one source id. Skip anything not clearly stated in the source. "
              'Return {"facts": [{"text": str, "source": "S1"}]}.')
    try:
        data = llm.ask_json(prompt, _facts_check(len(sources), snippets), system=SYSTEM, temperature=0.2)
    except Exception as exc:  # noqa: BLE001 - research is optional
        run.log(f"fact extraction failed ({type(exc).__name__}); lesson ships without research")
        return {"queries": queries(lesson), "sources": sources, "facts": []}
    run.decide("facts", [f["text"] for f in data["facts"]])
    run.log(f"{len(data['facts'])} facts drafted from {len(sources)} sources; handing them to the Copyright Guard")
    return {"queries": queries(lesson), "sources": sources, "facts": data["facts"]}


def as_prompt(pack: dict) -> str:
    if not pack or not pack.get("facts"):
        return ""
    by = {s["id"]: s for s in pack["sources"]}
    return ("FRESH RESEARCH (approved by the Copyright Guard). Use what helps, in your own words; never copy "
            "wording. Numbers here may be shown on screen. List the ids you used in \"sources\".\n"
            + "\n".join(f"- {f['source']}: {f['text']} ({by[f['source']]['publisher']})" for f in pack["facts"]))


def as_text(pack: dict) -> str:
    return " ".join(f["text"] for f in (pack or {}).get("facts", []))
