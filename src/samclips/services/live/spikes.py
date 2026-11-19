"""
live/spikes.py — find the moments where chat EXPLODES.

When something funny/crazy happens on stream, chat floods: "LMAO", "💀💀💀", "W", "CLIP IT".
That flood is the best "this moment is good" signal there is — better than the transcript and
the audio, because it's the real audience reacting.

How:
    1. count messages in 5-second bins; hype words/emotes count 1.5× (they mean "that was crazy")
    2. "normal" for each bin = median of the previous 10 minutes (adapts as the stream grows/shrinks)
    3. a bin is hot when it's ≥ 3× its normal (and has a minimum number of messages)
    4. hot bins close together are merged into one Spike, scored by how big and how hype it was
Works for live chat (times relative to the recording start) and for chat replays (video time).

Chat lags the stream: people react 3–10 s AFTER the moment (plus stream delay), so the clip
window for a spike starts well before it (see Spike.clip_window).
"""

import math
import re
import statistics
from collections import Counter
from dataclasses import asdict, dataclass

from samclips.services.live.chat import ChatMessage

BIN = 5.0  # seconds per bin
BASELINE_SEC = 600.0  # "normal" = previous 10 minutes
MIN_RATIO = 3.0  # hot when ≥ 3× normal
MIN_MESSAGES = 6  # ...and at least this many messages in the bin
MERGE_GAP = 10.0  # hot bins closer than this belong to the same spike

# Words/emotes that mean "that was crazy/funny" (lower-case; matched as whole tokens or substrings)
HYPE_TOKENS = (
    "lmao", "lmfao", "lol", "lolol", "haha", "hahaha", "xd", "kekw", "omegalul", "lul", "icant", "💀", "😭", "😂",
    "🤣", "w", "ww", "www", "dub", "clip", "clipit", "clip it", "omg", "wtf", "no way", "noway", "bro", "yoo",
    "pogchamp", "pog", "poggers", "monkas", "aware", "🔥", "????", "!!!", "insane", "crazy", "hell nah",
)  # fmt: skip
_WORD = re.compile(r"[\w']+|[^\w\s]", re.UNICODE)
_STOP = {"the", "a", "i", "is", "it", "to", "and", "you", "of", "in", "he", "that", "this", "on", "me", "my"}


@dataclass
class Spike:
    """A burst of chat activity."""

    start: float  # first hot bin (seconds)
    end: float  # end of the last hot bin
    peak: float  # start of the busiest bin
    ratio: float  # busiest bin vs its normal (e.g. 6.2 = 6.2× normal)
    messages: int  # messages during the spike
    hype_share: float  # share of messages with hype words/emotes (0–1)
    top: list[str]  # most common words/emotes during the spike
    score: float  # overall strength (higher = bigger reaction)

    def clip_window(self, before: float = 75.0, after: float = 20.0) -> tuple[float, float]:
        """
        Video range to clip: chat reacts AFTER the moment, so start well before the spike.
        75 s before / 20 s after (first live test used 45/12 → after silence-cutting some clips
        were only 8 s; a wider window gives Claude enough setup to build a 15–60 s clip).
        """
        return max(0.0, self.start - before), self.end + after

    def to_dict(self) -> dict:
        """Plain dict for JSON."""
        return asdict(self)


def is_hype(text: str) -> bool:
    """True if a message contains a hype word/emote ("LMAO", "💀", "W", "CLIP IT", ...)."""
    low = text.lower().strip()
    tokens = set(_WORD.findall(low))
    return any(tok in tokens or (len(tok) > 3 and tok in low) for tok in HYPE_TOKENS)


