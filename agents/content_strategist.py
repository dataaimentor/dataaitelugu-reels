"""Content Strategist: what each reel is about, aimed at the channel's goal.

The goal: grow Telugu-region followers who trust us, so they come to the AI
agency when it starts delivering. No fixed schedule, no fixed topic list. Every
reel belongs to one pillar, and the planner keeps the mix close to the weights
in config "pillars" (follower growth first, business credibility second):

  concept_everyday  a Data & AI term with a real day-to-day use (the curriculum queue,
                    inside the Day N/100 challenge or a Tinglish explainer)
  local_business    how one local Telugu business (kirana, clinic, coaching centre...)
                    can use AI for one real problem, with one soft line that we build
                    AI solutions and products for businesses. No prices, no client
                    claims, no results we cannot show.
  ai_news           a viral Data & AI story in Telugu: funny hook, meme-style stickers
                    and sounds (self-made), facts from the source, and one
                    discussion-starting take framed as an opinion or question
  trend_remake      startup/business lessons and everyday tech/AI-tool stories in
                    simple story form, plus topics working on fast-growing accounts
                    (Trend Scout) remade as our own original reel. Never their
                    words, footage, audio or caption, and never their name.
                    Content may go beyond Data & AI: the account's main job is
                    building Telugu audience trust for our AI agency/startup.

Pillar lessons have the same shape as curriculum lessons (title, key_points,
kind, angle...) so every later agent works unchanged; they live in
state/pillars/backlog.json until used and state/pillars/history.json after.
"""

from __future__ import annotations

import re
from datetime import timedelta

from . import llm, research, store, trend_scout
from .curriculum import need

PILLARS = ("concept_everyday", "local_business", "ai_news", "trend_remake")
LABELS = {"concept_everyday": "Everyday Data & AI", "local_business": "AI for Local Business",
          "ai_news": "AI News in Telugu", "trend_remake": "Startup & Tech Stories"}
DEFAULT = {
    "weights": {"concept_everyday": 0.35, "local_business": 0.35, "ai_news": 0.15, "trend_remake": 0.15},
    "recent_window": 20,
    "news_days": 4, "news_min_points": 100,
    "news_queries": ["AI", "LLM", "OpenAI", "Gemini", "Claude", "AI agent", "data engineering", "India AI"],
    "businesses": ["kirana store", "pharmacy", "dental clinic", "coaching centre", "tiffin centre", "textile shop",
                   "real estate agent", "mobile repair shop", "hospital front desk", "school office",
                   "beauty parlour", "travel agency", "auto spare parts shop", "jewellery shop", "CA office",
                   "gym", "hotel and restaurant", "farm produce trader", "event planner", "photo studio"],
}
# Any reel: never pitch the agency with claims we cannot show.
AGENCY_PITCH = re.compile(r"(\b(our|maa|mana|ma)\s+(price|prices|charges|fees|package|clients)\b|\bguarantee[ds]?\b|"
                          r"\bbest agency\b|\bnumber one agency\b|\bhappy clients\b|\btestimonials?\b)", re.I)
KINDS = ("concept", "client_scenario")   # client_scenario reels need a problem/cause/fix scene: a business story
HARD_SELL = re.compile(r"(₹|\brs\.?\s*\d|\brupees\b|\b(our|maa|mana|ma)\s+(price|prices|charges|fees|package)\b|"
                       r"\bstarting (at|from)\b|\bdiscount\b|\boffer ends\b|\blimited time\b|\bguarantee[ds]?\b|"
                       r"\bbest agency\b|\bnumber one agency\b|\bhappy clients\b|\b(our|maa|mana)\s+clients\b|"
                       r"\btestimonials?\b|\bbook now\b|\bcall now\b)", re.I)

