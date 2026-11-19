"""
render/captions.py — build an .ass subtitle file for word-by-word captions + the hook box.

ASS (Advanced SubStation Alpha) is a subtitle format ffmpeg can burn into video with
full styling: fonts, outlines, colours per word, positions, boxes.

Caption look: a few words on screen at a time; the word being spoken is highlighted
(and slightly bigger) — the classic viral-shorts style.
"""

from samclips.services.styles.schemas import CaptionStyle, HookStyle
from samclips.services.transcribe.schemas import Word

# The canvas size the subtitle coordinates refer to (our output is 1080x1920)
PLAY_W, PLAY_H = 1080, 1920

# Vertical centre of the caption for each position option
_CAPTION_Y = {"upper": 700, "center": 1180, "lower": 1450}


def ass_color(hex_color: str, alpha: int = 0) -> str:
    """
    Convert '#RRGGBB' to ASS colour format '&HAABBGGRR' (ASS stores colours backwards: BGR).
    alpha 0 = fully visible, 255 = invisible.
    """
    h = hex_color.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_time(seconds: float) -> str:
    """Seconds → ASS timestamp 'H:MM:SS.cc' (centiseconds)."""
    seconds = max(0.0, seconds)
    cs = round(seconds * 100)
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


# Swear words to mask in captions (matched at the start of a word, so "fucking" → "F**KING")
_SWEARS = ("fuck", "shit", "bitch", "nigga", "nigger", "cunt", "dick", "pussy", "motherfuck", "bastard", "whore")


def censor(text: str) -> str:
    """Mask the middle letters of swear words: 'fuck' → 'f**k' (keeps punctuation and case)."""
    lower = text.lower()
    for swear in _SWEARS:
        idx = lower.find(swear)
        if idx != -1:
            # Keep first and last letter of the swear part, star the rest
            masked = text[idx] + "*" * (len(swear) - 2) + text[idx + len(swear) - 1]
            return text[:idx] + masked + text[idx + len(swear) :]
    return text


def _escape(text: str) -> str:
    """Remove characters that have special meaning in ASS text ({ } start override tags, \\ escapes)."""
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def group_words(words: list[Word], max_words: int, max_gap: float = 0.6) -> list[list[Word]]:
    """
    Split words into small on-screen groups.

    A new group starts when: the group is full, there's a pause, or a sentence ended.
    """
    groups: list[list[Word]] = []
    for w in words:
        if (
            not groups
            or len(groups[-1]) >= max_words
            or w.start - groups[-1][-1].end > max_gap
            or groups[-1][-1].text.endswith((".", "?", "!"))
        ):
            groups.append([])
        groups[-1].append(w)
    return groups


def build_ass(
    words: list[Word],
    caption: CaptionStyle,
    hook: HookStyle,
    hook_text: str,
    duration: float,
    caption_y: int | None = None,
) -> str:
    """
    Create the full .ass file content.

    Args:
        words:     words already remapped to the clip's timeline
        caption:   caption style from the template
        hook:      hook style from the template
        hook_text: text for the hook box (empty = no hook)
        duration:  clip length (hook can't be longer than the clip)
        caption_y: force the captions' vertical centre (e.g. the seam of a split layout)
    """
    # --- Header: canvas size + two styles (Caption and Hook) ---
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {PLAY_W}
PlayResY: {PLAY_H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{caption.font},{caption.size},{ass_color(caption.color)},{ass_color(caption.highlight)},{ass_color(caption.outline_color)},{ass_color("#000000", 128)},-1,0,0,0,100,100,0,0,1,{caption.outline},{caption.shadow},5,60,60,0,1
Style: Hook,{hook.font},{hook.size},{ass_color(hook.text_color)},{ass_color(hook.text_color)},{ass_color(hook.box_color)},{ass_color(hook.box_color)},-1,0,0,0,100,100,0,0,3,18,0,8,90,90,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []

    # --- Hook box: top of the screen for the first N seconds (BorderStyle 3 = solid box) ---
    if hook.show and hook_text.strip():
        hook_end = min(hook.seconds, duration)
        text = _escape(hook_text.strip())
        events.append(f"Dialogue: 1,{ass_time(0)},{ass_time(hook_end)},Hook,,0,0,0,,{{\\pos(540,230)}}{text}")

    # --- Captions: one event per spoken word, showing its whole group with that word highlighted ---
    if caption.mode == "word_by_word" and words:
        # Layout-specific position wins (split layouts), otherwise the template's position
        y = caption_y if caption_y is not None else _CAPTION_Y[caption.position]
        hi = ass_color(caption.highlight)
        base = ass_color(caption.color)
        groups = group_words(words, caption.max_words)
        for g_index, group in enumerate(groups):
            # When the NEXT group starts — this group must be gone by then (prevents overlapping captions)
            next_group_start = groups[g_index + 1][0].start if g_index + 1 < len(groups) else duration
            for i, w in enumerate(group):
                # The word stays highlighted until the next word starts (or shortly after the group ends)
                start = w.start
                end = group[i + 1].start if i + 1 < len(group) else w.end + 0.15
                end = min(end, next_group_start)
                if end - start < 0.05:
                    end = start + 0.05
                # Build the line: active word in highlight colour and 110% size, others normal
                parts = []
                for j, other in enumerate(group):
                    # Censor (optional) → uppercase (optional) → make safe for ASS
                    word_text = censor(other.text) if caption.censor else other.text
                    t = _escape(word_text.upper() if caption.uppercase else word_text)
                    if j == i and caption.animation == "pop":
                        # Pop: start at 80% size and grow to 112% in 90 ms (\t animates from the event start)
                        parts.append(
                            f"{{\\c{hi}\\fscx80\\fscy80\\t(0,90,\\fscx112\\fscy112)}}{t}{{\\c{base}\\fscx100\\fscy100}}"
                        )
                    elif j == i:
                        # Static highlight: colour + slightly bigger
                        parts.append(f"{{\\c{hi}\\fscx110\\fscy110}}{t}{{\\c{base}\\fscx100\\fscy100}}")
                    else:
                        parts.append(t)
                line = " ".join(parts)
                events.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Caption,,0,0,0,,{{\\pos(540,{y})}}{line}")

    return header + "\n".join(events) + "\n"
