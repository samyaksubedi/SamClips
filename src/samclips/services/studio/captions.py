"""
studio/captions.py — caption words for the used part(s), and the styled .ass subtitle file.

Where the words come from (Captions.source):
    auto   the SamClips transcript when the video came from SamClips, otherwise Whisper runs on
           just the used part(s) (cached in the project folder, so it runs once per part)
    srt    an imported .srt file; each line's time is shared out over its words
    none   no captions
Words are returned on the OUTPUT timeline (pieces joined, speed applied). Each word keeps a `key`
(its start time on the source video) so a picked word keeps its own style after re-trimming.

Animations (Captions.animation), all done with ASS override tags so ffmpeg burns them in:
    pop_in        the spoken word pops from 80% to 100% size and takes the highlight colour
    pop_in_full   the whole line pops in when it appears; spoken word highlighted
    one_by_one    only the spoken word is on screen
    build_up      words appear one after another as they are spoken (line builds up)
    highlight     whole line shown, spoken word in the highlight colour
    static        whole line shown, no highlight
    bounce        the spoken word jumps: 70% → 118% → 100%
    karaoke       the colour sweeps through each word as it is spoken
    letters       letters appear one by one (typewriter)
    box_pop       a coloured box pops behind the spoken word
    slide_up      the line slides up and fades in; spoken word highlighted
    fade_in       words fade in as they are spoken
Effects: stroke, drop shadow, glow (blurred copy underneath), banner box, italic, per-word styles.
Emoji can't be drawn by the subtitle renderer → `emoji_events()` lists them for picture overlays.
"""

# The .ass header lines below are fixed-format text that can't be wrapped
# ruff: noqa: E501

import json
import logging
import re
from pathlib import Path

from samclips.core import ffmpeg
from samclips.services.render.captions import ass_color, ass_time, censor, group_words
from samclips.services.studio import emoji
from samclips.services.studio.geometry import Plan
from samclips.services.studio.overlays import apply_casing
from samclips.services.studio.schemas import Captions, Project, ranges
from samclips.services.transcribe.schemas import Word

log = logging.getLogger(__name__)


class KeyedWord(Word):
    """A caption word on the output timeline + its key (source start time, e.g. "123.45")."""

    key: str = ""


# --------------------------------------------------------------------------- words


def _parse_srt_time(t: str) -> float:
    """'00:01:02,345' (or with a dot, or without hours) → seconds."""
    parts = re.split(r"[:,.]", t.strip())
    nums = [int(p) for p in parts]
    if len(nums) == 4:
        h, m, s, ms = nums
    else:
        h, (m, s, ms) = 0, nums[-3:]
    return h * 3600 + m * 60 + s + ms / 1000


def srt_words(text: str) -> list[Word]:
    """Read an .srt file's lines and share each line's time out over its words (by length)."""
    words: list[Word] = []
    # Blocks are separated by blank lines: [index], "start --> end", text lines
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        m = re.search(r"([\d:]+[,.]\d{1,3})\s*-->\s*([\d:]+[,.]\d{1,3})", block)
        if not m:
            continue
        a, b = _parse_srt_time(m.group(1)), _parse_srt_time(m.group(2))
        body = " ".join(block[m.end() :].split())
        body = re.sub(r"<[^>]+>|\{[^}]*\}", "", body)  # drop <i> / {\an8} style tags
        parts = body.split()
        if not parts or b <= a:
            continue
        # Longer words get more of the line's time
        total = sum(len(p) + 1 for p in parts)
        t = a
        for p in parts:
            dur = (b - a) * (len(p) + 1) / total
            words.append(Word(text=p, start=round(t, 3), end=round(t + dur, 3)))
            t += dur
    return words


