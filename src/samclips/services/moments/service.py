"""
moments/service.py — pick the best clip-worthy ranges from a transcript.

Flow:
    1. compress the transcript into short timestamped lines
    2. long videos are split into ~hour-sized chunks; Claude proposes candidates in EVERY chunk
    3. we clean the answers: snap to word boundaries, enforce length, drop overlaps
    4. a judge round (opus) ranks all candidates of the whole video together, drops duplicates
    5. the pipeline renders the top ones (auto count + score cutoff) and saves the rest
If Claude is unavailable (not a usage limit), a simple speech-density heuristic is used instead.
"""

import logging
import math
from dataclasses import dataclass, field

from samclips.core import claude
from samclips.services.audio.energy import Hype
from samclips.services.live.spikes import Spike
from samclips.services.live.spikes import summary as chat_summary
from samclips.services.live.spikes import tag_for as chat_tag
from samclips.services.moments.prompts import (
    JUDGE_PROMPT,
    JUDGE_SCHEMA,
    JUDGE_SYSTEM_PROMPT,
    MOMENTS_SCHEMA,
    SYSTEM_PROMPT,
    USER_PROMPT,
)
from samclips.services.transcribe.schemas import Transcript, Word

log = logging.getLogger(__name__)

# Max transcript characters sent in one Claude call (~20k tokens) — keeps calls light on the plan
MAX_CHARS_PER_CALL = 60_000
# Target length of one transcript line sent to Claude (seconds)
LINE_SECONDS = 8.0


@dataclass
class MomentPick:
    """One chosen moment (times are seconds in the source video)."""

    start: float
    end: float
    hook: str = ""
    title: str = ""
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    reason: str = ""
    score: float = 0.0
    picked_by: str = "claude"
    # Cold-open teaser (payoff shown first); None = no cold open
    teaser_start: float | None = None
    teaser_end: float | None = None

    @property
    def duration(self) -> float:
        """Length in seconds."""
        return self.end - self.start


def transcript_lines(
    words: list[Word],
    line_seconds: float = LINE_SECONDS,
    hype: "Hype | None" = None,
    chat: "list[Spike] | None" = None,
) -> list[str]:
    """
    Group words into lines like '[123.4] text ...' of roughly `line_seconds` each.

    With `hype` (audio energy), lines get tags like '(EXTREME ENERGY top 1%: screaming/yelling)'
    and loud stretches with no words get their own line — so Claude "hears" what text can't show.
    With `chat` (chat spikes), lines get '(CHAT EXPLODED 6.2x normal: lmao 💀 w)' — the real audience reacting.
    """
    timed: list[tuple[float, str]] = []
    current: list[Word] = []

    def flush() -> None:
        """Turn the collected words into one (tagged) line."""
        if not current:
            return
        # Audio energy tag + chat explosion tag (either can be empty)
        tag = hype.tag(current[0].start, current[-1].end) if hype else ""
        tag += chat_tag(current[0].start, current[-1].end, chat) if chat else ""
        timed.append((current[0].start, f"[{current[0].start:.1f}] {tag}" + " ".join(x.text for x in current)))
        current.clear()

    # Walk through words; start a new line when the current one is long enough
    for w in words:
        if current and w.start - current[0].start >= line_seconds:
            flush()
        current.append(w)
    flush()

    # Loud moments without any words (screams/laughs Whisper skipped) as their own lines
    if hype:
        for a, b, bright in hype.wordless_bursts([(w.start, w.end) for w in words]):
            what = "screaming/shrieking" if bright else "loud sound: laughing, yelling or game action"
            timed.append((a, f"[{a:.1f}] (NO WORDS, {b - a:.0f}s of very high energy — {what})"))

    return [line for _, line in sorted(timed, key=lambda x: x[0])]


def _chunk_lines(lines: list[str], max_chars: int = MAX_CHARS_PER_CALL) -> list[list[str]]:
    """Split transcript lines into chunks that each fit in one Claude call."""
    chunks: list[list[str]] = [[]]
    size = 0
    for line in lines:
        # Start a new chunk when adding this line would exceed the limit
        if size + len(line) > max_chars and chunks[-1]:
            chunks.append([])
            size = 0
        chunks[-1].append(line)
        size += len(line) + 1
    return chunks


def auto_clip_count(duration_sec: float, every_min: float, minimum: int, maximum: int) -> int:
    """
    How many clips to render when the user didn't type a number:
    one per `every_min` minutes of video, kept between `minimum` and `maximum`.
        14 min → 3 · 35 min → 6 · 1 h → 10 · 10 h → maximum
    """
    wanted = math.ceil((duration_sec / 60) / max(0.5, every_min))
    return max(minimum, min(maximum, wanted))


