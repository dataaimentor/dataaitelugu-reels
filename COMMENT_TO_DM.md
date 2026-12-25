# Comment-to-DM + follow gate (guides lesson Reels)

Guides has **no poller and sends no DMs**. Comment-to-DM delivery for lesson
Reels is handled by the **dataaimentor-content-platform** repo, behind its
follow gate. This file is the integration contract; lesson format is
otherwise unchanged.

## What guides guarantees (every lesson)

- **Specific keyword per lesson**, derived from the lesson title/topic
  (ETL vs ELT -> `ETL`, Delta MERGE -> `DELTAMERGE`), collision-checked
  against the generic catalog keywords (ROADMAP/SPARK/...) and the registry
  of already-issued keywords (`state/lead_magnets.json`, lesson_id -> offer;
  keeps a lesson's keyword stable across produce/publish). Generic catalog
  is fallback only when derivation fails.
- **Specific PDF per lesson**: 30 pages built from the lesson/script at
  `docs/reel-<keyword>.pdf`, served at
  https://dataaimentor.github.io/guides/reel-<keyword>.pdf
  (produce finalize builds it, collect lands/regenerates it in `docs/` and
  registers the keyword, `commit_state.sh` commits `docs/reel-*.pdf` +
  registry with the buffer state). The publisher is the final gate: it
  generates/verifies the PDF before the caption promises it, and if that
  fails the caption falls back to the generic catalog offer whose PDF
  exists - a missing specific PDF is never silently promised. Once the
  spoken CTA is baked, the keyword is never renamed on a registry
  collision (caption == spoken == DM keyword). Publisher dry runs validate
  the caption rewrite + PDF/registry resolution without writing anything.
- **Caption line 1** is exactly one ask:
  `📘 Comment KEYWORD and I'll DM you the free 30-page <Lesson Title> Guide PDF.`
  Produce (`agents/pipeline.py` `with_caption_cta`) and publish
  (`agents/publisher.py` `ensure_caption_cta` before the Release Zapier
  posts from) both apply it; generic/stale asks are replaced, idempotent.
- **Spoken CTA**: recap narration ends
  "Comment KEYWORD for the free PDF, and follow @dataaimentor." with the
  same keyword as the caption. The scriptwriter prompt asks for the exact
  sentence; `lead_magnet.ensure_spoken_cta` in script validation
  appends/fixes it deterministically if missing or stale.

## What content-platform does (follow gate, default on)

`comment_to_pdf.yml` runs its poller every 15 minutes over recent
@dataaimentor posts (lesson Reels included; resolution: per-Reel registry ->
`dataaimentor.github.io/guides/reel-<keyword>.pdf` pattern -> generic
catalog). With `FOLLOW_GATE=true` (default):

1. Keyword comment -> one private reply, "Send me the access" quick reply,
   **no PDF link** (state `pending_access`).
2. Tap -> opens Meta's 24-hour messaging window + User Profile consent ->
   `is_user_follow_business` check.
3. Following -> that lesson's PDF DM. Not following -> follow prompt
   (Visit Profile / I'm following ✅), re-checked on every tap until they
   follow.
4. Profile field unavailable -> ask once, then deliver on the tap
   (`fallback_used` logged); nobody is stranded.

`FOLLOW_GATE=false` in content-platform is the only direct-PDF path; the
hosted webhook there routes through the same gate state machine. Nothing in
this repo can bypass the gate: there is no DM-sending code here
(`send_private_reply` / `send_message` do not exist in guides).