NOTES = {
    "concept_everyday": ("Pillar: everyday Data & AI / tech story. Tell it as a tiny story with our cast "
                         "(Raju, Amma, shopkeeper, friend, teacher) in one setting: a daily-life problem, confusion, "
                         "a very simple example, then the concept name in English. UPI fraud alerts, Swiggy delivery "
                         "time, YouTube recommendations, IRCTC tatkal rush, bank SMS. The viewer should leave able "
                         "to explain it to a friend. Use story scenes for the story beats."),
    "local_business": ("Pillar: AI for local Telugu businesses. Speak to the owner of a {business}. One real everyday "
                       "problem, how a simple AI setup solves it step by step (WhatsApp bot, auto reminders, stock "
                       "forecast, review replies...), and what changes for the owner. Practical and honest: no prices, "
                       "no numbers you cannot prove, no client stories. In one scene, add ONE soft line to the "
                       "owner, for example 'Mee business ki ilanti AI solution kavalante, manam build chestham.' "
                       "Never a hard sell."),
    "ai_news": ("Pillar: viral AI news in Telugu. Open with a FUNNY hook (playful, meme energy, a light self-joke), "
                "keep every fact exactly as the source says, explain what it means for Telugu students and "
                "businesses, then give ONE discussion-starting take clearly framed as an opinion or question "
                "('Naa opinion lo... meeru agree chestara?'). Light criticism is fine, attacks on people, communities "
                "or companies are not. Use 1-3 reaction stickers and 1-2 reaction sounds at the punchlines. End the "
                "caption with a question that starts a debate in the comments. Source: {source}."),
    "trend_remake": ("Pillar: startup/business lesson or everyday tech/AI-tool story (a trending topic remade "
                     "fully ours also fits here). Tell it as a simple story with our cast: one small business or "
                     "student problem, what they tried, the lesson, one soft line that we build AI solutions and "
                     "products for businesses. Our own angle, words and Telugu-life example; never quote, copy or "
                     "name anyone else's post or account. No prices, no fake client claims or results."),
}


def cfg() -> dict:
    got = store.config().get("pillars") or {}
    out = {**DEFAULT, **got}
    out["weights"] = {p: float((got.get("weights") or DEFAULT["weights"]).get(p, 0)) for p in PILLARS}
    return out


def learned_weights(c: dict | None = None) -> dict[str, float]:
    """Config weights, nudged by how each pillar's posted reels actually did (Engagement Analyst's scores).

    A pillar counts once it has min_reels scored reels; its weight is scaled by its
    shrunk score over the channel mean, kept within 0.6x-1.5x so no pillar vanishes."""
    c = c or cfg()
    w = dict(c["weights"])
    scores = store.read_json(store.STATE / "insights" / "topic_scores.json", {}).get("by_pillar") or {}
    mean, groups = scores.get("channel_mean") or 0, scores.get("groups") or {}
    if mean <= 0:
        return w
    for p, g in groups.items():
        if p in w and w[p] > 0 and g.get("n", 0) >= int(c.get("min_reels", 5)):
            w[p] = round(w[p] * min(1.5, max(0.6, g["shrunk"] / mean)), 4)
    return w


def note(lesson: dict) -> str:
    p = lesson.get("pillar") or "concept_everyday"
    return NOTES.get(p, NOTES["concept_everyday"]).format(business=lesson.get("business") or "local business",
                                                          source=lesson.get("source_publisher") or "the linked source")


def _history_path():
    return store.STATE / "pillars" / "history.json"


def history() -> list[dict]:
    return store.read_json(_history_path(), [])


def record(lessons: list[dict]) -> None:
    h = history()
    for l in lessons:
        h.append({"id": l["id"], "pillar": l.get("pillar", "concept_everyday"), "title": l.get("title", ""),
                  "business": l.get("business"), "at": store.stamp()})
    store.write_json(_history_path(), h[-200:])


def choose(n: int) -> list[str]:
    """Pillars for the next n reels: each slot goes to the pillar furthest below its weight in the recent mix."""
    c = cfg()
    w = {p: v for p, v in learned_weights(c).items() if v > 0} or {"concept_everyday": 1.0}
    total_w = sum(w.values())
    recent = [h["pillar"] for h in history()[-int(c["recent_window"]):] if h.get("pillar") in w]
    out = []
    for _ in range(n):
        seen = recent + out
        k = len(seen) + 1
        pick = max(w, key=lambda p: (w[p] / total_w - seen.count(p) / k, -PILLARS.index(p)))
        out.append(pick)
    return out


# --- backlog of pillar lessons -------------------------------------------------

def _backlog_path():
    return store.STATE / "pillars" / "backlog.json"


def backlog() -> dict:
    b = store.read_json(_backlog_path(), {})
    return {p: list(b.get(p) or []) for p in PILLARS if p != "concept_everyday"}


def save_backlog(b: dict) -> None:
    store.write_json(_backlog_path(), b)


def _slug_id(pillar: str, title: str) -> str:
    return f"p-{pillar.replace('_', '-')}-{store.slugify(title, 40)}-{store.now():%y%m%d}"


def _used_titles() -> set[str]:
    return {store.slugify(h.get("title", ""), 40) for h in history()}


