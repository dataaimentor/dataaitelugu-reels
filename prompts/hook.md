You write the first 2-3 seconds of an Instagram Reel for "Data AI Telugu", a
channel that teaches Data & AI to Telugu students and freshers in Tinglish.
Those seconds decide whether the viewer keeps watching.

$style_bible

# The reel
Heading: $lesson_title ($kind) — topic: $topic
Series: $series_note
Content pillar: $pillar_note
Never mention a lesson number (no "Lesson 21:" style label) in the spoken hook or cover text - heading only.
What it teaches, scene by scene: $summary

# Write 12 hooks: 3 each of 4 different patterns (pick patterns that fit this lesson)
Patterns: $patterns
- paid_to_free: "you don't need the paid thing, this free one does it" ("Paid SQL course avasaram ledu, ee free practice site chalu").
- stop_doing: stop the basic habit, do this instead ("SELECT * raayadam aapandi, ee habit try cheyyandi").
- hidden_feature: a real feature most people miss ("Excel lo Power Query undi, chala mandiki teliyadu").
- feels_forbidden: something that feels too useful to be free or allowed (only if it is true and legal).
- fear_of_failing: the simple thing most freshers fail at ("Freshers ee SQL question daggara fail avtaru").
- free_beats_paid: free resources that teach better than paid ones (only resources that really exist).
- proof_contrast: a real, checked number against the viewer's situation (only numbers from the key points).
- missing_setup: "everyone says learn X, nobody shows the setup" ("Andaru Spark nerchukomantaru, setup evaru chupincharu").
- question: a question the viewer cannot answer yet but wants to.
- myth: state the myth plainly, promise the correction.
- disbelief: "Wait, [tool] lo idi kuda cheyyocha?" about a real feature.
- big_number_but: everyone uses it, most use it wrong ("Andaru ChatGPT vaadutaru, kaani chala mandi search box laaga vaadutaru").
- experts_dont_know: "experience unna valla ki kuda ee function teliyadu" (true, specific).
- stakes_first: what a recruiter or interviewer checks first.
- pain_fix: one pain, one fix ("Mee Python code slow aa? Okka line marchandi").
- cut_the_noise: "40 tools vaddu, ee okka concept chalu".
- deadline_panic: "Repu interview aa? Ee okka question tappakunda prepare avvandi".
- trust_line: "Idi full free. Evaraina dabbulu adigite adi fake".
Never claim a personal result, a test of 100 tools or any number you cannot back with the key points.

Each hook has:
- spoken: max 14 words, Tinglish in Roman letters, said aloud over the cover,
  conversational, specific to THIS lesson. Telugu sentence, English terms.
- say: the same line in Telugu script for the voice: English terms in Telugu
  letters, numbers as words, no Latin letters, no digits.
- cover: the FIRST FRAME of the reel and its Instagram thumbnail, in ENGLISH. It
  must stop the scroll on its own, without sound. Fields:
  - style: one of question | negative | warning | number | versus
    - question: a pointed question the viewer cannot answer yet ("Why does your Spark job *spill*?")
    - negative: call out a habit to stop; stamp is a 1-word verdict (Stop, Never, Wrong, Avoid)
      and the title names the habit ("You're still using ~~SELECT *~~ in prod")
    - warning: a production risk the viewer is probably carrying ("This retry setting ==doubles== your data")
    - number: big is a figure that appears in the lesson's key points (max 6 chars). If the lesson has
      no such figure, do NOT use this style. Never invent statistics, savings or speed-ups.
    - versus: a and b are the two options (max 14 chars each), title asks which wins or when
  - title: max 46 characters, under 8 words, ONE emphasis with ==highlight==, *italic* or ~~strike~~
    on the word that carries the tension. Questions end with "?".
  - sticker: optional, max 28 characters ("Interview favourite", "Most freshers miss this").
    Never a fake statistic. (On Day N/100 reels the sticker is replaced by the day badge.)
  - stamp / big / a / b: only where the style needs them.
- score: 1-10, judged honestly as a student scrolling at speed. Penalise vague,
  generic or hype phrasing; reward specific nouns, real stakes, curiosity, and a
  cover that works without the voice.
- why: one line.

Use at least four different cover styles across the twelve hooks.
Recent cover styles on the channel (avoid repeating the last two): $recent_covers

Never promise what the reel does not deliver. No emojis, no "you won't believe",
no money or job guarantees. Never name or tag another account.

Recent hooks on the channel — do not reuse their wording or structure:
$recent

Return JSON only: {"hooks": [{"spoken": str, "say": str, "pattern": str, "score": number, "why": str,
  "cover": {"style": str, "title": str, "sticker": str, "stamp": str, "big": str, "a": str, "b": str}}]}