def find_moments(
    transcript: Transcript,
    *,
    title: str,
    count: int,
    min_sec: float,
    max_sec: float,
    playbook: str | None = None,
    judge_model: str | None = None,
    hype: "Hype | None" = None,
    chat: "list[Spike] | None" = None,
    extra: list[MomentPick] | None = None,
) -> list[MomentPick]:
    """
    Return ALL usable candidate moments of the video, best first (the caller renders the top ones
    and keeps the rest as saved candidates).

    Round 1 — per ~hour of transcript, Claude proposes generously (≈1 per 4 minutes, at least
              enough for `count`), so long streams are searched everywhere, not sampled.
    Round 2 — the judge (`judge_model`, e.g. opus) sees every candidate of the whole video at once,
              re-scores them on one scale and drops near-duplicates. Skipped for tiny results.

    `playbook` = Viral Index notes for this creator/niche; both rounds follow it.
    `extra`    = candidates from elsewhere (YouTube Ask / Gemini, which watched the video) — they
                 join round 1's picks and the judge ranks everything on one scale.
    Raises ClaudeLimitError (so the job queue can pause and retry) when the plan limit is hit.
    """
    # Nothing was said → nothing to clip in Phase 1 (gameplay-only clips come with chat spikes later)
    if not transcript.words:
        log.warning("Transcript has no words — no moments")
        return []

    # Transcript lines with audio-energy tags (if measured)
    lines = transcript_lines(transcript.words, hype=hype, chat=chat)
    chunks = _chunk_lines(lines)
    playbook_block = (
        f"WHAT GOES VIRAL FOR THIS CREATOR/NICHE (learned from real viral clips — follow it):\n{playbook}\n"
        if playbook
        else ""
    )

    try:
        # --- Round 1: candidates from every part of the video ---
        picks: list[MomentPick] = []
        share = math.ceil(count * 1.5 / len(chunks)) + 1  # this chunk's share of what we need
        for i, chunk in enumerate(chunks, start=1):
            # Generous: about one candidate per 4 minutes of this chunk (long streams have lots)
            chunk_minutes = (_line_time(chunk[-1]) - _line_time(chunk[0])) / 60
            per_chunk = max(2, share, math.ceil(chunk_minutes / 4))
            prompt = USER_PROMPT.format(
                count=per_chunk,
                title=title or "Untitled",
                duration=transcript.duration,
                min_sec=min_sec,
                max_sec=max_sec,
                transcript="\n".join(chunk),
                playbook=playbook_block,
            )
            answer = claude.ask_json(
                prompt, MOMENTS_SCHEMA, purpose=f"find_moments {i}/{len(chunks)}", system_prompt=SYSTEM_PROMPT
            )
            picks += [_from_claude(m) for m in answer.get("moments", [])]
    except claude.ClaudeLimitError:
        # Plan limit → let the job queue pause; don't silently produce worse clips
        raise
    except claude.ClaudeError as exc:
        # Claude broken / not logged in → still produce something useful
        log.warning("Claude unavailable (%s) — using heuristic moment finder", exc)
        picks = heuristic_moments(transcript.words, count=count * 2, target_sec=(min_sec + max_sec) / 2)

    # Outside picks (Gemini) join here, before cleaning/judging
    picks += extra or []
    # Clean up: snap to words, enforce limits, remove overlaps
    cleaned = clean_moments(picks, transcript.words, min_sec=min_sec, max_sec=max_sec)

    # --- Round 2: one judge over the whole video (only worth it when there's a real choice) ---
    if judge_model and len(cleaned) > max(3, count) and all(p.picked_by in ("claude", "gemini") for p in cleaned):
        cleaned = judge(
            cleaned, transcript, title=title, model=judge_model, playbook_block=playbook_block, hype=hype, chat=chat
        )

    # Picks without posting text (Gemini's) get a title, caption and hashtags from Claude
    # (with the same notes / campaign rules as the moment picking, so their text follows them too)
    fill_post_text(cleaned, transcript, title=title, model=judge_model, rules=playbook_block)
    log.info("Moments: %d candidates after cleaning%s", len(cleaned), " + judge" if judge_model else "")
    return sorted(cleaned, key=lambda p: p.score, reverse=True)


def missing_text(p: "MomentPick") -> bool:
    """A pick that can't be posted as it is: no title, caption or hashtags."""
    return not (p.title and p.caption and p.hashtags)