def caption_words(project: Project, project_dir: Path) -> list[KeyedWord]:
    """Caption words of every used part, on the output timeline (empty list = no captions)."""
    c = project.captions
    if c.source == "none":
        return []
    raw_srt: list[Word] | None = None
    if c.source == "srt":
        path = project_dir / "media" / c.srt
        if not c.srt or not path.is_file():
            return []
        raw_srt = srt_words(path.read_text(encoding="utf-8-sig", errors="ignore"))
    sp = project.speed or 1.0
    out: list[KeyedWord] = []
    acc = 0.0  # where the current part starts on the output timeline (before speed)
    for a, b in ranges(project):
        part = (
            [w for w in raw_srt if a <= w.start < b] if raw_srt is not None else _auto_words(project, project_dir, a, b)
        )
        for w in part:
            out.append(
                KeyedWord(
                    text=w.text,
                    start=round((acc + w.start - a) / sp, 3),
                    end=round((acc + min(w.end, b) - a) / sp, 3),
                    key=f"{w.start:.2f}",
                )
            )
        acc += b - a
    return out


def _auto_words(project: Project, project_dir: Path, start: float, end: float) -> list[Word]:
    """Words of one part (SOURCE times): SamClips' own transcript, or Whisper on that audio (cached)."""
    # 1) The video came from SamClips → its transcript already exists
    if project.source.source_id is not None:
        words = _source_transcript_words(project.source.source_id, start, end)
        if words is not None:
            return words
    # 2) Whisper on just this part; cached per (start, end, language)
    cache = project_dir / "captions" / f"words_{start:.2f}_{end:.2f}_{project.captions.language or 'auto'}.json"
    if cache.is_file():
        rel = [Word(**w) for w in json.loads(cache.read_text(encoding="utf-8"))]
    else:
        cache.parent.mkdir(parents=True, exist_ok=True)
        wav = cache.with_suffix(".wav")
        ffmpeg.run_ffmpeg(
            ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", project.source.path, "-vn", "-ac", "1", "-ar", "16000", str(wav)]
        )  # fmt: skip
        from samclips.services.transcribe import service as transcribe

        transcript = transcribe.transcribe(wav, cache.with_name("transcript.json"), language=project.captions.language)
        rel = transcript.words
        cache.write_text(json.dumps([w.model_dump() for w in rel]), encoding="utf-8")
        wav.unlink(missing_ok=True)
        cache.with_name("audio16k.wav").unlink(missing_ok=True)
    # Whisper ran on the cut-out audio → its times start at 0; move them back onto the source
    return [Word(text=w.text, start=w.start + start, end=w.end + start) for w in rel]


def _source_transcript_words(source_id: int, start: float, end: float) -> list[Word] | None:
    """One part of a SamClips source's transcript, SOURCE times (None = no transcript)."""
    from samclips.core.db import session_scope
    from samclips.core.models import Source
    from samclips.services.transcribe.schemas import Transcript

    with session_scope() as s:
        src = s.get(Source, source_id)
        path = Path(src.transcript_path) if src and src.transcript_path else None
    if path is None or not path.is_file():
        return None
    return [w for w in Transcript.load(path).words if start <= w.start < end]


# --------------------------------------------------------------------------- shared helpers


def _alpha(opacity: float) -> str:
    """Opacity 0–1 → ASS alpha (00 = solid, FF = invisible)."""
    return f"{int((1 - max(0.0, min(1.0, opacity))) * 255):02X}"


def _esc(text: str) -> str:
    """Make text safe inside an ASS line (emoji removed: they are drawn as pictures instead)."""
    text = emoji.strip(text)
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def caption_groups(words: list[KeyedWord], c: Captions) -> list[list[KeyedWord]]:
    """Words grouped into on-screen lines (one word per line for one_by_one)."""
    if c.animation == "one_by_one":
        return [[w] for w in words]
    return group_words(words, c.max_words)


def _group_end(groups: list[list[KeyedWord]], gi: int, duration: float) -> float:
    """When line gi leaves the screen: shortly after its last word, never after the next line starts."""
    g = groups[gi]
    nxt = groups[gi + 1][0].start if gi + 1 < len(groups) else duration
    return max(g[0].start + 0.1, min(nxt, g[-1].end + 0.35))


