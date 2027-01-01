# Confirmed-folder publishing (@dataaitelugu carousels + Sunday recap)

Daily automation for Sai Pavan's Google Drive **Data AI Telugu / Confirmed**
content: Mon–Sat carousel, Sunday recap image, 8:00 AM IST on @dataaitelugu,
exact captions from each week folder's `PUBLISH_DETAILS.txt`. This is
separate from the reel pipeline (`publish.yml`, `AUTO_PUBLISH` — stays off).

Workflow: `.github/workflows/confirmed-publish.yml` ·
Script: `agents/confirmed_publish.py` · Dedupe: `state/confirmed_publish_state.json`

| IST | UTC cron | What runs |
|---|---|---|
| 7:30 AM | `0 2 * * *` | Prep/check: find + validate today's item, publish nothing |
| 8:00 AM | `30 2 * * *` | Publish (only if `CONFIRMED_AUTO_PUBLISH=true`) |
| 9:00 AM | `30 3 * * *` | Retry, only if today's item is not live |
| 10:00 AM | `30 4 * * *` | Final retry, only if today's item is not live |

GitHub cron can start a few minutes late; that is normal.

## How it works

1. Reads Confirmed week folders via a Google **service account** (read-only),
   matches today's item by the date in `PUBLISH_DETAILS.txt` (future
   Week 6, 7, … folders are picked up automatically), downloads the ZIP/PNG,
   validates slide count, order, dimensions and caption (POSTING NOTE/music
   sections are excluded; Instagram music and true collaborator invites are
   not available via the API and are never faked — recaps use `user_tags`
   for @dataaimentor/@dataainews, falling back to caption @mentions if Meta
   rejects the tags).
2. Instagram's API needs a public `image_url`, so on a real publish run
   **that day's slides only** are committed to `confirmed-assets/<date>/`
   in this public repo and served via raw GitHub URLs. Future weeks and
   captions are never committed. Prep and dry runs commit nothing.
3. Publishes via the existing `META_ACCESS_TOKEN` / `META_IG_USER_ID`
   secrets (same ones the reel publisher uses). Dedupe: state file first,
   then a recent-media caption check before publishing, and the same check
   again if `media_publish` errors after possibly succeeding — the same
   item is never posted twice. Ep01 (2027-01-01) is pre-seeded in state.
4. Failure = non-zero run (GitHub emails the owner) + one open issue per
   failed date naming the run; the log states the exact reason.

## One-time setup (owner only; never paste secrets in chat)

Already present in this repo: `META_ACCESS_TOKEN`, `META_IG_USER_ID`.

1. **Google Cloud service account** (free): console.cloud.google.com →
   create/select a project → APIs & Services → enable **Google Drive API** →
   IAM & Admin → Service Accounts → create one (no roles needed) → Keys →
   Add key → JSON. Note its email (`...@....iam.gserviceaccount.com`).
2. **Share Drive**: in Google Drive, share the **Confirmed** folder with
   that service-account email as **Viewer**.
3. **GitHub secret**: repo Settings → Secrets and variables → Actions →
   New repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` = the full contents
   of the downloaded JSON key file.
4. **GitHub variable**: same page, Variables tab → `DRIVE_CONFIRMED_FOLDER_ID`
   = the Confirmed folder id (the part after `/folders/` in its Drive URL).
5. **Dry run**: Actions → "Confirmed carousel publish" → Run workflow →
   `dry_run` checked (default). It must log today's item, slide count and
   caption length, and post nothing. A missing secret/variable fails with
   a message naming exactly what to set.
6. **Cutover** (only when ready, see below): add repo variable
   `CONFIRMED_AUTO_PUBLISH` = `true`.

## Cutover plan (avoid double posts)

1. Finish setup above; dry run green.
2. Pick the first GitHub live day. That morning, **disable the Muse
   schedule's publish/retry jobs** (or let GitHub publish first at 8:00 and
   Muse's duplicate check will see it live — safest is Muse off first).
3. Either set `CONFIRMED_AUTO_PUBLISH=true` the night before, or on the day
   run the workflow manually with `dry_run` **off** and `confirm` = `POST`.
4. Verify the post on @dataaitelugu and the permalink recorded in
   `state/confirmed_publish_state.json`. Then leave
   `CONFIRMED_AUTO_PUBLISH=true`; retries and failure issues handle the rest.

To stop automation: set `CONFIRMED_AUTO_PUBLISH` to anything but `true`
(prep/check still runs and reports; nothing publishes).

## Manual runs

Actions → "Confirmed carousel publish" → Run workflow:
`dry_run` (default on), optional `date` override `YYYY-MM-DD`,
`confirm=POST` + dry run off = publish that date once even while the gate
is off. Dedupe still applies.
