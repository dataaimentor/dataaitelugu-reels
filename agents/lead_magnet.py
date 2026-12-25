"""Comment-keyword PDF offer for lesson reels (@dataaitelugu).

Each lesson reel gets a SPECIFIC keyword derived from its own title/topic
(e.g. "ETL vs ELT Paradigm Shift" -> ETL) and a per-reel PDF built for that
lesson, docs/reel-<keyword>.pdf in this repo, served from PAGES_URL once the
repo has GitHub Pages. The caption's first line is the one ask:

    Comment ETL cheyyandi, free 30-page ETL vs ELT Paradigm Shift Guide PDF DM lo pampistha.
    (prefixed with the book emoji in the actual caption)

The recap narration speaks the same keyword: spoken_cta() in Roman Tinglish for
the captions and spoken_cta_te() in Telugu script for the voice, with the
keyword spelled out letter by letter so viewers type it right.

Generic catalog guides (fallback when a specific PDF cannot be made) are the
dataaimentor guides already live at GENERIC_PAGES_URL.

DMs are sent by agents/dm_responder.py (comment-dm workflow), which reads
this registry: state/lead_magnets.json (lesson_id -> offer) keeps a lesson's
keyword stable across produce/publish and prevents collisions.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HANDLE = "@dataaitelugu"
SPOKEN_HANDLE_TE = "డేటా ఏఐ తెలుగు"
# DM delivery lives in this repo: agents/dm_responder.py (workflow comment-dm.yml).
DM_OWNER = "agents/dm_responder.py"
MAX_KEYWORD = 8  # the reel says the keyword letter by letter, so it stays short (SQL, ETL, SCHEMA)
REEL_PAGES = 30  # cover + contents + 28 content pages; caption states this count
import os as _os

PAGES_URL = _os.environ.get("LEAD_MAGNET_PAGES_URL", "https://dataaimentor.github.io/dataaitelugu-reels").rstrip("/")
GENERIC_PAGES_URL = "https://dataaimentor.github.io/guides"   # the generic catalog PDFs live there

# Generic fallback catalog: (keyword, exact catalog title, pdf file in docs/, topic terms).
GUIDES: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("SPARK", "Apache Spark and PySpark", "guide-2026-12-02-apache-spark.pdf",
     ("spark", "pyspark", "shuffle", "repartition", "coalesce")),
    ("LAKEHOUSE", "Databricks Lakehouse Guide", "guide-2026-12-02-databricks-lakehouse.pdf",
     ("databricks", "delta", "lakehouse", "medallion", "unity catalog", "liquid clustering")),
    ("SQL", "SQL for Data Engineers", "guide-2026-12-01-sql.pdf",
     ("sql", "join", "row_number", "window function", "query plan", "index")),
    ("RAG", "RAG Engineering Masterclass", "guide-2026-12-04-rag.pdf",
     ("rag", "retrieval", "rerank", "chunking", "graphrag", "grounding")),
    ("VECTOR", "Vector Databases Guide", "guide-2026-12-04-vector-databases.pdf",
     ("vector", "embedding", "hnsw", "semantic search")),
    ("KAFKA", "Kafka and Real Time Streaming", "guide-2026-12-03-kafka-streaming.pdf",
     ("kafka", "streaming", "cdc", "change data capture", "debezium", "consumer lag")),
    ("AIRFLOW", "Apache Airflow Orchestration", "guide-2026-12-03-airflow.pdf",
     ("airflow", "dag", "orchestration", "scheduling")),
    ("DBT", "dbt Analytics Engineering", "guide-2026-12-03-dbt.pdf",
     ("dbt", "analytics engineering")),
    ("PYTHON", "Python for Data Engineers", "guide-2026-12-02-python-data.pdf",
     ("python", "pandas", "polars")),
    ("MCP", "MCP and Agent Tools Guide", "guide-2026-11-30-mcp-tools.pdf",
     ("mcp", "model context protocol", "function calling", "tool calling")),
    ("AGENTS", "Agentic AI Roadmap", "guide-2026-11-29-agentic-ai.pdf",
     ("agent", "agentic", "planner", "handoff")),
    ("LLM", "Generative AI and LLM Engineering", "guide-2026-11-29-generative-ai-llm.pdf",
     ("llm", "prompt", "token", "fine-tuning", "quantization", "hallucinate")),
    ("MLOPS", "MLOps and LLMOps Roadmap", "guide-2026-12-04-mlops-llmops.pdf",
     ("mlops", "llmops", "observability", "drift", "evals")),
    ("ML", "Machine Learning Roadmap", "guide-2026-12-05-machine-learning.pdf",
     ("machine learning", "model training", "overfitting")),
    ("MODEL", "Data Modelling Masterclass", "guide-2026-11-30-data-modelling.pdf",
     ("data modelling", "data modeling", "star schema", "snowflake schema", "dimension",
      "surrogate", "normalisation", "normalization", "relational vs nosql", "nosql")),
    ("CLEAN", "Data Preparation Playbook", "guide-2026-12-01-data-preparation.pdf",
     ("data quality", "data preparation", "cleaning", "deduplicate", "null handling")),
    # New guide built for the core-data-formats / data-storage-basics lessons, which
    # previously had no matching PDF. Needs a matching catalog entry in
    # its PDF lives in the guides repo's Pages (GENERIC_PAGES_URL).
    ("FORMATS", "Data Formats and Storage Guide", "guide-2026-12-18-data-formats-storage.pdf",
     ("data format", "parquet", "avro", "csv", "json", "columnar", "object storage",
      "storage basics", "file format", "compression", "partitioning", "small files")),
    ("AIDATA", "AI Data Engineering Roadmap", "guide-2026-11-29-ai-data-engineering.pdf",
     ("ai data engineering", "feature store")),
    ("AIENG", "AI Engineering Roadmap", "guide-2026-11-29-ai-engineering.pdf",
     ("ai engineer", "ai engineering")),
]

DEFAULT = ("ROADMAP", "Data Engineering Roadmap", "guide-2026-11-30-data-engineering.pdf")

RESERVED_KEYWORDS = {g[0] for g in GUIDES} | {DEFAULT[0]}

_CTA_RE = re.compile(r"(?i)\bcomment\s+['\"‘’“”]?([A-Z][A-Z0-9]{1,14})\b")

# Headings only, never "Lesson 21:" style labels in anything visible,
# spoken, captioned or printed. Internal lesson numbering stays internal.
_LESSON_OF_LINE_RE = re.compile(r"(?im)^[ \t]*lesson\s+#?\d+\s+of\s+.+?[.!]?[ \t]*$\n?")
_LESSON_LABEL_RE = re.compile(r"(?i)\blesson\s+#?\d+\s*(?:[:\-–—·|,]\s*)?")


def strip_lesson_label(text):
    """Remove 'Lesson 21:' / 'Lesson 21 of X' labels, keeping the heading.

    'Lesson 21: Data Engineering Overview' -> 'Data Engineering Overview'.
    Non-strings pass through unchanged so callers can apply it recursively.
    """
    if not isinstance(text, str):
        return text
    out = _LESSON_OF_LINE_RE.sub("", text)
    out = _LESSON_LABEL_RE.sub("", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r" +([,.;:!?])", r"\1", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    stripped = out.strip(" \t-–—·|")
    leading = re.match(r"[ \t]*", text).group(0)
    return leading + stripped if leading and stripped else stripped


def strip_lesson_labels(value):
    """strip_lesson_label over every string in a nested dict/list/tuple."""
    if isinstance(value, str):
        return strip_lesson_label(value)
    if isinstance(value, dict):
        return {k: strip_lesson_labels(v) for k, v in value.items()}
    if isinstance(value, list):
        return [strip_lesson_labels(v) for v in value]
    if isinstance(value, tuple):
        return tuple(strip_lesson_labels(v) for v in value)
    return value

# Words that say nothing specific about a lesson; stripped before deriving.
_STOP = {
    "the", "a", "an", "and", "or", "vs", "versus", "with", "without", "for", "to", "of", "in",
    "on", "at", "by", "from", "into", "your", "you", "youre", "why", "how", "what", "when",
    "is", "are", "be", "it", "its", "this", "that", "than", "then", "not", "no", "do", "does",
    "adding", "using", "use", "used", "wrong", "way", "ways", "think", "again", "paradigm",
    "shift", "introduction", "intro", "overview", "basics", "basic", "fundamentals",
    "fundamental", "guide", "masterclass", "roadmap", "lesson", "explained", "complete",
    "ultimate", "essential", "essentials", "modern", "best", "practices", "practice", "deep",
    "dive", "data", "engineering", "engineer", "engineers", "cheaper", "really", "just",
    "more", "most", "every", "all", "one", "two", "first", "new", "get", "getting", "make",
    "makes", "made", "vs.", "part", "step", "steps", "tips", "tricks", "secret", "secrets",
}


def guide_for_lesson(lesson: dict) -> tuple[str, str, str]:
    """Generic fallback (keyword, title, pdf file); Data Engineering Roadmap by default."""
    text = " ".join(str(lesson.get(k, "")) for k in
                    ("title", "topic_title", "topic", "domain", "id")).lower()
    for keyword, title, pdf, terms in GUIDES:
        if any(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) for term in terms):
            return keyword, title, pdf
    return DEFAULT


def _tokens(text: str) -> list[tuple[str, bool]]:
    """(WORD, was_acronym) tokens from a title, stopwords/generic words removed."""
    out = []
    for raw in re.findall(r"[A-Za-z][A-Za-z0-9]*", str(text or "")):
        word = raw.upper()
        if raw.lower() in _STOP or len(word) < 3:
            continue
        out.append((word, raw.isupper() and 3 <= len(raw) <= 4))  # ETL/SQL/CDC, not COUNT
    return out


def derive_keyword(lesson: dict, used: set[str] | None = None) -> str | None:
    """Specific 3-8 char uppercase keyword for this lesson, or None.

    Deterministic from the title (then topic/subtopic): a leading acronym
    wins (ETL vs ELT -> ETL); otherwise the first distinctive word, combined
    with the next when that stays short (SQL joins -> SQLJOINS,
    Schema Evolution -> SCHEMA). Reserved generic keywords and keywords in
    ``used`` (already issued to other lessons) are avoided by combining with
    the next distinctive word, then by a digit suffix (ETL2).
    """
    used = {u.upper() for u in (used or set())} | RESERVED_KEYWORDS
    toks: list[tuple[str, bool]] = []
    for key in ("title", "topic_title", "subtopic_title", "topic"):
        toks = _tokens(strip_lesson_label(lesson.get(key, "")))
        if toks:
            break
    if not toks:
        return None
    words = [w for w, _ in toks]
    candidates: list[str] = []
    if toks[0][1]:  # leading acronym, e.g. ETL / SQL / CDC
        candidates.append(words[0])
        if len(words) > 1:
            candidates.append((words[0] + words[1])[:12])
    if len(words) > 1 and len(words[0]) <= 7 and len(words[0]) + len(words[1]) <= 12:
        candidates.append(words[0] + words[1])
    candidates.append(words[0][:12])
    if len(words) > 1:
        candidates.append(words[1][:12])  # e.g. SPARK (reserved) -> STRUCTURED
        if len(words[0]) + len(words[1]) <= 12:
            candidates.append(words[0] + words[1])
    seen: list[str] = []
    for cand in candidates:
        if 3 <= len(cand) <= MAX_KEYWORD and cand not in seen:
            seen.append(cand)
    # Short keywords only: the voice spells the keyword letter by letter in Telugu.
    for w in words:
        if 3 <= len(w) <= MAX_KEYWORD and w not in seen:
            seen.append(w)
    if not seen:
        seen.append(words[0][:MAX_KEYWORD])
    for cand in seen:
        if cand not in used:
            return cand
    base = seen[0][:MAX_KEYWORD - 1]
    for n in range(2, 100):
        if f"{base}{n}" not in used:
            return f"{base}{n}"
    return None


def _lesson_id(lesson: dict) -> str:
    return str(lesson.get("id") or lesson.get("lesson_id") or "")


def reel_offer(lesson: dict, registry: dict | None = None) -> dict:
    """The offer for a lesson: {keyword, title, pdf, pages, lesson_id, specific}.

    A registry entry for this lesson wins (stability across produce/publish);
    otherwise a specific keyword is derived avoiding reserved + registered
    keywords. Only when derivation fails does the generic catalog apply.
    """
    registry = registry or {}
    lid = _lesson_id(lesson)
    if lid and isinstance(registry.get(lid), dict) and registry[lid].get("keyword"):
        offer = dict(registry[lid])
        offer.setdefault("lesson_id", lid)
        offer.setdefault("specific", True)
        offer["title"] = strip_lesson_label(offer.get("title", ""))
        return offer
    used = {str(v.get("keyword", "")).upper() for k, v in registry.items()
            if k != lid and isinstance(v, dict)}
    keyword = derive_keyword(lesson, used)
    title = strip_lesson_label(str(lesson.get("title") or "").strip())
    if keyword and title:
        return {"keyword": keyword, "title": f"{title} Guide",
                "pdf": f"reel-{keyword.lower()}.pdf", "pages": REEL_PAGES,
                "lesson_id": lid, "specific": True}
    return generic_offer(lesson)


def generic_offer(lesson: dict) -> dict:
    """Generic catalog offer (keyword/title/PDF that already exists in docs/).

    Fallback when a specific per-reel PDF cannot be generated/verified:
    caption, DM keyword and PDF then all point at the catalog guide instead
    of silently promising a specific PDF that is not there.
    """
    kw, guide_title, pdf = guide_for_lesson(lesson)
    return {"keyword": kw, "title": guide_title, "pdf": pdf,
            "pages": 31 if kw == "FORMATS" else 20,
            "lesson_id": _lesson_id(lesson), "specific": False}


def caption_cta(lesson: dict, offer: dict | None = None) -> str:
    offer = offer or reel_offer(lesson)
    return (f"📘 Comment {offer['keyword']} cheyyandi, free {offer['pages']}-page "
            f"{strip_lesson_label(offer['title'])} PDF DM lo pampistha.")


def pdf_url(offer: dict) -> str:
    """Where the DM sends people: this repo's Pages for a per-reel PDF, the guides catalog otherwise."""
    base = PAGES_URL if offer.get("specific", True) else GENERIC_PAGES_URL
    return f"{base}/{offer['pdf']}"


