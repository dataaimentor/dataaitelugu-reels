# Shared memory

What one agent learns, the next agent can recall (`agents/memory.py`). One JSON record per line, one file per kind:

| File | Written by | Read by |
| --- | --- | --- |
| `qa_lesson.jsonl` | Video QA (on rejection), Flow Monitor | Scriptwriter, Art Director |
| `audience_insight.jsonl` | Engagement Analyst | Scriptwriter, Hook Specialist |
| `hook_result.jsonl` | Engagement Analyst | Hook Specialist |
| `fact.jsonl` | Research Agent, after Copyright Guard approval | Scriptwriter |
| `taught.jsonl` | Publisher | Scriptwriter (so lessons don't repeat) |
| `style_rule.jsonl` | You, Flow Monitor | every creative agent, always first |

Each agent recalls at most 5 records and about 600 tokens (`config/pipeline.json` -> `memory`). Records expire (facts 30 days, QA lessons 60, insights 45); near-duplicates refresh the existing record instead of adding one.

Add a rule by hand: `python -m agents.cli memory remember "Never open with a question twice in a row" --kind style_rule`
Search: `python -m agents.cli memory recall "OCR flow scene"`. To forget something, delete its line in a pull request.