def emoji_events(words: list[KeyedWord], project: Project, duration: float) -> list[tuple[float, float, str]]:
    """
    (start, end, emoji) for every caption line that shows an emoji above it: a picked word's
    emoji, or with auto emoji the first word in the line that has one.
    """
    c = project.captions
    if c.source == "none" or not words:
        return []
    out = []
    groups = caption_groups(words, c)
    for gi, g in enumerate(groups):
        pick = ""
        for w in g:
            ws = c.word_styles.get(w.key)
            pick = (ws.emoji if ws and ws.emoji else "") or (emoji.for_word(w.text) if c.auto_emoji else "")
            if pick:
                break
        if pick:
            out.append((g[0].start, _group_end(groups, gi, duration), pick))
    return out


# --------------------------------------------------------------------------- .ass


def build_ass(words: list[KeyedWord], project: Project, plan: Plan, duration: float) -> str:
    """The full .ass file for the captions (empty events when there are no words)."""
    c: Captions = project.captions
    s = plan.scale
    W, H = plan.width, plan.height
    size = int(c.size * s)
    outline = c.stroke.width * s if c.stroke.on else 0
    italic = -1 if c.italic else 0
    box_alpha = int((1 - c.banner.opacity) * 255)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{c.font},{size},{ass_color(c.color)},{ass_color(c.highlight)},{ass_color(c.stroke.color)},&H80000000,-1,{italic},0,0,100,100,{c.spacing * s:.1f},0,1,{outline:.1f},0,5,0,0,0,1