def fill_post_text(
    picks: list["MomentPick"], transcript: Transcript, *, title: str, model: str | None = None, rules: str = ""
) -> int:
    """
    Write title / caption / hashtags for the picks that have none (Gemini only gives times + a hook),
    one Claude call for all of them. Returns how many were filled. Never raises (a clip without
    text still renders; posting falls back to the hook).
    """
    from samclips.services.moments.prompts import POST_TEXT_PROMPT, POST_TEXT_SCHEMA

    todo = [(i, p) for i, p in enumerate(picks) if missing_text(p)]
    if not todo:
        return 0
    clips = "\n\n".join(
        f"#{i} hook: {p.hook}\nsaid: {' '.join(w.text for w in transcript.words_between(p.start, p.end))[:700]}"
        for i, p in todo
    )
    try:
        answer = claude.ask_json(
            POST_TEXT_PROMPT.format(title=title or "Untitled", clips=clips, rules=rules + "\n" if rules else ""),
            POST_TEXT_SCHEMA,
            purpose=f"post_text {len(todo)}",
            model=model,
        )
    except claude.ClaudeLimitError:
        raise
    except claude.ClaudeError as exc:
        log.warning("Posting text for %d pick(s) failed (%s) — they keep the hook only", len(todo), exc)
        return 0
    filled = 0
    by_id = {int(c.get("id", -1)): c for c in answer.get("clips", [])}
    for i, p in todo:
        c = by_id.get(i)
        if not c:
            continue
        p.title = p.title or str(c.get("title", "")).strip()[:100]
        p.caption = p.caption or str(c.get("caption", "")).strip()
        p.hashtags = p.hashtags or [str(h).lstrip("#").strip() for h in c.get("hashtags", []) if str(h).strip()]
        filled += 1
    log.info("Posting text written for %d pick(s) that came without it", filled)
    return filled


def _line_time(line: str) -> float:
    """Start time of a transcript line like '[123.4] text' (0 if it can't be read)."""
    try:
        return float(line[1 : line.index("]")])
    except ValueError:
        return 0.0


def judge(
    picks: list[MomentPick],
    transcript: Transcript,
    *,
    title: str,
    model: str,
    playbook_block: str = "",
    hype: "Hype | None" = None,
    chat: "list[Spike] | None" = None,
) -> list[MomentPick]:
    """
    Round 2: Claude compares every candidate of the whole video at once, re-scores them on one
    scale and drops near-duplicates. If the judge fails (not a usage limit), round-1 scores stay.
    """
    # One compact block per candidate: time, length, round-1 hook/reason, what is said + how it SOUNDS
    blocks = []
    for i, p in enumerate(picks):
        said = " ".join(w.text for w in transcript.words_between(p.start, p.end))
        audio = hype.summary(p.start, p.end) if hype else "audio: not measured"
        # Plus how chat reacted (the real audience) when we have chat data
        audio += "\n" + (chat_summary(p.start, p.end, chat) if chat else "chat: no chat data")
        # Gemini watched the VIDEO: its picks may be visual moments the transcript can't show
        origin = " — GEMINI PICK (it watched the video; may be a visual moment)" if p.picked_by == "gemini" else ""
        blocks.append(
            f"#{i} [{p.start / 60:.1f} min, {p.duration:.0f}s] round-1 score {p.score:.0f}{origin}\n"
            f"hook: {p.hook}\nwhy: {p.reason}\n{audio}\nsaid: {said[:600]}"
        )
    prompt = JUDGE_PROMPT.format(
        title=title or "Untitled",
        duration_min=transcript.duration / 60,
        n=len(picks),
        playbook=playbook_block + "\n" if playbook_block else "",
        candidates="\n\n".join(blocks),
    )
    try:
        answer = claude.ask_json(
            prompt, JUDGE_SCHEMA, purpose=f"judge_moments {len(picks)}", system_prompt=JUDGE_SYSTEM_PROMPT, model=model
        )
    except claude.ClaudeLimitError:
        raise
    except claude.ClaudeError as exc:
        log.warning("Judge round failed (%s) — keeping round-1 scores", exc)
        return picks

    # Apply the verdicts: new score + reason note; drop the ones the judge didn't keep
    verdicts = {int(r["id"]): r for r in answer.get("ranking", []) if 0 <= int(r.get("id", -1)) < len(picks)}
    judged: list[MomentPick] = []
    for i, p in enumerate(picks):
        v = verdicts.get(i)
        if v is None:
            judged.append(p)  # judge skipped it → keep with its round-1 score
            continue
        if not v.get("keep", True):
            continue
        p.score = float(v.get("score", p.score))
        if v.get("note"):
            p.reason = f"{p.reason} · Judge: {v['note']}".strip(" ·")
        judged.append(p)
    log.info("Judge kept %d of %d candidates", len(judged), len(picks))
    return judged


