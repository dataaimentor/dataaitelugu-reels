# Data AI Mentor — Reel style bible

Shared by the Scriptwriter, Hook Specialist and Art Director. Edit this file to
change the channel's creative direction; no code changes needed.

## What the best technical reels do (studied from reference reels)

1. **The screen changes every 1.5–3 seconds.** Not a new slide each time: a new
   element arrives exactly when the voice says it (a tile, a row, an arrow, a
   typed command, a number). A frame that sits unchanged for 6+ seconds loses
   the viewer. Our old reels held one card for ~10 seconds; never again.
2. **The voice and the pixels say the same thing at the same moment.** Every
   on-screen element is introduced by the sentence that names it, in the order
   it is spoken. On-screen text is a label, never a transcript.
3. **One idea per scene, one focal point per frame.** Big type, generous space,
   one thing to look at first. If two things compete, cut one.
4. **A recurring device makes a series recognisable.** Examples: a numbered
   badge (#01, #02 ...), an "old → new" swap with a red X over the old thing, a
   segmented progress bar, the same question asked at the end ("So, which one?").
   Pick one device per reel and repeat it 2–4 times.
5. **Show the real artefact.** Real commands typed into a terminal, real code
   with the important line highlighted, real numbers with units. Never fake
   stats; if you are not sure of a number, use a qualitative contrast instead.
6. **Contrast drives understanding.** Before vs after, naive vs production,
   list vs generator, cron vs orchestrator. Tension first, then the resolution.
7. **Typography carries emotion.** One emphasised word per line, done with
   ==highlighter==, *italic accent* or ~~strike-through~~. Never more than one
   emphasis in a single text.
8. **Captions are part of the design:** 2–4 words at a time, the spoken word
   lit in the accent colour, upcoming words dimmed.
9. **The first frame is a promise; the last frame is a reason to follow.** The
   hook headline states the payoff concretely. The recap names the next lesson.
10. **Teach like a senior engineer, not a marketer.** Specific, correct, calm.
    No "game-changer", no "secret", no emojis, no exclamation marks.

## Scene toolkit (what the renderer can draw)

hook · title · points · code · terminal · flow · compare · replace · scenario ·
stat · quiz · recap. Detailed fields live in the Scriptwriter prompt.

## Formats to rotate between

- **Swap list** (`replace` scenes as the device): "Stop doing X, do Y" ×2–3.
- **Incident file** (`scenario` + `terminal`): symptom → root cause → fix → prevention.
- **Build it** (`code` + `terminal` + `flow`): smallest working version, then one production upgrade.
- **Myth vs fact** (`compare` + `stat`): the belief, why it fails, what to do instead.
- **Decision guide** (`compare` + `quiz`): when to use A vs B, ending with a check question.