def with_caption_cta(caption: str, lesson: dict, offer: dict | None = None) -> str:
    """Put the single comment-keyword CTA on the caption's first line.

    First line = visible in the feed without expanding the caption. An
    existing ask for this lesson's specific keyword is kept verbatim and
    moved to the top; a generic/stale ask (ROADMAP, SPARK, ...) is replaced
    by the specific one, so buffered reels pick up their per-reel keyword at
    publish time. Idempotent: applying it twice changes nothing.
    """
    offer = offer or reel_offer(lesson)
    lines = strip_lesson_label(caption).strip().splitlines()
    kept, existing = [], None
    for ln in lines:
        m = _CTA_RE.search(ln)
        if m:
            if existing is None and m.group(1).upper() == offer["keyword"].upper():
                existing = strip_lesson_label(ln.strip())
            continue  # drop every other/stale ask: exactly one CTA survives
        kept.append(ln)
    cta = existing or caption_cta(lesson, offer)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(kept).strip())
    return f"{cta}\n\n{body}" if body else cta


# --- spoken CTA (recap narration) ------------------------------------------

def spoken_cta(lesson: dict, offer: dict | None = None) -> str:
    """Exact recap sentence in Roman Tinglish: same keyword as the caption, free PDF + follow."""
    offer = offer or reel_offer(lesson, load_registry())
    return f"Free PDF kavalante {offer['keyword']} ani comment cheyyandi, inka {HANDLE} ni follow avvandi."


