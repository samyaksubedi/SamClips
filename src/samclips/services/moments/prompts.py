"""
moments/prompts.py — the instructions + answer format we give Claude for picking moments.

Kept separate from the logic so prompts are easy to read and tune.

v2 (Phase 2): stronger hook rules with good/bad examples, 3 hook options per moment
(Claude picks the best), and a "payoff" range used for the cold open
(the payoff plays first, then the clip rewinds to the start).
"""

# Claude's role for this task
SYSTEM_PROMPT = """You are a top short-form video editor and copywriter for TikTok, YouTube Shorts and
Instagram Reels. You know what makes people stop scrolling and watch to the end. You only answer
with the requested JSON."""

# The task. Placeholders are filled in by service.py.
USER_PROMPT = """Find the {count} best moments in this video to turn into vertical short clips.

VIDEO TITLE: {title}
TOTAL LENGTH: {duration:.0f} seconds
EACH CLIP: between {min_sec:.0f} and {max_sec:.0f} seconds long

{playbook}
HOW IT SOUNDS (you can't hear the video, so the audio was measured for you)
Transcript lines may carry tags measured from the audio:
- (EXTREME ENERGY top N%: screaming/yelling) = one of the loudest, most intense moments of this video
- (HIGH ENERGY: ...) = clearly louder/more intense than normal
- (NO WORDS, Ns of very high energy ...) = screaming/laughing/chaos without words
- (CHAT EXPLODED 6.2x normal: lmao 💀 w) = the live audience flooded chat right after this line
  (chat reacts a few seconds AFTER the moment, so the moment is just before the tag). This is the
  strongest proof a moment worked — prioritise it.
Energy beats words: a plain sentence that is SCREAMED ("why are the tigers in a cage?!") is far more
entertaining than a clever sentence said calmly. Strongly prefer moments that build to an EXTREME
ENERGY peak, and put the payoff (cold open) on that peak.

WHAT MAKES A GREAT MOMENT
- one clear story: setup -> escalation -> payoff (big reaction, punchline, fail, shock, win)
- understandable without the rest of the video
- starts and ends on complete sentences, never cuts someone off
- prefer moments with strong emotion: yelling, laughing, panic, disbelief, arguments, chaos

THE PAYOFF (used for a "cold open")
We show the payoff FIRST as a 2-5 second teaser, then rewind and play the clip from the start,
so viewers keep watching to see how it happened.
- payoff_start / payoff_end: the 2-5 seconds with the biggest reaction or punchline, INSIDE the
  clip, ideally in its second half
- use_cold_open: true if teasing the payoff makes people curious; false if the best part is
  already at the very beginning, the payoff only works with the setup, or the clip is short
  (under ~25 s a teaser just repeats the same thing)

HOOK TEXT (on screen during the first 2-3 seconds) — the most important part
Write 3 different hook options, then pick the best one as "hook".
Rules:
- max 7 words, plain words, present tense
- a CONTEXT HEADLINE: someone scrolling with the sound off understands what is happening in THIS
  clip from the hook alone (it also marks the clip as edited, not a raw re-upload)
- SPECIFIC: name the person/thing/situation (who did what, to whom)
- creates a curiosity gap or tension the clip resolves
- works together with the payoff teaser playing underneath it
- never use generic filler like "then this happened", "wait for it", "you won't believe",
  "watch till the end", "this is crazy", "OMG"
Bad:  "He said sorry... then this happened"   (vague, cliché)
Bad:  "Funny moment in GTA"                    (no tension)
Good: "Speed got robbed by a grandma"         (specific + absurd)
Good: "He trusted the cop. Big mistake."      (tension + payoff promise)
Good: "Why is the alligator in his car?"      (question the clip answers)

TITLE: different from the hook, includes searchable names/keywords (creator, game), max 70 chars.
CAPTION: 1-2 short punchy sentences, may use 1-2 emojis, can ask the viewer a question.

Write hook, title and caption in the language the audience of this video speaks
(for Hindi/Hinglish videos use Hinglish written in English letters).

For each moment give: start, end, payoff_start, payoff_end, use_cold_open, hook_options (3),
hook, title, caption, hashtags (3-6, without #), reason (one sentence), score (0-100).
Moments must not overlap. Sort by score, best first.

TRANSCRIPT (each line = [start_seconds] text):
{transcript}
"""

# ---------------------------------------------------------------------------
# Round 2 — the JUDGE: sees every candidate of the WHOLE video at once
# (round 1 only saw one ~hour of transcript at a time, so its scores aren't comparable).
# ---------------------------------------------------------------------------
JUDGE_SYSTEM_PROMPT = """You are the head of a short-form clipping team. Editors proposed candidate
clips from one long video; you decide which ones get made. You only answer with the requested JSON."""

JUDGE_PROMPT = """Video: {title} ({duration_min:.0f} minutes). Below are {n} candidate clips proposed
from different parts of it. Judge them ALL against each other.

{playbook}For every candidate return:
- id
- score: 0-100, how likely it performs on TikTok/Shorts/Reels, comparable ACROSS the whole video
  (strong hook in the first seconds, clear payoff, emotion/chaos/funny, understandable alone)
- keep: false if it is a near-duplicate of a BETTER candidate (same joke/topic/event) or clearly weak
- note: max 12 words, why

Each candidate may have a "chat" line: how much the live audience's chat exploded right after it
(e.g. 8x normal with lots of LMAO/💀) — the strongest real-world proof that a moment landed.
Each candidate has an "audio energy" line measured from the sound (you can't hear it): a peak in
the top few % with screaming/yelling means the reaction is genuinely intense — that often makes a
moment funnier than its words suggest, so weigh it heavily. Calm talking needs very strong words to win.

Be strict: a long stream has many okay moments but only some great ones. Use the full 0-100 range.

CANDIDATES:
{candidates}
"""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "ranking": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "score": {"type": "number"},
                    "keep": {"type": "boolean"},
                    "note": {"type": "string"},
                },
                "required": ["id", "score", "keep", "note"],
            },
        }
    },
    "required": ["ranking"],
}

# JSON Schema Claude's answer must follow (enforced by `claude -p --json-schema`)
MOMENTS_SCHEMA = {
    "type": "object",
    "properties": {
        "moments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "payoff_start": {"type": "number"},
                    "payoff_end": {"type": "number"},
                    "use_cold_open": {"type": "boolean"},
                    "hook_options": {"type": "array", "items": {"type": "string"}},
                    "hook": {"type": "string"},
                    "title": {"type": "string"},
                    "caption": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string"},
                    "score": {"type": "number"},
                },
                "required": [
                    "start",
                    "end",
                    "payoff_start",
                    "payoff_end",
                    "use_cold_open",
                    "hook_options",
                    "hook",
                    "title",
                    "caption",
                    "hashtags",
                    "reason",
                    "score",
                ],
            },
        }
    },
    "required": ["moments"],
}


# Posting text for picks that came WITHOUT it (Gemini's picks only give times + a hook)
POST_TEXT_PROMPT = """Video: {title}. Write the posting text for each short clip below (9:16, posted on
TikTok, Instagram Reels and YouTube Shorts). Use what is said in the clip.

TITLE: different from the hook, includes searchable names/keywords (creator, game), max 70 chars.
CAPTION: 1-2 short punchy sentences, may use 1-2 emojis, can ask the viewer a question.
HASHTAGS: 3-6, without #, the creator / game / topic first.
Write in the language the audience of this video speaks.
{rules}
{clips}
"""

POST_TEXT_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "title": {"type": "string"},
                    "caption": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "title", "caption", "hashtags"],
            },
        }
    },
    "required": ["clips"],
}
