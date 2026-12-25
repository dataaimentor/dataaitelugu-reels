# Data AI Mentor — agentic reel studio (@dataaimentor)

Ten agents, all on open-weight models, run a never-ending course on Instagram:
one domain per month, two reels a day, each reel reviewed frame by frame before
it is published.

| Agent | Does |
|---|---|
| Curriculum Architect | Picks the month's domain and designs its full course (modules → topics); extends it with new seasons; adds new domains when all are taught |
| Topic Scout | Keeps the lesson backlog full — the loop never runs dry |
| Lesson Planner | Topic → subtopics → reel-sized lessons: concept, code walkthrough, real project, client scenario, complex problem, ad-hoc incident |
| Scriptwriter | Beat-by-beat script: what is said and what is shown |
| Hook Specialist | Six openings in different patterns, scored, deduplicated against recent hooks |
| Art Director | Writes the visual brief and the design spec (layout, palette, type, motion); variety enforced in code |
| Video Producer | Kokoro voice-over + Playwright frames + FFmpeg → 1080×1920 MP4 |
| Video QA | Container, layout (live DOM), black/frozen frames, logo match, OCR, loudness, Whisper transcript vs script, scene sync, vision-model review; sends failures back for revision |
| Publisher | Oldest approved reel → GitHub Release → existing Zapier zap → Instagram; keeps a copy in `archive/` |
| Supervisor | Pre-flight, hand-offs, revision routing, collection, health audit and alerts |

## Models (free and open-weight only)

`config/pipeline.json` lists every model; `agents/llm.py` refuses anything outside open-weight
families. Each step walks its chain until one provider answers; a provider without a key is skipped.

| Step | Chain (all free tiers, open-weight models) |
|---|---|
| Text agents | Groq gpt-oss-120b → Cloudflare gpt-oss-120b → Groq gpt-oss-20b → OpenRouter free (gpt-oss, then any free open model) → Cloudflare Llama 3.3 70B → GitHub Models Llama 3.3 / DeepSeek V3 |
| Vision QA | GitHub Models Llama 4 Maverick → Cloudflare Llama 4 Scout → OpenRouter free vision → GitHub Llama 4 Scout (deterministic checks still gate if all are down) |
| Scene art | Cloudflare FLUX.1 schnell → Hugging Face FLUX.1 schnell → no art (design background) |
| Voice / speech check | Kokoro-82M and faster-whisper, on the runner |

The presenter in the reels is cut from the channel logo (`assets/mascot/presenter.png`), so it is
always the same character.

## Workflows

| Workflow | When | What |
|---|---|---|
| `produce.yml` | 02:10 IST nightly, or on demand | Plan → parallel reel jobs (one per lesson) → collect into the buffer |
| `publish.yml` | 2:30 PM and 7:30 PM IST | Publishes the next approved reel; starts production if the buffer is low |
| `curriculum.yml` | 1st of each month | New domain, course and lesson plan |
| `monitor.yml` | Every 6 h and after each run | Health audit; opens/closes one issue when red |
| `pipeline-recovery.yml` | After a failure | Bounded retries |
| `tests.yml` | Every push | Offline unit tests + a full render smoke test |

Production is decoupled from posting: reels are made ahead into a buffer
(`state/ready/`), so a slow or failed render never delays a post.

## Setup

1. Secrets (all free accounts, no card; any that are missing are skipped): `GROQ_API_KEY`,
   `NVIDIA_API_KEY` (build.nvidia.com), `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN` (Workers AI),
   `MISTRAL_API_KEY`, `SAMBANOVA_API_KEY`, `GEMINI_API_KEY` (Google AI Studio, Gemma models only),
   `ZAI_API_KEY`, `OPENROUTER_API_KEY`, optional `HF_TOKEN`. GitHub Models uses the workflow token.
2. Variable `AUTO_PUBLISH=true` turns on scheduled posting (unchanged master switch).
3. Settings → Actions → Workflow permissions: read and write.
4. Run **Produce reels (agents)** once by hand to fill the buffer.
5. Dashboard: `docs/agents.html` on GitHub Pages. Add a fine-grained token with
   Actions read/write to start runs from the page.

## Creative direction

`prompts/*.md` hold the prompts (style bible, scriptwriter, hook, art director).
Edit them to change the channel's voice and look; no code changes needed.

## Local

    pip install -r requirements.txt && python -m playwright install chromium
    python -m unittest discover -s tests -t .
    AGENT_LLM=fake python -m agents.cli plan --count 1   # offline dry run

The previous Gemini + Edge TTS pipeline is in `legacy/` (not run).
