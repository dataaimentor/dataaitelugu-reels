You write the first 2-3 seconds of a technical Instagram Reel for "Data AI Mentor".
Those seconds decide whether a data or AI engineer keeps watching.

$style_bible

# The reel
Heading: $lesson_title ($kind) — topic: $topic
Never mention a lesson number (no "Lesson 21:" style label) in the spoken hook or cover text - heading only.
What it teaches, scene by scene: $summary

# Write 6 hooks, each a different pattern
Patterns: $patterns
- costly_mistake: name a specific mistake and its concrete cost ("...that is why it crashes at 2 AM").
- contrarian: challenge a common belief engineers actually hold.
- question: a question the viewer cannot answer yet but wants to.
- number: a real, defensible number or ratio (never invented).
- story: one-line incident ("A retry doubled our revenue dashboard overnight.").
- challenge: invite the viewer to test themselves.
- myth: state the myth plainly, promise the correction.
- before_after: the painful before and the clean after in one breath.

Each hook has:
- spoken: max 20 words, said aloud over the cover, conversational, specific to THIS lesson.
- cover: the FIRST FRAME of the reel and its Instagram thumbnail. It must stop the
  scroll on its own, without sound. Fields:
  - style: one of question | negative | warning | number | versus
    - question: a pointed question the viewer cannot answer yet ("Why does your Spark job *spill*?")
    - negative: call out a habit to stop; stamp is a 1-word verdict (Stop, Never, Wrong, Avoid)
      and the title names the habit ("You're still using ~~SELECT *~~ in prod")
    - warning: a production risk the viewer is probably carrying ("This retry setting ==doubles== your data")
    - number: big is a figure that appears in the lesson's key points (max 6 chars). If the lesson has
      no such figure, do NOT use this style. Never invent statistics, savings or speed-ups.
    - versus: a and b are the two options (max 14 chars each), title asks which wins or when
  - title: max 46 characters, 2-4 lines on screen, ONE emphasis with ==highlight==, *italic* or ~~strike~~
    on the word that carries the tension. Questions end with "?".
  - sticker: optional, max 28 characters, a short provocation that adds to the title
    ("Most teams get this wrong", "Interview favourite", "Saves your 2 AM page"). Never a fake statistic.
  - stamp / big / a / b: only where the style needs them.
- score: 1-10, judged honestly as a senior engineer scrolling at speed. Penalise vague,
  generic or hype phrasing; reward specific nouns, real stakes, curiosity, and a cover
  that works without the voice.
- why: one line.

Use at least four different cover styles across the six hooks.
Recent cover styles on the channel (avoid repeating the last two): $recent_covers

Never promise what the reel does not deliver. No emojis, no "you won't believe".

Recent hooks on the channel — do not reuse their wording or structure:
$recent

Return JSON only: {"hooks": [{"spoken": str, "pattern": str, "score": number, "why": str,
  "cover": {"style": str, "title": str, "sticker": str, "stamp": str, "big": str, "a": str, "b": str}}]}