def _from_claude(m: dict) -> MomentPick:
    """Convert one JSON object from Claude into a MomentPick (with safe defaults)."""
    return MomentPick(
        start=float(m.get("start", 0)),
        end=float(m.get("end", 0)),
        hook=str(m.get("hook", "")).strip(),
        title=str(m.get("title", "")).strip(),
        caption=str(m.get("caption", "")).strip(),
        hashtags=[str(h).lstrip("#").strip() for h in m.get("hashtags", []) if str(h).strip()],
        reason=str(m.get("reason", "")).strip(),
        score=float(m.get("score", 0)),
        picked_by="claude",
        # Only keep the payoff range if Claude says a cold open helps this moment
        teaser_start=float(m["payoff_start"]) if m.get("use_cold_open") and "payoff_start" in m else None,
        teaser_end=float(m["payoff_end"]) if m.get("use_cold_open") and "payoff_end" in m else None,
    )


def clean_moments(picks: list[MomentPick], words: list[Word], *, min_sec: float, max_sec: float) -> list[MomentPick]:
    """
    Make moments safe to render:
        * start exactly at a word start, end exactly at a word end (no half words)
        * clamp length into [min_sec, max_sec] where possible
        * drop overlapping moments (keep the higher score)
    """
    result: list[MomentPick] = []
    # Best first, so when two overlap the better one wins
    for pick in sorted(picks, key=lambda p: p.score, reverse=True):
        # Words that fall inside the picked range (with a small tolerance)
        inside = [w for w in words if w.start >= pick.start - 0.5 and w.end <= pick.end + 0.5]
        if not inside:
            continue
        start, end = inside[0].start, inside[-1].end

        # Too long → cut at the last word that still fits
        if end - start > max_sec:
            fitting = [w for w in inside if w.end - start <= max_sec]
            if not fitting:
                continue
            end = fitting[-1].end

        # Too short → skip (a clip under the minimum would be rejected by campaigns)
        if end - start < min_sec * 0.8:
            continue

        # Overlap check against moments we already kept
        overlapping = [kept for kept in result if start < kept.end and end > kept.start]
        if overlapping:
            # Claude and Gemini found the same moment independently → tell the judge (strong signal)
            for kept in overlapping:
                if {kept.picked_by, pick.picked_by} == {"claude", "gemini"} and "BOTH PICKED" not in kept.reason:
                    kept.reason = f"{kept.reason} · BOTH PICKED: Claude and Gemini chose this moment".strip(" ·")
            continue

        pick.start, pick.end = round(max(0.0, start - 0.05), 3), round(end + 0.15, 3)
        pick.teaser_start, pick.teaser_end = clean_teaser(pick, inside)
        result.append(pick)
    return result


def clean_teaser(pick: MomentPick, words: list[Word]) -> tuple[float | None, float | None]:
    """
    Make the cold-open teaser safe: inside the clip, at least 3s after its start
    (otherwise it's not a flash-forward), snapped to whole words, 1.5–6 seconds long.
    Returns (None, None) when the teaser isn't usable.
    """
    if pick.teaser_start is None or pick.teaser_end is None:
        return None, None
    # Words of the payoff range (small tolerance so a slightly early/late timestamp still works)
    payoff = [w for w in words if w.start >= pick.teaser_start - 0.3 and w.end <= pick.teaser_end + 0.3]
    if not payoff:
        return None, None
    t_start, t_end = payoff[0].start - 0.1, payoff[-1].end + 0.25
    # Too long → keep only the first ~5 seconds of the payoff words
    if t_end - t_start > 6.0:
        within = [w for w in payoff if w.end - payoff[0].start <= 5.0]
        t_end = (within[-1].end if within else payoff[0].start + 5.0) + 0.25
    # Reject: too short, too close to the clip start, or outside the clip
    if t_end - t_start < 1.5 or t_start < pick.start + 3.0 or t_end > pick.end:
        return None, None
    return round(t_start, 3), round(t_end, 3)


def heuristic_moments(words: list[Word], *, count: int, target_sec: float) -> list[MomentPick]:
    """
    Fallback without AI: slide a window over the transcript and score it by
    how much is being said (speech density). Talky, energetic parts tend to clip well.
    """
    picks: list[MomentPick] = []
    if not words:
        return picks
    # Try a window starting at every 10th word (fast enough for long videos)
    for i in range(0, len(words), 10):
        start = words[i].start
        window = [w for w in words[i:] if w.end - start <= target_sec]
        if len(window) < 5:
            continue
        end = window[-1].end
        density = len(window) / max(1.0, end - start)  # words per second
        picks.append(
            MomentPick(
                start=start,
                end=end,
                hook=" ".join(w.text for w in window[:6]),
                title=" ".join(w.text for w in window[:10])[:70],
                reason="High speech density (heuristic, no AI)",
                score=round(density * 20, 1),
                picked_by="heuristic",
            )
        )
    # Highest scores first; cleaning later removes overlaps
    return sorted(picks, key=lambda p: p.score, reverse=True)[: count * 5]
