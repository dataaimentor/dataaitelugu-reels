# Data AI Telugu — Tinglish reel studio (@dataaitelugu)

Copied from the guides repo's agent pipeline and changed for Telugu students:
Data & AI explained in Tinglish (Telugu explanations, English terms and screens),
spoken in Sathwik's cloned voice, posted to @dataaitelugu through Meta's Graph API.

| Agent | Does |
|---|---|
| Content Strategist | Picks each reel's pillar for follower growth and agency credibility, and learns from results (`agents/content_strategist.py`) |
| Trend Scout | Watches the accounts in `config/trend_accounts.json`; finds posts that beat their usual reach, as topic ideas only |
| Curriculum Architect | Picks the month's domain and designs its full course (modules → topics) |
| Topic Scout | Keeps the lesson backlog full |
| Lesson Planner | Topic → subtopics → reel-sized lessons |
| Supervisor | Gives each reel a series: **Day N/100 challenge** or **Tinglish explainer**, alternating (`agents/series.py`); hand-offs, revisions, health |
| Scriptwriter | Beat-by-beat script. Every line twice: `narration` (Roman Tinglish, the captions) and `say` (Telugu script, for the voice) |
| Hook Specialist | 12 openings across 18 hook patterns from the playbook, scored, deduplicated; Day N/100 badge on challenge covers |
| Art Director | Visual brief and design spec; all on-screen text in English |
| Video Producer | Voice (IndicF5 in your voice → Kokoro) + varied human pauses + self-made BGM and sound cues + Playwright frames + FFmpeg → 1080×1920 MP4. `story` scenes draw our own 2D cast from config/characters.json (raju/amma/kirana_uncle/priya from assets/characters/*.svg, same look every series) in kirana/home/chai/bus/classroom/office settings, faces from the scene emotion, speaker's mouth following the voice |
| Video QA | Layout, frames, logo, OCR, loudness, speech length per scene, natural delivery (pitch movement, pauses), BGM under the voice, Telugu transcript (advisory), vision review |
| Publisher | Next approved reel → Meta Graph API → Instagram; keeps a copy in `archive/` |
| DM responder | Sends the reel's free PDF to anyone who comments its keyword |
| Engagement Analyst | Reads @dataaitelugu metrics from the Graph API, scores hooks and formats |

## What the reels are about (`config/pipeline.json` → `pillars`)

The main motivation is building a startup like an AI agency: the channel grows a
Telugu-region audience that trusts us, so they come to the agency when it starts
delivering. Content may go beyond Data & AI. No fixed schedule or topic list: each reel is one pillar,
and the planner keeps the mix near the weights, then nudges them by what actually performs.

| Pillar | Weight | What |
|---|---|---|
| `concept_everyday` | 0.35 | A Data & AI / everyday-tech term told as a tiny story with our cast (raju, amma, kirana_uncle, priya — config/characters.json + assets/characters/*.svg, Figma dataaitelugu-cast) |
| `local_business` | 0.35 | One Telugu business type, one real problem, a simple AI fix, one soft line that we build AI solutions and products. No prices, client stories or claims |
| `ai_news` | 0.15 | Fresh AI story (Hacker News, last 4 days): funny hook, stickers and reaction sounds, facts from the source (credited in the caption), one debate question |
| `trend_remake` | 0.15 | Startup/business lessons + everyday tech stories in story form (trending topics remade with our own angle/words also fit); never their words, footage, audio, caption or name |

If a pillar has nothing ready (no news, empty watch list), the slot falls back to the curriculum.
Add accounts to learn from in `config/trend_accounts.json` (needs a `unified_login` or `facebook_login` token).

## Sound and expression

- Every scene has a mood (`excited`, `surprised`, `curious`, `calm`, `serious`); the script must use
  at least two. Kokoro's pace and every engine's pace and loudness follow it.
  IndicF5 copies the delivery of its reference clip, so optional per-mood clips
  (`VOICE_REF_B64_EXCITED` + `VOICE_REF_TEXT_EXCITED`, and so on) make an excited line sound excited.
  Video QA measures the loudness movement (`voice_expressive`, advisory) besides pitch and pauses.
- Meme touch, all made here (`engine/sfx.py`): reaction stickers that pop in on screen and seven
  reaction sounds (`faah`, `boom`, `fail`, `ding`, `boing`, `scratch`, `whoosh`) played in the pause after
  a punchline, at most three each per reel. A CC0 file can replace a sound: put it in `assets/sfx/<tag>/`
  and list it in `assets/sfx/LICENSES.md`. Instagram's own trending audio cannot be added through the API.

## Language rules (`engine/tinglish.py`, `prompts/style_bible.md`)

- Topic names, technical terms and everything on screen: English.
- Explanations and small examples: Telugu, inside Telugu sentences ("Pipeline ante data ni…").
- `say` is Telugu script only (English terms in Telugu letters, numbers in words), because
  IndicF5 only reads Indian scripts. The checks reject a scene without it, a `say` with Latin
  letters or digits, and a narration that is plain English.
- The keyword CTA is spoken in both: "Free PDF kavalante ETL ani comment cheyyandi…" and the
  Telugu-script twin with the keyword spelled letter by letter.

## Voice (`engine/tts.py`, `engine/voice_cli.py`)

One engine per reel, the first that voices every scene (Chatterbox was removed: it did not sound like him):

1. **IndicF5** (AI4Bharat, MIT, gated on Hugging Face) reads `say` in the reference voice.
2. **Kokoro** (Apache-2.0) reads `say` through espeak-ng Telugu phonemes with a Hindi voice.

`VOICE_ENGINES` (variable) changes the order. The reference clip comes from the
`VOICE_REF_B64` secret and its exact words from `VOICE_REF_TEXT`; swap both to change the voice.
The **Voice check** workflow voices two sample lines with every engine, prints the reference
clip's transcript, scores each result and uploads the WAVs to listen to.

## Setup

Secrets (Settings → Secrets and variables → Actions):

| Secret | What |
|---|---|
| `META_ACCESS_TOKEN` | Token for the @dataaitelugu professional account (same kind as content-platform's) |
| `META_IG_USER_ID` | Numeric Instagram account id of @dataaitelugu (not the username) |
| `VOICE_REF_B64` | Base64 of a 10-15 s clip of the voice (under GitHub's 48 KB secret limit) |
| `VOICE_REF_TEXT` | Exact words of that clip, in Telugu script (the Voice check prints a draft) |
| `VOICE_REF_B64_EXCITED`, `VOICE_REF_TEXT_EXCITED` (also `SURPRISED`, `CURIOUS`, `CALM`, `SERIOUS`) | Optional: a 10-15 s clip read in that mood, and its words |
| `FREELLMAPI_BASE_URL`, `FREELLMAPI_API_KEY` | Optional: your self-hosted FreeLLMAPI (OpenAI-compatible, e.g. `https://host/v1`, model `auto`). Tried first by every text agent; if it is missing, down, slow (90 s) or refuses the key, the agents use the direct keys below |
| `TAVILY_API_KEY` | Optional: extra news and research search |
| `HF_TOKEN` | Hugging Face token with access to ai4bharat/IndicF5 |
| `GROQ_API_KEY`, `NVIDIA_API_KEY`, `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`, `MISTRAL_API_KEY`, `SAMBANOVA_API_KEY`, `GEMINI_API_KEY`, `ZAI_API_KEY`, `OPENROUTER_API_KEY` | Free model keys, same as guides; any missing one is skipped |

Variables:

| Variable | What |
|---|---|
| `PIPELINE_ENABLED=true` | Turns on the nightly produce, monitor, curriculum and engagement schedules |
| `AUTO_PUBLISH=true` | Turns on the three daily posts (9:00 AM / 2:30 PM / 7:30 PM IST). Leave off until a test reel is approved |
| `DM_ENABLED=true` | Turns on the hourly keyword DMs |
| `META_LOGIN_FLOW` | `unified_login` (default), `facebook_login` or `instagram_login` |
| `PUBLIC_MEDIA_BASE_URL` | Only for `instagram_login`: a public URL that serves `archive/` (the repo's raw URL once public) |

Workflow permissions: Settings → Actions → read and write. Run **Check Instagram connection**
(read only) after adding the Meta secrets, **Voice check** after adding the voice secrets, then
**Produce reels** once by hand.

## Workflows

| Workflow | When | What |
|---|---|---|
| `produce.yml` | 02:10 IST nightly (with `PIPELINE_ENABLED`), or on demand | Plan → parallel reel jobs → buffer |
| `publish.yml` | 9:00 AM, 2:30 PM and 7:30 PM IST — 3/day (with `AUTO_PUBLISH`) | Posts the next approved reel; a manual run is a dry run by default |
| `comment-dm.yml` | Hourly (with `DM_ENABLED`) | Keyword comment → private reply with the PDF |
| `voice-check.yml` | Manual | Hear every voice engine |
| `check-instagram.yml` | Manual | Which account the token reaches |
| `curriculum.yml`, `monitor.yml`, `engagement.yml`, `pipeline-recovery.yml`, `tests.yml` | As in guides | |

## Local

    pip install -r requirements.txt && python -m playwright install chromium
    python -m unittest discover -s tests -t .
    AGENT_LLM=fake VOICE_ENGINES=kokoro python -m agents.cli plan --count 1

## Setup check

Actions > **Setup check** > Run workflow. It lists which secrets are set (never their values), checks the Instagram token and its permissions, IndicF5 access with HF_TOKEN, every model key, and the voice clip. It posts nothing.

## Sample reel

Actions > **Sample reel (not posted)** > Run workflow renders one 10-second reel in your cloned voice (IndicF5 with the VOICE_REF_B64 secret), runs Video QA and attaches the MP4 to the run under Artifacts. It posts nothing.