Style: Box,{c.font},{size},&HFF000000,&HFF000000,{ass_color(c.banner.color, box_alpha)},{ass_color(c.banner.color, box_alpha)},-1,{italic},0,0,100,100,{c.spacing * s:.1f},0,3,{c.banner.pad_x * s * 0.5:.1f},0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    if not words or c.source == "none":
        return header
    x, y = W // 2, int(H * c.y_pct / 100)
    pos = f"\\an5\\pos({x},{y})"
    hi, base = ass_color(c.highlight), ass_color(c.color)
    stroke_c = ass_color(c.stroke.color)
    events: list[str] = []

    def word_text(w: KeyedWord) -> str:
        """Censor (optional) → casing → ASS-safe (emoji removed)."""
        t = censor(w.text) if c.censor else w.text
        return _esc(apply_casing(t, c.casing))

    def styled(w: KeyedWord, t: str) -> tuple[str, str]:
        """(tags before, tags after) for a word that has its own style; ("", "") otherwise."""
        ws = c.word_styles.get(w.key)
        if ws is None:
            return "", ""
        on, off = "", ""
        if ws.color:
            on += f"\\1c{ass_color(ws.color)}"
            off += f"\\1c{base}"
        if ws.bold:
            # Captions are already bold; "bold" on a word makes it heavier with a thicker outline
            on += f"\\b1\\bord{outline * 1.4:.1f}"
            off += f"\\bord{outline:.1f}"
        if ws.italic and not c.italic:
            on, off = on + "\\i1", off + "\\i0"
        if ws.scale != 1:
            on += f"\\fscx{ws.scale * 100:.0f}\\fscy{ws.scale * 100:.0f}"
            off += "\\fscx100\\fscy100"
        if ws.box:
            # A thick, sharp outline in the box colour reads as a coloured box behind the word
            on += f"\\3c{ass_color(ws.box_color)}\\bord{size * 0.22:.1f}"
            off += f"\\3c{stroke_c}\\bord{outline:.1f}"
        return (f"{{{on}}}" if on else ""), (f"{{{off}}}" if off else "")

    def emit(a: float, b: float, text: str, plain: str, place: str = pos) -> None:
        """One caption event plus its banner / glow / shadow layers (same text, same place)."""
        a_t, b_t = ass_time(a), ass_time(b)
        if c.banner.style in ("fitted", "per_line"):
            events.append(f"Dialogue: 0,{a_t},{b_t},Box,,0,0,0,,{{{place}}}{plain}")
        elif c.banner.style == "full":
            # Full-width bar drawn as a rectangle shape behind the line
            bh = size * 1.3 + c.banner.pad_y * s * 2
            col = ass_color(c.banner.color)
            events.append(
                f"Dialogue: 0,{a_t},{b_t},Cap,,0,0,0,,{{\\an7\\pos(0,{y - bh / 2:.0f})\\bord0\\shad0\\1c{col}"
                f"\\1a&H{_alpha(c.banner.opacity)}&\\p1}}m 0 0 l {W} 0 {W} {bh:.0f} 0 {bh:.0f}{{\\p0}}"
            )
        if c.shadow.on:
            # Same text, moved by the shadow offset, in the shadow colour, softened with blur
            sx, sy = c.shadow.x * s, c.shadow.y * s
            shadow_place = re.sub(
                r"\\pos\((\d+),(\d+)\)",
                lambda m: f"\\pos({int(m.group(1)) + sx:.0f},{int(m.group(2)) + sy:.0f})",
                place,
            )
            shadow_place = re.sub(
                r"\\move\((\d+),(\d+),(\d+),(\d+)",
                lambda m: (
                    f"\\move({int(m.group(1)) + sx:.0f},{int(m.group(2)) + sy:.0f},{int(m.group(3)) + sx:.0f},{int(m.group(4)) + sy:.0f}"
                ),
                shadow_place,
            )
            sa = _alpha(c.shadow.opacity)
            shadow_alpha = "\\1a&H" + sa + "&\\3a&H" + sa + "&"
            events.append(
                f"Dialogue: 1,{a_t},{b_t},Cap,,0,0,0,,{{{shadow_place}\\1c{ass_color(c.shadow.color)}"
                f"\\3c{ass_color(c.shadow.color)}{shadow_alpha}\\blur{c.shadow.blur * s:.1f}}}{_layer_text(text, shadow_alpha)}"
            )
        if c.glow.on:
            # Glow = only a thick, blurred outline in the glow colour (the letters' fill is invisible)
            g = c.glow.intensity * s
            glow_alpha = "\\1a&HFF&\\3a&H" + _alpha(c.glow.opacity) + "&"
            events.append(
                f"Dialogue: 2,{a_t},{b_t},Cap,,0,0,0,,{{{place}\\bord{g:.1f}\\3c{ass_color(c.glow.color)}"
                f"{glow_alpha}\\blur{g:.1f}}}{_layer_text(text, glow_alpha)}"
            )
        events.append(f"Dialogue: 3,{a_t},{b_t},Cap,,0,0,0,,{{{place}}}{text}")

    groups = caption_groups(words, c)
    for gi, group in enumerate(groups):
        g_end = _group_end(groups, gi, duration)
        texts = [word_text(w) for w in group]
        plain = " ".join(texts)

        def word_with_style(j: int, inner: str, group=group, texts=texts) -> str:  # noqa: ANN001 - bound now
            """A word's own style wrapped around `inner` (already animated text)."""
            on, off = styled(group[j], texts[j])
            return f"{on}{inner}{off}"

        # --- Whole-line animations: one event for the line ---
        if c.animation in ("static", "karaoke", "letters"):
            if c.animation == "static":
                line = " ".join(word_with_style(j, t) for j, t in enumerate(texts))
            elif c.animation == "karaoke":
                # \kf = colour sweep; the line starts in the normal colour (\2c) and fills with the highlight (\1c)
                parts, cur = [], group[0].start
                for j, w in enumerate(group):
                    lead = max(0, round((w.start - cur) * 100))
                    dur = max(1, round((w.end - w.start) * 100))
                    if lead:
                        parts.append(f"{{\\k{lead}}}")
                    parts.append(word_with_style(j, f"{{\\kf{dur}}}{texts[j]}") + " ")
                    cur = w.end
                line = f"{{\\1c{hi}\\2c{base}}}" + "".join(parts).rstrip()
            else:
                # Typewriter: every letter fades in at its moment inside its word's time
                parts = []
                for j, w in enumerate(group):
                    t0 = (w.start - group[0].start) * 1000
                    span = max(60.0, (w.end - w.start) * 1000)
                    letters = ""
                    for k, ch in enumerate(texts[j]):
                        at = int(t0 + span * k / max(1, len(texts[j])))
                        letters += f"{{\\alpha&HFF&\\t({at},{at + 40},\\alpha&H00&)}}{ch}"
                    parts.append(word_with_style(j, letters))
                line = " ".join(parts)
            emit(group[0].start, g_end, line, plain)
            continue

        # --- Per-word animations: one event per spoken word ---
        for i, w in enumerate(group):
            a = w.start
            b = group[i + 1].start if i + 1 < len(group) else g_end
            b = max(a + 0.05, min(b, g_end))
            if c.animation == "one_by_one":
                pop = "{\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)}"
                emit(a, g_end, word_with_style(0, pop + texts[0]), texts[0])
                break
            parts = []
            for j, t in enumerate(texts):
                if j == i:
                    if c.animation == "pop_in":
                        core = f"{{\\1c{hi}\\fscx80\\fscy80\\t(0,120,0.5,\\fscx100\\fscy100)}}{t}{{\\1c{base}}}"
                    elif c.animation == "bounce":
                        core = f"{{\\1c{hi}\\fscx70\\fscy70\\t(0,90,\\fscx118\\fscy118)\\t(90,170,\\fscx100\\fscy100)}}{t}{{\\1c{base}}}"
                    elif c.animation == "box_pop":
                        core = (
                            f"{{\\3c{hi}\\bord{size * 0.22:.1f}\\fscx85\\fscy85\\t(0,110,\\fscx100\\fscy100)}}{t}"
                            f"{{\\3c{stroke_c}\\bord{outline:.1f}}}"
                        )
                    elif c.animation == "fade_in":
                        core = f"{{\\1c{hi}\\alpha&HFF&\\t(0,160,\\alpha&H00&)}}{t}{{\\1c{base}}}"
                    else:  # highlight / pop_in_full / build_up / slide_up
                        core = f"{{\\1c{hi}}}{t}{{\\1c{base}}}"
                    parts.append(word_with_style(j, core))
                elif j > i and c.animation in ("build_up", "fade_in"):
                    # Not spoken yet → invisible but still taking its space (the line doesn't jump)
                    parts.append(f"{{\\alpha&HFF&}}{t}{{\\alpha&H00&}}")
                else:
                    parts.append(word_with_style(j, t))
            line = " ".join(parts)
            place = pos
            if i == 0 and c.animation == "pop_in_full":
                # The whole line pops once, when it first appears
                line = "{\\fscx80\\fscy80\\t(0,150,0.5,\\fscx100\\fscy100)}" + line
            if i == 0 and c.animation == "slide_up":
                # The line slides up 40 px and fades in when it first appears
                place = f"\\an5\\move({x},{y + int(40 * s)},{x},{y},0,180)\\fad(140,0)"
            # The banner box must only cover the words that are visible
            box_text = " ".join(texts[: i + 1]) if c.animation in ("build_up", "fade_in") else plain
            emit(a, b, line, box_text, place)
    return header + "\n".join(events) + "\n"


def _layer_text(text: str, visible: str) -> str:
    """
    The caption text for a shadow / glow copy: one colour (highlight tags removed), and where the
    main line makes a word visible again ("\\alpha&H00&" after a build-up word) the copy uses its
    own transparency `visible` instead, so hidden words stay hidden in the copy too.
    """
    text = re.sub(r"\\[12]c&H[0-9A-Fa-f]+&", "", text)
    return text.replace("\\alpha&H00&", visible).replace("{}", "")