def spoken_cta_te(lesson: dict, offer: dict | None = None) -> str:
    """The same sentence in Telugu script for the voice; the keyword is spelled letter by letter."""
    from engine.tinglish import spell
    offer = offer or reel_offer(lesson, load_registry())
    return (f"ఫ్రీ పీడీఎఫ్ కావాలంటే {spell(offer['keyword'])} అని కామెంట్ చేయండి, "
            f"ఇంకా {SPOKEN_HANDLE_TE} ని ఫాలో అవ్వండి.")


def has_spoken_cta(text: str, lesson: dict, offer: dict | None = None) -> bool:
    offer = offer or reel_offer(lesson, load_registry())
    t = str(text or "").lower()
    return bool(re.search(rf"\b{re.escape(offer['keyword'].lower())}\b\s+ani\s+comment", t)
                and "free pdf" in t and "follow" in t and HANDLE in t)


def has_spoken_cta_te(text: str, lesson: dict, offer: dict | None = None) -> bool:
    return spoken_cta_te(lesson, offer) in str(text or "")


def ensure_spoken_cta(script: dict, lesson: dict,
                      offer: dict | None = None) -> bool:
    """Make the recap end with the spoken CTA, in `narration` and in `say`.

    Deterministic enforcement behind the scriptwriter prompt: every reel ends
    by saying the keyword (same as the caption's) for the free PDF + follow.
    A stale or wrong-keyword ask is dropped first. Idempotent; returns True
    when anything changed.
    """
    scenes = script.get("scenes") or []
    recap = next((s for s in reversed(scenes)
                  if isinstance(s, dict) and s.get("type") == "recap"), None)
    if recap is None:
        return False
    changed = False
    narration = str(recap.get("narration") or "").strip()
    if not has_spoken_cta(narration, lesson, offer):
        kept = [sent.strip() for sent in re.split(r"(?<=[.!?])\s+", narration)
                if sent.strip() and not re.search(r"(?i)\bcomment\b", sent)]
        recap["narration"] = " ".join([*kept, spoken_cta(lesson, offer)])
        changed = True
    say = str(recap.get("say") or "").strip()
    if not has_spoken_cta_te(say, lesson, offer):
        kept = [sent.strip() for sent in re.split(r"(?<=[.!?।])\s+", say)
                if sent.strip() and "కామెంట్" not in sent]
        recap["say"] = " ".join([*kept, spoken_cta_te(lesson, offer)])
        changed = True
    return changed