def shape(raw: dict, pillar: str) -> dict:
    """A model idea -> a lesson with every field the later agents read."""
    title = re.sub(r"\s+", " ", str(raw["title"])).strip()
    lesson = {"id": _slug_id(pillar, title), "title": title, "pillar": pillar,
              "topic_title": str(raw.get("topic") or LABELS[pillar]).strip(),
              "module_title": LABELS[pillar], "subtopic_title": str(raw.get("subtopic") or title).strip(),
              "kind": raw.get("kind") if raw.get("kind") in KINDS else "concept",
              "angle": str(raw.get("angle", "")).strip(), "key_points": [str(k).strip() for k in raw["key_points"]],
              "domain": "pillars", "series": "explainer"}
    for k in ("scenario", "business", "take", "source_url", "source_publisher", "source_title"):
        if raw.get(k):
            lesson[k] = str(raw[k]).strip()
    return lesson


def _digits(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)?", text))


def check_ideas(pillar: str, items: list[dict] | None = None, signals: list[dict] | None = None,
                businesses: list[str] | None = None):
    used = _used_titles()

    def _check(d: dict) -> None:
        ideas = d.get("ideas")
        need(isinstance(ideas, list) and 1 <= len(ideas) <= 6, "ideas: a list of 1-6 objects")
        for i, x in enumerate(ideas):
            need(isinstance(x, dict), f"ideas[{i}] must be an object")
            t = str(x.get("title", "")).strip()
            need(8 <= len(t) <= 70, f"ideas[{i}].title: 8-70 characters, English")
            need(not re.search(r"[\u0C00-\u0C7F]", t), f"ideas[{i}].title must be in English")
            need(store.slugify(t, 40) not in used, f"ideas[{i}]: '{t}' was already made; pick another")
            kp = x.get("key_points")
            need(isinstance(kp, list) and 3 <= len(kp) <= 5 and all(isinstance(k, str) and k.strip() for k in kp),
                 f"ideas[{i}].key_points: 3-5 short facts")
            need(isinstance(x.get("angle"), str) and x["angle"].strip(), f"ideas[{i}].angle missing")
            blob = " ".join([t, x["angle"], *kp, str(x.get("scenario", ""))])
            need(not re.search(r"@\w", blob), f"ideas[{i}]: never name or tag an account")
            need(not (HARD_SELL if pillar == "local_business" else AGENCY_PITCH).search(blob),
                 f"ideas[{i}]: no prices, offers, guarantees or client claims")
            if pillar == "ai_news":
                s = x.get("source")
                need(isinstance(s, int) and items and 0 <= s < len(items),
                     f"ideas[{i}].source: the index of the news item it is about (0-{len(items or []) - 1})")
                src = items[s]
                extra = _digits(blob) - _digits(src.get("title", "") + " " + src.get("text", ""))
                need(not extra, f"ideas[{i}]: numbers {sorted(extra)} are not in the news item; do not invent figures")
                take = str(x.get("take", "")).strip()
                need(take.endswith("?") and 6 <= len(take.split()) <= 30,
                     f"ideas[{i}].take: one opinion framed as a question for the comments, ending with '?'")
            else:
                need(not _digits(blob), f"ideas[{i}]: no numbers (no figures we cannot prove)")
            if pillar == "local_business":
                need(str(x.get("business", "")).strip().lower() in {b.lower() for b in businesses or []},
                     f"ideas[{i}].business: one of the business types given")
                need(isinstance(x.get("scenario"), str) and len(x["scenario"].split()) >= 8,
                     f"ideas[{i}].scenario: the owner's problem, the AI fix and what changes, in one or two sentences")
            if pillar == "trend_remake":
                from .hook_specialist import similarity
                for sig in signals or []:
                    need(similarity(t, sig["line"]) < 0.5 and similarity(x["angle"], sig["line"]) < 0.5,
                         f"ideas[{i}] is too close to another creator's words; write your own angle")
    return _check


def _news_items(c: dict) -> list[dict]:
    if llm._fake is not None and research.SOURCES is research.LIVE:
        return []  # tests and dry runs never call live sources (tests swap research.SOURCES)
    since = store.now() - timedelta(days=int(c["news_days"]))
    seen, out = set(), []
    for q in c["news_queries"]:
        try:
            hits = research.SOURCES["hackernews"](q, 8)
        except Exception as exc:  # noqa: BLE001 - one source failing is fine
            print(f"[content_strategist] news search '{q}' failed: {type(exc).__name__}")
            continue
        for h in hits:
            key = h["title"].lower()
            if key in seen or (h.get("date") and h["date"] < f"{since:%Y-%m-%d}"):
                continue
            seen.add(key)
            out.append(h)
    return out[:12]


