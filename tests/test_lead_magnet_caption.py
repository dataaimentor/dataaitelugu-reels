import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents import lead_magnet

ROOT = Path(__file__).resolve().parents[1]
GENERIC_KEYWORDS = {"AGENTS", "AIDATA", "AIENG", "LLM", "ROADMAP", "MODEL", "MCP", "CLEAN",
                    "SQL", "SPARK", "LAKEHOUSE", "PYTHON", "AIRFLOW", "DBT", "KAFKA",
                    "MLOPS", "RAG", "VECTOR", "ML", "FORMATS"}


def test_specific_keyword_derivation():
    cases = [
        ({"title": "ETL vs ELT Paradigm Shift"}, "ETL"),
        ({"title": "Delta Lake on S3 with PySpark"}, "DELTALAKE"),
        ({"title": "Delta MERGE upserts"}, "DELTAMERGE"),
        ({"title": "Schema Evolution & Partition Pruning Performance"}, "SCHEMA"),
        ({"title": "COUNT Star vs COUNT Column in SQL"}, "COUNTSTAR"),
        ({"title": "SQL joins"}, "SQLJOINS"),
        ({"title": "Parquet vs Avro: compression and schema"}, "PARQUETAVRO"),
        ({"title": "You're adding columns the wrong way"}, "COLUMNS"),
    ]
    for lesson, keyword in cases:
        got = lead_magnet.derive_keyword(lesson)
        assert got == keyword, (lesson, got)
        assert got not in GENERIC_KEYWORDS
        assert re.fullmatch(r"[A-Z0-9]{3,12}", got)


def test_keyword_collision_avoidance():
    lesson = {"title": "ETL vs ELT Paradigm Shift"}
    assert lead_magnet.derive_keyword(lesson, used={"ETL"}) == "ETLELT"
    assert lead_magnet.derive_keyword(lesson, used={"ETL", "ETLELT"}) == "ELT"
    assert lead_magnet.derive_keyword(lesson, used={"ETL", "ETLELT", "ELT"}) == "ETL2"
    # Reserved generic keywords are never issued as specific keywords.
    assert lead_magnet.derive_keyword({"title": "Spark"}) != "SPARK"


def test_generic_fallback_only_when_derivation_fails():
    offer = lead_magnet.reel_offer({"title": "Data Engineering Roadmap"})
    assert offer["specific"] is False and offer["keyword"] == "ROADMAP"
    # The generic mapping itself is unchanged (poller fallback catalog).
    assert lead_magnet.guide_for_lesson({"title": "Delta Lake on S3 with PySpark"})[0] == "SPARK"
    assert lead_magnet.guide_for_lesson({"title": "Parquet vs Avro"})[0] == "FORMATS"


def test_caption_first_line_specific_cta():
    lesson = {"title": "ETL vs ELT Paradigm Shift",
              "id": "data-engineering--m01-t02-data-lifecycle--07"}
    caption = "5x fewer copies with ELT\n\nRaw data lands first.\n\n#etl #elt"
    out = lead_magnet.with_caption_cta(caption, lesson)
    assert out.splitlines()[0] == ("📘 Comment ETL and I'll DM you the free 30-page "
                                   "ETL vs ELT Paradigm Shift Guide PDF.")
    assert out.splitlines()[1] == ""
    assert lead_magnet.with_caption_cta(out, lesson) == out


def test_generic_cta_replaced_by_specific_not_duplicated():
    lesson = {"title": "Delta Lake on S3 with PySpark"}
    caption = ("Hook\n\n📘 Comment SPARK and I'll DM you the free 20-page "
               "Apache Spark and PySpark PDF.\n\n#spark #data")
    out = lead_magnet.with_caption_cta(caption, lesson)
    assert out.splitlines()[0].startswith("📘 Comment DELTALAKE ")
    assert out.count("Comment ") == 1 and "Comment SPARK" not in out
    assert "Hook" in out and "#spark #data" in out
    assert lead_magnet.with_caption_cta(out, lesson) == out


def test_registry_keeps_keyword_stable(tmp_path=None):
    import tempfile
    state = Path(tempfile.mkdtemp())
    lesson = {"title": "ETL vs ELT Paradigm Shift", "id": "data-engineering--m01-t02-data-lifecycle--07"}
    offer = lead_magnet.register_offer(lead_magnet.reel_offer(lesson), lesson, state)
    assert offer["keyword"] == "ETL"
    registry = lead_magnet.load_registry(state)
    assert lead_magnet.reel_offer(lesson, registry)["keyword"] == "ETL"
    # Another lesson deriving ETL is suffixed instead of colliding.
    other = {"title": "ETL pipelines at scale", "id": "lesson--99"}
    offer2 = lead_magnet.register_offer(
        lead_magnet.reel_offer(other, registry), other, state)
    assert offer2["keyword"] != "ETL" and offer2["pdf"] == f"reel-{offer2['keyword'].lower()}.pdf"