# --- keyword registry (state/lead_magnets.json) ---------------------------

def load_registry(state_dir: Path | None = None) -> dict:
    path = (Path(state_dir) if state_dir else ROOT / "state") / "lead_magnets.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def preview_register(offer: dict, lesson: dict | None = None,
                     state_dir: Path | None = None,
                     allow_rename: bool = True) -> dict:
    """The offer register_offer would return, without writing the registry.

    Collision handling: a specific keyword already issued to another lesson
    (parallel produce jobs can derive the same keyword) is renamed only when
    allow_rename. Once the spoken CTA is baked into a produced reel the
    keyword must never change, so collect/publish pass allow_rename=False
    for baked offers: the original keyword is kept (caption == spoken ==
    DM keyword) and the other lesson's registry entry is left untouched.
    """
    registry = load_registry(state_dir)
    lid = offer.get("lesson_id") or _lesson_id(lesson or {})
    if offer.get("specific") is False:
        return dict(offer)  # generic catalog offers are never registered
    if lid and isinstance(registry.get(lid), dict) and registry[lid].get("keyword"):
        entry = registry[lid]
        if allow_rename or entry["keyword"].upper() == str(offer.get("keyword", "")).upper():
            return {**entry, "lesson_id": lid, "specific": True}
        return dict(offer)  # baked keyword wins over a divergent registry entry
    used = {str(v.get("keyword", "")).upper() for k, v in registry.items()
            if k != lid and isinstance(v, dict)}
    offer = dict(offer)
    if offer.get("specific") and offer["keyword"].upper() in used | RESERVED_KEYWORDS:
        if not allow_rename:
            return offer
        alt = derive_keyword(lesson or {"title": offer.get("title", "")}, used)
        if alt:
            offer["keyword"] = alt
            offer["pdf"] = f"reel-{alt.lower()}.pdf"
    return offer


