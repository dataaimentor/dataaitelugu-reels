"""Build lead-magnet PDFs into docs/ (served by GitHub Pages).

Default: the generic Data Formats and Storage Guide (keyword FORMATS) from
PAGES below. Per-reel mode builds the specific PDF for one lesson reel:

    python scripts/build_lead_magnet_pdf.py --reel \
        --title "ETL vs ELT Paradigm Shift" --topic "Data Lifecycle" \
        --angle "Why moving transformations downstream matters" \
        --key-point "..." --key-point "..."

which derives the keyword (ETL), writes docs/reel-etl.pdf (30 pages) and
registers it in state/lead_magnets.json when --lesson-id is given. The
produce/publish pipeline does this automatically (agents/lead_magnet.py);
this CLI is for pre-generating a buffered reel's PDF ahead of publish.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agents import lead_magnet

TITLE = "Data Formats and Storage Guide"
SUBTITLE = "CSV, JSON, Parquet, Avro and the storage decisions behind fast, cheap pipelines"
OUT = Path(__file__).resolve().parents[1] / "docs" / "guide-2026-12-18-data-formats-storage.pdf"

# (heading, [paragraphs / "- bullet" lines]) -- one entry per page after cover+contents.
PAGES = [
 ("Why format choice is a cost decision", ["Every pipeline pays for its format three times: when data is written, when it is stored, and every time it is read. A format that is convenient at ingestion can quietly tax every query for years.", "- Read/write latency differs by an order of magnitude between row text and columnar binary formats.", "- Schema enforcement varies: some formats carry a schema, others leave it to guesswork downstream.", "- Compression decides storage cost and scan cost at the same time.", "Rule of thumb: optimise the format for the most frequent reader, not the first writer."]),
 ("The format landscape at a glance", ["Row-oriented text: CSV, JSON lines. Human readable, streamable, weak typing.", "Row-oriented binary: Avro, Protobuf. Compact, schema-first, built for events and RPC.", "Columnar binary: Parquet, ORC. Built for analytics scans over few columns and many rows.", "Table formats: Delta Lake, Iceberg, Hudi. A transaction log and metadata layer on top of Parquet files.", "Pick by access pattern first, ecosystem second, habit never."]),
 ("CSV: still everywhere, still dangerous", ["CSV has no types, no schema, no standard quoting, and no null representation. Every reader guesses.", "- Dates, leading zeros and large integers are silently mangled by inference.", "- Embedded commas and newlines break naive split-based parsers.", "- Use CSV only at system boundaries: exports, uploads, spreadsheets.", "If CSV must land in a lake, land it raw and convert to Parquet in the first transform."]),
 ("JSON and JSON Lines", ["JSON carries nested structure and self-describing keys, which makes it ideal for APIs and events.", "- Prefer JSON Lines (one object per line) for data: streamable, appendable, splittable.", "- A single giant JSON array cannot be streamed or parallelised.", "- Keys repeat on every record, so files are large; compress with gzip or zstd for transport.", "Validate inbound JSON against a JSON Schema at the edge and fail fast with a useful error."]),
 ("Reading CSV vs JSON with pandas", ["df = pd.read_csv('data.csv', dtype={'id': 'string'}, parse_dates=['event_date'])", "df = pd.read_json('data.jsonl', lines=True)", "- Always pass explicit dtypes; inference is a bug factory.", "- Specify orient='records' for array JSON, lines=True for JSON Lines.", "- Normalise missing values in one place so CSV blanks and JSON nulls mean the same thing.", "For anything beyond a few hundred MB, switch to Polars, DuckDB or Spark and read Parquet instead."]),
 ("Schema validation for JSON payloads", ["A contract at ingestion is cheaper than a cleanup job every week.", "- Publish a versioned JSON Schema per event type.", "- Validate in the ingestion function; reject or quarantine failures with the error detail.", "- Store validated payloads in a raw zone for audit and replay.", "- Treat additive optional fields as compatible; removing or retyping fields is a breaking change.", "Schema registries (Confluent, Glue) automate compatibility checks for Avro and JSON Schema."]),
 ("Parquet: the analytics default", ["Parquet stores columns separately, with statistics and dictionary encoding per column chunk.", "- Queries read only the columns they need: wide tables stop being expensive.", "- Min/max statistics let engines skip whole row groups (predicate pushdown).", "- Snappy compression is the usual default; zstd often wins on ratio for cold data.", "- Schema lives in the file footer; readers can evolve it within limits.", "If data is immutable and analytic-heavy, Parquet is the default answer."]),
 ("Avro: the streaming default", ["Avro is row-oriented binary with the schema stored alongside the data.", "- Whole-record reads are fast, which suits event consumers.", "- Schema evolution rules (defaults, aliases) are first-class and registry-friendly.", "- Splittable with sync markers, so batch jobs can parallelise it too.", "Use Avro on the wire and in Kafka; convert to Parquet for the lakehouse."]),
 ("Parquet vs Avro, head to head", ["Access pattern: Parquet for scans over subsets of columns; Avro for whole records.", "Schema: both embed it; Avro registries enforce compatibility, Parquet relies on reader discipline.", "Compression: Parquet wins on repeated column values; Avro is smaller than JSON but larger than Parquet for analytics.", "Ecosystem: Spark, DuckDB, BigQuery and Snowflake all read Parquet natively.", "Many production systems use both: Avro in streaming, Parquet at rest."]),
 ("Compression codecs that matter", ["Snappy: fast, moderate ratio. The Parquet default for hot data.", "zstd: better ratio at similar speed; great for cold and warm tiers.", "gzip: ubiquitous but slow and not splittable in plain form; avoid for lake files.", "LZ4: very fast, modest ratio; good for intermediate shuffle data.", "- Measure with your data: codec choice interacts with column cardinality.", "Never compress already-compressed payloads (images, encrypted blobs)."]),
 ("Partitioning: pruning before reading", ["Partitioning splits a dataset into directories by column values, e.g. event_date=2026-12-18/region=eu.", "- Partition on columns queries actually filter by, with moderate cardinality.", "- Date is the classic first partition; region or tenant can be second.", "- Too many partitions create the small-files problem and slow listing.", "df.write.partitionBy('event_date', 'region').parquet('s3://lake/fact/')", "Partition pruning only helps if queries filter on the partition columns."]),
 ("The small-files problem", ["Thousands of tiny files turn every scan into a metadata and listing exercise.", "- Causes: streaming micro-batches, over-partitioning, frequent appends.", "- Symptoms: slow query planning, driver memory pressure, high request costs.", "- Fixes: compaction jobs, OPTIMIZE / rewrite_data_files, larger write batches.", "Target file sizes around 128 MB to 1 GB for analytics datasets."]),
 ("Object storage vs columnar warehouse", ["Object stores (S3, GCS, ADLS) keep immutable files cheaply; warehouses add indexes, caching and governance.", "- Lakehouse table formats close much of the gap with ACID commits on object storage.", "- One schema change in raw S3 can break every downstream reader without a table format guardrail.", "- Warehouses still win on concurrency, point lookups and managed performance.", "Choose per workload; most estates end up with both."]),
 ("Table formats: Delta, Iceberg, Hudi", ["A table format adds a transaction log over Parquet files: atomic commits, time travel, schema evolution.", "- Delta MERGE upserts can run up to ten times faster than full-table overwrite.", "- Iceberg brings hidden partitioning and partition evolution.", "- Hudi specialises in incremental upserts and change capture.", "Any of the three beats hand-rolled file management once updates or deletes appear."]),
 ("Schema evolution without tears", ["Additive changes are safe: new nullable columns, new optional fields with defaults.", "- Renames and type widening need format support and reader upgrades first.", "- Never reuse a column name for a different meaning.", "- Version the contract, announce breaking changes, dual-write during migration.", "Test evolution in CI: write with the old schema, read with the new one, and vice versa."]),
 ("Data types that survive the trip", ["Timestamps: store UTC, keep the timezone explicit, beware second vs millisecond precision.", "- Decimals for money; floats for measurements. Never floats for currency.", "- Strings for IDs: leading zeros and plus signs are real.", "- Integers widen safely; narrowing silently overflows.", "Agree the type map between producer, format and warehouse before the first file lands."]),
 ("Nested data: structs, arrays, maps", ["JSON and Avro nest naturally; Parquet supports nested types but engines vary in ergonomics.", "- Flatten hot fields used in filters and joins.", "- Keep genuinely variable payloads as a JSON string column plus extracted typed columns.", "- Arrays of structs are powerful for line items; document the grain clearly.", "If every query explodes the same array, model it as its own table."]),
 ("Choosing format by use case", ["API payloads and webhooks: JSON, validated against a schema.", "- Kafka events: Avro or Protobuf with a registry.", "- Analytics lake: Parquet under Delta or Iceberg.", "- ML feature snapshots: Parquet, partitioned by date.", "- Human handoff: CSV or Excel, generated from the governed table, never the source of truth.", "Write the decision down with the workload it serves; revisit when the workload changes."]),
 ("Migrating CSV pipelines to JSON/Parquet", ["Map CSV columns to typed fields first; the type map is the real migration.", "- Introduce schema versioning from day one.", "- Update downstream parsers to tolerate optional fields.", "- Dual-run and reconcile row counts and checksums before cutover.", "- Benchmark I/O to verify no regressions in cost or latency.", "Keep the raw CSV landing zone during migration so you can replay."]),
 ("Broken schema incident playbook", ["Symptom: consumer throws MissingFieldException after a producer deploy.", "- Root cause is usually a required field added without registry compatibility.", "- Fix: register the new schema version, enable backward compatibility, redeploy consumers.", "- Prevention: CI compatibility checks and contract tests on producers.", "Quarantine bad records with the raw payload; never drop them silently."]),
 ("Performance checklist for scans", ["- Filter on partition columns; check the plan actually prunes.", "- Select only needed columns; columnar formats reward restraint.", "- Sort or cluster by frequent filter columns inside partitions.", "- Watch file sizes and counts per partition.", "- Cache only when the same data is scanned repeatedly in one job.", "Measure bytes scanned, not just seconds: bytes are the bill."]),
 ("Cost checklist for storage", ["- Compress cold data with zstd; lifecycle-tier to infrequent access or archive.", "- Expire raw landing data on a schedule once curated tables exist.", "- Deduplicate before storage, not after.", "- Track cost per dataset and per team; untagged buckets grow forever.", "The cheapest byte is the one you never wrote."]),
 ("Governance: catalogues and contracts", ["A catalogue entry per dataset: owner, schema, freshness, retention, classification.", "- Data contracts make producer changes visible before they break consumers.", "- Lineage from format conversion jobs explains where numbers came from.", "- PII in raw JSON needs masking before it reaches analytics zones.", "Governance is a format decision too: untyped files cannot carry policy."]),
 ("Worked example: events to lakehouse", ["1. Webhook receives JSON, validates against schema v3, lands raw JSON Lines in S3.", "2. Streaming job reads Avro from Kafka, deduplicates on event_id.", "3. Hourly compaction writes Parquet partitioned by event_date into a Delta table.", "4. dbt models build curated marts; BI queries prune by date and read 3 of 60 columns.", "Result: replayable raw data, cheap scans, and schema changes that fail in CI, not in production."]),
 ("Interview questions on formats", ["Why is Parquet faster than CSV for analytics? Column pruning, statistics, compression.", "When would you choose Avro over Parquet? Whole-record streaming with registry-enforced evolution.", "What breaks when a producer adds a required field? Old consumers; fix with defaults and compatibility modes.", "How do you fix small files? Compaction, larger batches, fewer partitions.", "Prepare one production story per answer; specifics beat definitions."]),
 ("Common mistakes to avoid", ["- Storing the only copy of data as CSV exports.", "- Partitioning by a high-cardinality ID.", "- Letting schema inference decide types in production jobs.", "- Compressing with gzip and wondering why scans cannot parallelise.", "- Mixing timezones inside one timestamp column.", "Each of these is cheap to prevent and expensive to unwind."]),
 ("Decision matrix", ["Immutable + analytic-heavy -> Parquet (Delta/Iceberg).", "Streaming events + evolving schema -> Avro/Protobuf + registry.", "External API + human debugging -> JSON with schema validation.", "Spreadsheet handoff -> CSV generated on demand.", "Point lookups + transactions -> relational database, not files.", "When unsure, prototype with Parquet for reads and JSON Lines for landing; both convert easily."]),
 ("Your 7-day practice plan", ["Day 1: convert a CSV dataset to Parquet and compare size and query time in DuckDB.", "Day 2: validate JSON payloads against a schema you write.", "Day 3: partition a dataset by date and prove pruning in the query plan.", "Day 4: simulate a schema change and make old and new readers both work.", "Day 5: compact small files and measure the difference.", "Day 6: build the events-to-lakehouse example end to end.", "Day 7: write your format decision matrix for your current project."]),
 ("Cheat sheet", ["CSV: boundary only. JSON Lines: landing and APIs. Avro: streaming. Parquet: analytics.", "Partition on filter columns, moderate cardinality, files 128 MB-1 GB.", "Snappy for hot, zstd for cold, avoid plain gzip in the lake.", "Additive schema changes only; version everything.", "Comment FORMATS on @dataaimentor reels to get this guide by DM."]),
]

def build():
    assert 28 <= len(PAGES) + 2 <= 32, len(PAGES) + 2
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(lead_magnet.build_pdf(TITLE, SUBTITLE, PAGES, "FORMATS"))
    print(f"wrote {OUT} ({len(PAGES) + 2} pages)")


def build_reel(args):
    lesson = {"title": args.title, "topic_title": args.topic, "angle": args.angle,
              "key_points": args.key_point, "id": args.lesson_id,
              "scenario": args.scenario, "code_hint": args.code_hint}
    registry = lead_magnet.load_registry()
    offer = lead_magnet.reel_offer(lesson, registry)
    if args.keyword:
        offer = {**offer, "keyword": args.keyword.upper(),
                 "pdf": f"reel-{args.keyword.lower()}.pdf", "specific": True}
    if args.lesson_id:
        offer = lead_magnet.register_offer(offer, lesson)
    root = Path(__file__).resolve().parents[1]
    path = root / "docs" / offer["pdf"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(lead_magnet.build_reel_pdf(lesson, offer))
    print(f"wrote {path} ({offer['pages']} pages, keyword {offer['keyword']}, "
          f"{lead_magnet.PAGES_URL}/{offer['pdf']})")
    print(lead_magnet.caption_cta(lesson, offer))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reel", action="store_true", help="build a per-reel PDF")
    ap.add_argument("--title", default="")
    ap.add_argument("--topic", default="")
    ap.add_argument("--angle", default="")
    ap.add_argument("--key-point", action="append", default=[])
    ap.add_argument("--scenario", default="")
    ap.add_argument("--code-hint", default="")
    ap.add_argument("--lesson-id", default="")
    ap.add_argument("--keyword", default="", help="override derived keyword")
    args = ap.parse_args()
    build_reel(args) if args.reel else build()