SYSTEM = ("You plan reels for @dataaitelugu, a Tinglish Instagram channel that grows a Telugu-region audience of "
          "students, working people and small-business owners for a new AI agency. Ideas must be useful, honest and "
          "specific. You return ideas only; scripts are written later.")


def generate(pillar: str, run) -> list[dict]:
    """New lesson ideas for a pillar. [] when there is nothing to build on (no news, no trend signals)."""
    c = cfg()
    common = ('Return JSON {"ideas": [{"title": English heading, "topic": short English topic, "angle": why a Telugu '
              'viewer cares, "key_points": [3-5 short facts to teach], "kind": "concept" or "client_scenario", ...}]}. '
              "No account names, no @handles, no prices, no guarantees, no client stories.")
    items = signals = None
    if pillar == "ai_news":
        items = _news_items(c)
        if not items:
            run.log("no fresh AI news found")
            return []
        listing = "\n".join(f"[{i}] {it['title']} ({it['publisher']}, {it.get('date', '')})" for i, it in enumerate(items))
        prompt = (f"Fresh Data & AI news:\n{listing}\n\nPick the 3 stories that would get Telugu students and business "
                  "owners talking. For each: key_points only from what the story says (no new numbers), an angle "
                  "about what it means for them, and 'take': one discussion-starting opinion framed as a question. "
                  'Add "source": the story index. ' + common)
    elif pillar == "local_business":
        done = [h.get("business") for h in history()[-12:] if h.get("pillar") == "local_business"]
        options = [b for b in c["businesses"] if b not in done] or c["businesses"]
        prompt = ("Business types: " + ", ".join(options) + ".\n\nGive 3 ideas, each for a different business type "
                  "from the list: one real daily problem its owner has, and how a simple, affordable AI setup solves it "
                  "(WhatsApp bot, reminders, forecasting, review replies, billing OCR...). Fields: 'business' (from the "
                  "list), 'scenario' (problem, AI fix, what changes for the owner), kind 'client_scenario'. "
                  "No numbers. " + common)
    elif pillar == "trend_remake":
        signals = trend_scout.signals(trend_scout.pull())
        if not signals:
            run.log("no trend signals (watch list empty, token missing or nothing beat its usual)")
            return []
        listing = "\n".join(f"- topic line: {s['line']} (beat its usual by {s['beat_median_by']}x)" for s in signals)
        prompt = ("These topics are beating the usual reach on fast-growing accounts right now:\n" + listing +
                  "\n\nFor 3 of them that fit Data & AI for a Telugu audience, write an ORIGINAL idea on the same "
                  "subject: our own angle and example, nothing copied, no names. No numbers. " + common)
    else:
        return []
    data = llm.ask_json(prompt, check_ideas(pillar, items, signals, c["businesses"]), system=SYSTEM, temperature=0.7)
    out = []
    for x in data["ideas"]:
        if pillar == "ai_news":
            src = items[x["source"]]
            x = {**x, "source_url": src["url"], "source_publisher": src["publisher"], "source_title": src["title"]}
            x["key_points"] = list(x["key_points"]) + [f"Source: {src['publisher']}"]
        out.append(shape(x, pillar))
    run.decide("ideas", {"pillar": pillar, "titles": [l["title"] for l in out]})
    return out


def take(pillar: str, run, avoid: set[str] | None = None) -> dict | None:
    """The next unused lesson of a pillar, planning new ones when the backlog is empty."""
    from . import curriculum as C
    avoid = avoid or set()
    b = backlog()
    queue = b.get(pillar, [])

    def _free(l):
        return l["id"] not in avoid and C.stage_of(l["id"]) == "planned"

    queue = [l for l in queue if C.stage_of(l["id"]) in ("planned", "in_production")]
    if pillar == "ai_news":  # news goes stale: drop ideas older than the news window
        cutoff = f"{store.now() - timedelta(days=int(cfg()['news_days'])):%y%m%d}"
        queue = [l for l in queue if l["id"][-6:] >= cutoff]
    if not any(_free(l) for l in queue):
        try:
            queue += generate(pillar, run)
        except Exception as exc:  # noqa: BLE001 - the planner falls back to the curriculum
            run.log(f"{pillar}: could not plan new ideas ({type(exc).__name__}: {str(exc)[:160]})")
    b[pillar] = queue
    save_backlog(b)
    return next((l for l in queue if _free(l)), None)


def position(lesson: dict) -> dict:
    """Pillar lessons are not in a course: no previous/next lesson."""
    return {"number": 0, "prev": None, "next": None}