def register_offer(offer: dict, lesson: dict | None = None,
                   state_dir: Path | None = None,
                   allow_rename: bool = True) -> dict:
    """Record an offer in the registry (see preview_register for collision
    and baked-keyword rules). Returns the final offer; raises OSError if the
    registry cannot be written. A baked keyword that collides with another
    lesson's is kept but not registered, so it cannot steal that entry."""
    state = Path(state_dir) if state_dir else ROOT / "state"
    registry = load_registry(state)
    lid = offer.get("lesson_id") or _lesson_id(lesson or {})
    final = preview_register(offer, lesson, state, allow_rename=allow_rename)
    if final.get("specific") is False or not lid:
        return final
    owner = next((k for k, v in registry.items()
                  if isinstance(v, dict)
                  and str(v.get("keyword", "")).upper() == final["keyword"].upper()), None)
    if owner is not None and owner != lid:
        return final  # baked keyword kept; registry entry stays with its owner
    registry[lid] = {k: final[k] for k in ("keyword", "title", "pdf", "pages")
                     if k in final}
    state.mkdir(parents=True, exist_ok=True)
    (state / "lead_magnets.json").write_text(
        json.dumps(registry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return final


# --- per-reel PDF ----------------------------------------------------------
# Stdlib-only plain-ASCII PDF (same approach as scripts/build_lead_magnet_pdf.py)
# so the file stays valid UTF-8 and can be pushed through text-only tooling.

def _ascii(text: str) -> str:
    text = str(text or "")
    for a, b in (("×", "x"), ("‑", "-"), ("–", "-"), ("—", "-"), ("‘", "'"),
                 ("’", "'"), ("“", '"'), ("”", '"'), ("…", "..."), ("→", "->"),
                 ("•", "-"), ("📘", ""), ("\u202f", " "), ("\xa0", " ")):
        text = text.replace(a, b)
    return text.encode("ascii", "ignore").decode("ascii").strip()


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(s: str, width: int = 92) -> list[str]:
    out, line = [], ""
    for word in s.split():
        if len(line) + len(word) + 1 > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        out.append(line)
    return out


NAVY_RGB, VIOLET_RGB = "0 0.059 0.188", "0.22 0 0.753"   # the logo's navy and violet


def _logo_jpeg_hex(size: int = 360) -> str | None:
    """The channel logo as a hex-encoded JPEG (keeps the PDF plain ASCII); None if it cannot be read."""
    try:
        import io
        from PIL import Image
        from . import store
        im = Image.open(store.ROOT / store.config()["brand"]["logo"]).convert("RGBA")
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.split()[3])
        buf = io.BytesIO()
        flat.resize((size, size), Image.LANCZOS).save(buf, "JPEG", quality=88)
        return buf.getvalue().hex() + ">"
    except Exception:  # noqa: BLE001 - a PDF without the logo is still a valid PDF
        return None


def _page_stream(title: str, lines: list[str], footer: str, logo: bool = False) -> str:
    parts = [f"{VIOLET_RGB} RG 2 w 56 748 m 556 748 l S",
             f"BT {NAVY_RGB} rg /F1 19 Tf 56 760 Td (%s) Tj ET" % _esc(_ascii(title)[:64]), "0 g"]
    if logo:  # cover page: the round badge under the text
        parts.append("q 180 0 0 180 216 250 cm /Logo Do Q")
    y = 714
    for raw in lines:
        for ln in _wrap(_ascii(raw)):
            if y < 64:
                break
            parts.append("BT /F1 11.5 Tf 56 %d Td (%s) Tj ET" % (y, _esc(ln)))
            y -= 17
        y -= 8
    parts.append(f"BT {VIOLET_RGB} rg /F1 9 Tf 56 40 Td (%s) Tj ET 0 g" % _esc(_ascii(footer)[:110]))
    return "\n".join(parts)


def build_pdf(title: str, subtitle: str, content_pages: list[tuple[str, list[str]]],
              keyword: str) -> bytes:
    """Cover + contents + content_pages as a valid PDF (bytes)."""
    pages = [(title, [subtitle, "", "Data AI Telugu - @dataaitelugu", "",
                       f"Comment {keyword} on the Data AI Telugu reel and this "
                       "guide is sent to your DMs."]),
             ("Contents", [f"{i + 3}. {h}" for i, (h, _) in enumerate(content_pages)])]
    pages += [(h, list(body)) for h, body in content_pages]
    objects: list[str] = []

    def add(body: str) -> int:
        objects.append(body)
        return len(objects)

    font = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    hexjpg = _logo_jpeg_hex()
    logo = add(f"<< /Type /XObject /Subtype /Image /Width 360 /Height 360 /ColorSpace /DeviceRGB "
               f"/BitsPerComponent 8 /Filter [/ASCIIHexDecode /DCTDecode] /Length {len(hexjpg)} >>\n"
               f"stream\n{hexjpg}\nendstream") if hexjpg else None
    page_ids = []
    for i, (page_title, lines) in enumerate(pages):
        stream = _page_stream(page_title, lines,
                              f"{title} - page {i + 1} of {len(pages)} - @dataaitelugu", logo=bool(logo) and i == 0)
        content = add(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        xobj = f" /XObject << /Logo {logo} 0 R >>" if logo and i == 0 else ""
        page_ids.append(add(
            f"<< /Type /Page /Parent PAGES /MediaBox [0 0 612 792] "
            f"/Contents {content} 0 R /Resources << /Font << /F1 {font} 0 R >>{xobj} >> >>"))
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    pages_id = add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>")
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")
    out = ["%PDF-1.4"]
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(sum(len(x) + 1 for x in out))
        out.append(f"{i} 0 obj\n{body.replace('PAGES', str(pages_id) + ' 0 R')}\nendobj")
    xref = sum(len(x) + 1 for x in out)
    out.append(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f ")
    out += [f"{o:010d} 00000 n " for o in offsets]
    out.append(f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\n"
               f"startxref\n{xref}\n%%EOF")
    return ("\n".join(out) + "\n").encode("ascii")


def pdf_page_count(data: bytes) -> int:
    return len(re.findall(rb"/Type /Page[^s]", data))


def reel_pdf_pages(lesson: dict, script: dict | None = None) -> list[tuple[str, list[str]]]:
    """28 structured content pages built from the lesson itself: its angle,
    key points, scenario/code hint and (when available) the reel script.
    Templates only frame that material - no invented statistics."""
    script = script or {}
    title = _ascii(strip_lesson_label(lesson.get("title") or "") or "Data Engineering")
    topic = _ascii(strip_lesson_label(lesson.get("topic_title") or lesson.get("topic") or "") or "Data Engineering")
    angle = _ascii(strip_lesson_label(lesson.get("angle") or lesson.get("objective") or "") or
                   f"Why {title} matters in production data systems")
    key_points = [_ascii(strip_lesson_label(k)) for k in (lesson.get("key_points") or []) if _ascii(k)]
    narration = [_ascii(strip_lesson_label(s.get("narration", ""))) for s in script.get("scenes", [])
                 if isinstance(s, dict) and _ascii(s.get("narration", ""))]
    caption = _ascii(strip_lesson_label(script.get("caption") or lesson.get("caption") or ""))
    scenario = _ascii(strip_lesson_label(lesson.get("scenario") or ""))
    code = [ln.rstrip() for ln in str(lesson.get("code_hint") or "").splitlines()
            if ln.strip() and ln.strip() != "python"]
    if not key_points:
        key_points = [angle, f"The core trade-offs behind {title}",
                      f"How {title} shows up in real pipelines"]
    kp = key_points + [f"Applying {title} end to end"] * max(0, 4 - len(key_points))

    pages: list[tuple[str, list[str]]] = [
        (f"Why {title} matters", [
            angle + ".",
            f"This guide expands the @dataaitelugu reel on {title} ({topic}) into a "
            "working reference: the concept, a worked example, the mistakes that "
            "hurt in production, and the interview answers that show judgement.",
            "- Read it once for the mental model, then use the checklists at work.",
            "- Every claim here traces back to the lesson; test it on your own data.",
            "The goal is not memorising definitions. It is making the right call "
            "under real constraints: latency, cost, correctness and team size."]),
        ("The core idea in one page", [
            f"{title}, in short:"] + [f"- {k}" for k in key_points] + [
            "Hold those points together and the rest of this guide is detail: "
            "when each point bites, how to implement it, and how to prove it works."]),
    ]
    for i, point in enumerate(kp[:4]):
        pages.append((f"Key point {i + 1}: {point[:52]}", [
            point + ".",
            "Why it matters: this is where designs quietly succeed or fail. "
            "Small choices here compound into cost, latency and correctness "
            "differences that are expensive to reverse later.",
            "- State the assumption behind this point for your own system.",
            "- Find one place in your current pipeline where it applies.",
            "- Decide what you would measure to prove it is working.",
            "In interviews, name this point, give a concrete example, then state "
            "the trade-off. That order signals senior judgement."]))
    pages += [
        ("How it works, step by step", [
            f"A practical sequence for {title}:",
            "1. Define the input contract: source, schema, freshness and owner.",
            "2. Land or read the data in a form you can replay and audit.",
            "3. Apply the transformation with explicit, testable rules.",
            "4. Validate: row counts, key uniqueness, null and range checks.",
            "5. Publish to a governed table with lineage and a freshness SLA.",
            "6. Monitor volume, schema drift and cost per run; alert on change.",
            "Skipping step 2 or 4 is how silent data loss enters a platform."]),
        ("Worked example", [
            scenario or (f"Take a team hitting the limits that {title} addresses. "
                         "They map the current flow, find where copies, latency or "
                         "manual fixes accumulate, and redesign around the key "
                         "points in this guide."),
            "- Before: implicit rules, hard-to-replay steps, surprises downstream.",
            "- After: explicit contract, replayable inputs, checks before publish.",
            "- Result to aim for: fewer moving parts and failures that announce "
            "themselves instead of corrupting a dashboard.",
            "Reproduce this on a small dataset first; scale only after the "
            "checks pass on data you can inspect by hand."]),
        ("Code and query patterns", (
            ["From the lesson:"] + code[:14] if code else [
                f"Patterns that recur around {title}:",
                "- Make transforms idempotent: re-running a batch must not "
                "duplicate rows (merge/upsert on a stable key).",
                "- Parameterise dates and partitions; never hard-code a run day.",
                "- Keep raw inputs immutable; derive everything else.",
                "- Log rows in, rows out and rows rejected on every run.",
                "Idempotency plus replayability turns incidents into re-runs."]) + [
            "Review code for these properties before reviewing it for style."]),
        ("Architecture decisions", [
            f"Where {title} sits in the stack decides who owns it and what it costs.",
            "- Put compute next to the data it scans most; movement is the tax.",
            "- Separate raw, curated and serving layers; each has one job.",
            "- Prefer boring, managed services for undifferentiated work.",
            "- Design for the failure you will actually get: late files, schema "
            "drift, duplicate deliveries and partial writes.",
            "Write the decision and its rejected alternative down; future you "
            "will ask why."]),
        ("Trade-offs, honestly", [
            "Every option here trades latency, cost, complexity and correctness.",
            "- Faster usually means more compute, more copies or weaker checks.",
            "- Cheaper usually means batching, pruning and accepting delay.",
            "- Simpler usually means giving up a flexibility you may not need.",
            f"For {title}, state your priority order before choosing tools; "
            "the tools follow from it, not the other way round."]),
        ("Decision framework", [
            "Ask, in order:",
            "1. What freshness does the consumer actually need?",
            "2. What volume and growth rate must this survive?",
            "3. What breaks if a run is late, duplicated or wrong?",
            "4. Who owns the contract when the source changes?",
            "5. What does one run cost, and who sees that number?",
            "If you cannot answer 3 and 4, you are not ready to build it yet."]),
        ("Common mistakes", [
            "- Copying a pattern from a blog without its constraints.",
            "- Transforming data before landing it raw, so bugs cannot be replayed.",
            "- Letting schema inference decide types in production.",
            "- No idempotency: a retry silently doubles the data.",
            "- Optimising compute while ignoring storage copies and scan cost.",
            "- Shipping without a freshness check anyone actually watches.",
            "Each is cheap to prevent at design time and expensive to unwind."]),
        ("Production checklist", [
            "- Input contract documented and versioned.",
            "- Raw data landed immutably and replayable.",
            "- Transforms idempotent and parameterised by run date.",
            "- Data quality checks gate the publish step.",
            "- Lineage from source to serving table is visible.",
            "- Cost and volume per run are logged and reviewed.",
            "- Runbook covers late, duplicate and malformed inputs."]),
        ("Data quality and contracts", [
            "A contract is cheaper than a cleanup job every week.",
            "- Version the schema; additive optional fields are compatible, "
            "removals and retypes are breaking changes.",
            "- Validate at ingestion; quarantine failures with the raw payload.",
            "- Test uniqueness, referential integrity and freshness in CI/CD.",
            "- Announce breaking changes before producers ship them.",
            "Consumers should learn about changes from you, not from an error."]),
        ("Cost and performance", [
            "- Measure bytes scanned and copies stored, not just seconds.",
            "- Prune partitions and columns before reaching for bigger compute.",
            "- Compact small files; listing thousands of objects is a real cost.",
            "- Cache only what is re-read within the same job.",
            "- Tag datasets by owner so cost has a name attached.",
            "The cheapest byte is the one you never wrote or scanned."]),
        ("Security and governance", [
            "- Classify data at landing; PII needs masking before analytics zones.",
            "- Least-privilege access per layer: raw is not for everyone.",
            "- Retention and deletion must work per record where law requires it.",
            "- Audit who read what; lineage doubles as evidence.",
            "Governance designed in beats governance bolted on after an incident."]),
        ("Testing your pipeline", [
            "- Unit-test transforms on small, hand-checkable fixtures.",
            "- Contract-test producers: schema compatibility in CI.",
            "- Reconcile row counts and checksums against the source.",
            "- Test the retry path, not just the happy path.",
            "- Backfill a known day and diff against production output.",
            "If a backfill scares you, the pipeline is not finished."]),
        ("Monitoring and incident playbook", [
            "Watch: freshness, volume vs baseline, reject rate, schema changes, cost.",
            "- Symptom: dashboard stale. Check source arrival, then job status, "
            "then the quality gate - in that order.",
            "- Symptom: numbers doubled. Suspect a non-idempotent retry first.",
            "- Symptom: consumer errors after a deploy. Suspect schema change.",
            "- Quarantine bad records with payloads; never drop them silently.",
            "Write the playbook while calm; follow it while not."]),
        ("Interview questions, part 1", [
            f"Q: Explain {title} to a new engineer.",
            "A: Start from the problem, then the mechanism, then the trade-off. "
            "Use the key points on page 4 as your structure.",
            "Q: When would you NOT use this approach?",
            "A: Name the constraint that flips the decision - scale, latency, "
            "team size or compliance - and what you would do instead.",
            "Specifics from real systems beat textbook definitions every time."]),
        ("Interview questions, part 2", [
            "Q: How do you prove this pipeline is correct?",
            "A: Contracts, quality gates, reconciliation and replayable raw data.",
            "Q: What breaks first at 10x volume?",
            "A: Usually file counts, shuffle/scan cost or a single-threaded step; "
            "say how you would measure before optimising.",
            "Q: How do you handle a breaking source change?",
            "A: Versioned contract, compatibility checks, dual-run, then cut over."]),
        ("Scenario practice", [
            f"Scenario: your team must apply {title} under a deadline, with a "
            "source system that changes without notice.",
            "- Write the input contract and the failure modes first.",
            "- Prototype on one day of real data; inspect rejects by hand.",
            "- Add idempotency and a freshness alert before scaling volume.",
            "- Present the trade-off you chose and the one you rejected.",
            "Practising the explanation is part of practising the engineering."]),
        ("From the reel: narration recap", (
            [f"- {n}" for n in narration[:8]] if narration else
            [f"The reel's argument, condensed: {angle}."] +
            [f"- {k}" for k in key_points]) + [
            caption[:400] if caption else
            "Rewatch the reel after reading this guide; the hook will land "
            "differently once the trade-offs are familiar."]),
        ("Your 7-day practice plan", [
            "Day 1: map a pipeline you know against the core idea (page 4).",
            "Day 2: write the input contract for one source.",
            "Day 3: make one transform idempotent and prove it with a re-run.",
            "Day 4: add quality checks that gate publishing.",
            "Day 5: measure bytes scanned and copies stored; cut one of them.",
            "Day 6: rehearse the interview answers out loud, with examples.",
            "Day 7: write your decision framework for your current project."]),
        ("Glossary", [
            f"- {w}: a term from this lesson; define it in your own words and "
            "attach one example from your systems."
            for w in list(dict.fromkeys(
                re.findall(r"\b[A-Z][A-Za-z]{2,}\b", title + " " + " ".join(key_points))
            ))[:8]] or ["- Contract, lineage, idempotency, freshness: define each "
                       "in your own words with one example."]),
        ("Scaling considerations", [
            "- Find the first bottleneck by measurement: scan volume, file "
            "count, shuffle, or a serial step.",
            "- Partition and cluster by the columns consumers filter on.",
            "- Backpressure beats buffering without limits; shed or defer "
            "load explicitly instead of failing silently.",
            "- Revisit copies: every replica is storage, sync and governance.",
            f"Scale {title} by removing work per record before adding machines."]),
        ("Cheat sheet", [f"- {k}" for k in key_points] + [
            "- Raw first, replayable always; checks before publish.",
            "- State the trade-off before choosing the tool.",
            "- Measure bytes and copies, not just seconds."]),
        ("Recap and next steps", [
            f"You now have the mental model for {title}, a worked pattern, the "
            "mistakes to avoid and the answers interviewers probe for.",
            "- Apply the production checklist to one real pipeline this week.",
            "- Follow @dataaitelugu for the next lesson in this series.",
            "- Share this guide with one engineer who is hitting this problem.",
            "Comment on the reel with your use case; the best questions become "
            "future lessons."]),
    ]
    assert len(pages) == REEL_PAGES - 2, len(pages)
    return pages


def build_reel_pdf(lesson: dict, offer: dict, script: dict | None = None) -> bytes:
    subtitle = _ascii(strip_lesson_label(lesson.get("angle") or "") or
                      f"A practical guide to {strip_lesson_label(lesson.get('title', '')) or 'this topic'}")
    data = build_pdf(strip_lesson_label(offer["title"]), subtitle, reel_pdf_pages(lesson, script),
                     offer["keyword"])
    assert pdf_page_count(data) == REEL_PAGES
    return data


def pdf_is_valid(path: Path) -> bool:
    """True when path is a readable PDF with at least one page."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return False
    return data.startswith(b"%PDF-") and pdf_page_count(data) > 0


def ensure_reel_pdf(root: Path, lesson: dict, offer: dict,
                    script: dict | None = None) -> tuple[Path, int]:
    """Write docs/reel-<keyword>.pdf under root if missing/invalid; return (path, pages).

    A valid existing PDF is kept as-is (pre-generated guides stay
    authoritative) and its actual page count is returned so captions stay
    truthful. A corrupt/empty file is regenerated, and the written file is
    verified before returning - callers must not promise the PDF in a
    caption unless this returns successfully.
    """
    path = Path(root) / "docs" / offer["pdf"]
    if pdf_is_valid(path):
        return path, pdf_page_count(path.read_bytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    data = build_reel_pdf(lesson, offer, script)
    path.write_bytes(data)
    if not pdf_is_valid(path):
        raise OSError(f"generated PDF at {path} failed validation")
    return path, pdf_page_count(data)