def test_reel_pdf_builder_page_count():
    lesson = {"title": "ETL vs ELT Paradigm Shift", "topic_title": "Data Lifecycle",
              "angle": "Why moving transformations downstream matters",
              "key_points": ["ETL transforms before loading",
                             "ELT loads raw data first",
                             "ELT reduces duplication"]}
    offer = lead_magnet.reel_offer(lesson)
    data = lead_magnet.build_reel_pdf(lesson, offer)
    assert data.startswith(b"%PDF-")
    assert lead_magnet.pdf_page_count(data) == offer["pages"] == 30
    assert b"ETL vs ELT Paradigm Shift Guide" in data


def test_lesson20_registry_committed():
    registry = json.loads((ROOT / "state" / "lead_magnets.json").read_text())
    entry = registry["data-engineering--m01-t02-data-lifecycle--07"]
    assert entry == {"keyword": "ETL", "title": "ETL vs ELT Paradigm Shift Guide",
                     "pdf": "reel-etl.pdf", "pages": 30}
    # The promised specific PDF must actually be in the repo for Pages/DM.
    pdf = ROOT / "docs" / entry["pdf"]
    assert lead_magnet.pdf_is_valid(pdf)
    assert lead_magnet.pdf_page_count(pdf.read_bytes()) == entry["pages"]


def test_new_formats_pdf_exists():
    pdf = ROOT / "docs" / "guide-2026-12-18-data-formats-storage.pdf"
    data = pdf.read_bytes()
    assert data.startswith(b"%PDF-")
    assert 28 <= len(re.findall(rb"/Type /Page[^s]", data)) <= 32


def test_spoken_cta_matches_caption_keyword():
    lesson = {"title": "Delta MERGE upserts", "id": "lesson--42"}
    offer = lead_magnet.reel_offer(lesson)
    assert lead_magnet.spoken_cta(lesson, offer) == (
        "Comment DELTAMERGE for the free PDF, and follow @dataaimentor.")
    caption = lead_magnet.with_caption_cta("Hook", lesson, offer)
    assert caption.splitlines()[0].startswith("📘 Comment DELTAMERGE ")


def test_ensure_spoken_cta_appends_and_is_idempotent():
    lesson = {"title": "ETL vs ELT Paradigm Shift", "id": "data-engineering--m01-t02-data-lifecycle--07"}
    script = {"scenes": [
        {"type": "points", "narration": "ELT loads raw data first."},
        {"type": "recap", "narration": "Transform after loading. Keep raw data."}]}
    assert lead_magnet.ensure_spoken_cta(script, lesson) is True
    recap = script["scenes"][-1]["narration"]
    assert recap == ("Transform after loading. Keep raw data. "
                     "Comment ETL for the free PDF, and follow @dataaimentor.")
    assert lead_magnet.ensure_spoken_cta(script, lesson) is False
    assert script["scenes"][-1]["narration"] == recap


def test_ensure_spoken_cta_replaces_stale_keyword():
    lesson = {"title": "Schema Evolution & Partition Pruning", "id": "lesson--09"}
    script = {"scenes": [{"type": "recap", "narration":
              "Evolve schemas additively. Comment ROADMAP for the free PDF."}]}
    assert lead_magnet.ensure_spoken_cta(script, lesson) is True
    recap = script["scenes"][-1]["narration"]
    assert "ROADMAP" not in recap
    assert recap.endswith("Comment SCHEMA for the free PDF, and follow @dataaimentor.")


def test_scriptwriter_prompt_and_validation_carry_spoken_cta():
    prompt = (ROOT / "prompts" / "scriptwriter.md").read_text()
    assert "$spoken_cta" in prompt and "recap narration" in prompt
    src = (ROOT / "agents" / "scriptwriter.py").read_text()
    assert "ensure_spoken_cta" in src and "spoken_cta=lead_magnet.spoken_cta(lesson)" in src


def test_follow_gate_owned_by_content_platform():
    assert lead_magnet.FOLLOW_GATE_OWNER_REPO == "dataaimentor-content-platform"
    assert lead_magnet.FOLLOW_GATE_DEFAULT is True
    assert (ROOT / "COMMENT_TO_DM.md").exists()
    for path in (ROOT / "agents").glob("*.py"):
        src = path.read_text()
        assert "send_private_reply" not in src and "send_message(" not in src, path


def test_produce_and_publish_paths_apply_caption_cta():
    pipeline = (ROOT / "agents" / "pipeline.py").read_text()
    assert "lead_magnet.with_caption_cta(caption" in pipeline
    assert "ensure_reel_pdf" in pipeline
    publisher = (ROOT / "agents" / "publisher.py").read_text()
    assert publisher.index("ensure_caption_cta(dest, item)") < publisher.index(
        '"release", "create"')
    assert "ensure_reel_pdf" in publisher