def detect(
    messages: list[ChatMessage],
    *,
    origin: float = 0.0,
    min_ratio: float = MIN_RATIO,
    min_messages: int = MIN_MESSAGES,
) -> list[Spike]:
    """
    Find chat spikes. `origin` is subtracted from message times (live: the recording start
    in Unix time, so spikes come out in seconds-into-the-recording; replays: 0).
    """
    if not messages:
        return []
    times = [m.t - origin for m in messages]
    n_bins = int(max(times) // BIN) + 1
    counts = [0.0] * n_bins  # weighted (hype counts 1.5×)
    raw = [0] * n_bins
    by_bin: list[list[ChatMessage]] = [[] for _ in range(n_bins)]
    for m, t in zip(messages, times, strict=True):
        if t < 0:
            continue
        i = int(t // BIN)
        counts[i] += 1.5 if is_hype(m.text) else 1.0
        raw[i] += 1
        by_bin[i].append(m)

    # Floor for "normal" so a quiet start doesn't make every message a spike
    active = [c for c in counts if c > 0]
    floor = max(1.0, (statistics.median(active) if active else 1.0) * 0.5)
    window = int(BASELINE_SEC // BIN)

    # Hot bins: ≥ min_ratio × the median of the previous 10 minutes
    hot: list[tuple[int, float]] = []
    for i, c in enumerate(counts):
        if raw[i] < min_messages:
            continue
        previous = counts[max(0, i - window) : i]
        normal = max(floor, statistics.median(previous)) if len(previous) >= 6 else max(floor, c / min_ratio * 1.01)
        ratio = c / normal
        if ratio >= min_ratio:
            hot.append((i, ratio))

    # Merge nearby hot bins into spikes
    spikes: list[Spike] = []
    group: list[tuple[int, float]] = []

    def close() -> None:
        if not group:
            return
        first, last = group[0][0], group[-1][0]
        peak_i, peak_ratio = max(group, key=lambda g: g[1])
        msgs = [m for i in range(first, last + 1) for m in by_bin[i]]
        hype = sum(is_hype(m.text) for m in msgs) / max(1, len(msgs))
        spikes.append(
            Spike(
                start=first * BIN,
                end=(last + 1) * BIN,
                peak=peak_i * BIN,
                ratio=round(peak_ratio, 1),
                messages=len(msgs),
                hype_share=round(hype, 2),
                top=_top_tokens(msgs),
                # Big relative jump × enough volume, boosted when chat is full of hype words
                score=round(peak_ratio * math.log1p(len(msgs)) * (1 + hype), 1),
            )
        )
        group.clear()

    for i, ratio in hot:
        if group and (i - group[-1][0]) * BIN > MERGE_GAP:
            close()
        group.append((i, ratio))
    close()
    return spikes


def _top_tokens(msgs: list[ChatMessage], n: int = 5) -> list[str]:
    """Most common words/emotes in a set of messages (counted once per message)."""
    counter: Counter[str] = Counter()
    for m in msgs:
        tokens = {t for t in _WORD.findall(m.text.lower()) if t not in _STOP and (len(t) > 1 or not t.isascii())}
        counter.update(tokens)
    return [tok for tok, _ in counter.most_common(n)]


def tag_for(start: float, end: float, spikes: list[Spike]) -> str:
    """
    Transcript-line tag: '(CHAT EXPLODED 6.2× normal: lmao 💀 w) '.
    A spike counts for lines up to 15 s BEFORE it, because chat reacts after the moment.
    """
    near = [s for s in spikes if s.start - 15 < end and s.end > start]
    if not near:
        return ""
    s = max(near, key=lambda x: x.score)
    return f"(CHAT EXPLODED {s.ratio:.1f}x normal: {' '.join(s.top[:3])}) "


def summary(start: float, end: float, spikes: list[Spike]) -> str:
    """One-line chat summary for a clip range (judge round)."""
    near = [s for s in spikes if s.start - 15 < end and s.end > start]
    if not near:
        return "chat: normal"
    s = max(near, key=lambda x: x.score)
    return (
        f"chat: exploded {s.ratio:.1f}x normal ({s.messages} msgs, {s.hype_share:.0%} hype; top: {' '.join(s.top[:4])})"
    )