def test_no_lesson_number_label_anywhere_visible():
    # Headings only: "Lesson 21: X" -> "X", caption line dropped, PDF clean.
    assert lead_magnet.strip_lesson_label(
        "Lesson 21: Data Engineering Overview") == "Data Engineering Overview"
    assert lead_magnet.strip_lesson_label(
        "Welcome to lesson 21: Data Engineering Overview") == \
        "Welcome to Data Engineering Overview"
    lesson = {"title": "Lesson 21: Data Engineering Overview",
              "topic_title": "Lesson 21: Pipelines",
              "id": "lesson--21", "angle": "Lesson 21: why pipelines break",
              "key_points": ["Lesson 21: contracts first"]}
    offer = lead_magnet.reel_offer(lesson)
    assert offer["title"] == "Data Engineering Overview Guide"
    caption = lead_magnet.with_caption_cta(
        "Hook\n\nLesson 21 of Data Engineering\n\n#data", lesson, offer)
    assert "Lesson 21" not in caption
    assert caption.splitlines()[0].endswith(
        "Data Engineering Overview Guide PDF.")
    data = lead_magnet.build_reel_pdf(lesson, offer)
    assert b"Lesson 21" not in data
    assert b"Data Engineering Overview Guide" in data


def test_video_producer_overlay_and_spoken_heading_only():
    from agents import video_producer
    lesson = {"id": "lesson--21", "title": "Lesson 21: Data Engineering Overview",
              "topic_title": "Data Engineering"}
    hook = {"type": "cover", "narration": "Lesson 21: pipelines break quietly.",
            "content": {"title": "Lesson 21: Data Engineering Overview"}}
    script = {"scenes": [{"type": "recap",
                          "narration": "Lesson 21: contracts first.",
                          "content": {"headline": "Lesson 21: Contracts"}}]}
    art = {"design": {}, "scene_files": [], "scene_plan": []}
    plan = video_producer.assemble(lesson, {"number": 21}, "Data Engineering",
                                   hook, script, art, "voice")
    assert plan["title"] == "Data Engineering Overview"
    assert plan["series_label"] == "Data Engineering"
    assert plan["scenes"][0]["content"]["kicker"] == "Data Engineering"
    blob = json.dumps(plan)
    assert "Lesson 21" not in blob


def test_prompts_forbid_lesson_number_labels():
    for name in ("scriptwriter.md", "hook.md", "art_director.md"):
        prompt = (ROOT / "prompts" / name).read_text()
        assert "Never" in prompt and "lesson number" in prompt, name
    assert "$number" not in (ROOT / "prompts" / "scriptwriter.md").read_text()


def test_baked_keyword_never_renamed_on_collision():
    import tempfile
    state = Path(tempfile.mkdtemp())
    first = {"title": "ETL vs ELT Paradigm Shift", "id": "lesson--07"}
    lead_magnet.register_offer(lead_magnet.reel_offer(first), first, state)
    # A second produced reel whose spoken CTA already says ETL keeps ETL
    # (caption == spoken); it must not steal the first lesson's entry.
    baked = {"keyword": "ETL", "title": "ETL Pipelines Guide", "pdf": "reel-etl.pdf",
             "pages": 30, "lesson_id": "lesson--99", "specific": True}
    other = {"title": "ETL pipelines at scale", "id": "lesson--99"}
    out = lead_magnet.register_offer(baked, other, state, allow_rename=False)
    assert out["keyword"] == "ETL" and out["pdf"] == "reel-etl.pdf"
    registry = lead_magnet.load_registry(state)
    assert registry["lesson--07"]["keyword"] == "ETL"
    assert "lesson--99" not in registry
    # Preview (dry-run) resolves identically without writing.
    assert lead_magnet.preview_register(baked, other, state,
                                        allow_rename=False)["keyword"] == "ETL"


def test_generic_offer_never_registered():
    import tempfile
    state = Path(tempfile.mkdtemp())
    lesson = {"title": "Dynamic Task Mapping", "id": "lesson--11"}
    generic = lead_magnet.generic_offer(lesson)
    assert generic["specific"] is False
    out = lead_magnet.register_offer({**generic, "lesson_id": "lesson--11"}, lesson, state)
    assert out["keyword"] == generic["keyword"]
    assert lead_magnet.load_registry(state) == {}


def test_ensure_reel_pdf_regenerates_corrupt_file(tmp_path=None):
    import tempfile
    root = Path(tempfile.mkdtemp())
    (root / "docs").mkdir()
    (root / "docs" / "reel-etl.pdf").write_bytes(b"not a pdf")
    lesson = {"title": "ETL vs ELT Paradigm Shift", "id": "lesson--07"}
    offer = lead_magnet.reel_offer(lesson)
    path, pages = lead_magnet.ensure_reel_pdf(root, lesson, offer)
    assert pages == 30 and lead_magnet.pdf_is_valid(path)
