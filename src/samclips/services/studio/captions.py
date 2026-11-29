"""
studio/captions.py — caption words for the trimmed part, and the styled .ass subtitle file.

Where the words come from (Captions.source):
    auto   the SamClips transcript when the video came from SamClips, otherwise Whisper runs on
           just the trimmed part (cached in the project folder, so it runs once per trim)
    srt    an imported .srt file; each line's time is shared out over its words
    none   no captions

Animations (Captions.animation), all done with ASS override tags so ffmpeg burns them in:
    pop_in        the spoken word pops from 80% to 100% size and takes the highlight colour
    pop_in_full   the whole line pops in when it appears; spoken word highlighted
    one_by_one    only the spoken word is on screen
    build_up      words appear one after another as they are spoken (line builds up)
    highlight     whole line shown, spoken word in the highlight colour
    static        whole line shown, no highlight
Effects: stroke (outline), drop shadow, glow (a blurred copy underneath), banner box.
"""

# The .ass header lines below are fixed-format text that can't be wrapped
# ruff: noqa: E501

import json
import logging
import re
from pathlib import Path

from samclips.core import ffmpeg
from samclips.services.render.captions import ass_color, ass_time, censor, group_words
from samclips.services.studio.geometry import Plan
from samclips.services.studio.overlays import apply_casing
from samclips.services.studio.schemas import Captions, Project
from samclips.services.transcribe.schemas import Word

log = logging.getLogger(__name__)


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


def caption_words(project: Project, project_dir: Path) -> list[Word]:
    """
    Words of the trimmed part on the CLIP's timeline (0 = trim start, already divided by the
    playback speed). Empty list = no captions.
    """
    c = project.captions
    start, end = project.trim.start, project.trim.end or project.source.duration
    if c.source == "none":
        return []
    if c.source == "srt":
        path = project_dir / "media" / c.srt
        if not c.srt or not path.is_file():
            return []
        raw = srt_words(path.read_text(encoding="utf-8-sig", errors="ignore"))
        # An .srt is usually for the WHOLE video → keep the trimmed part, shift it to 0
        words = [Word(text=w.text, start=w.start - start, end=w.end - start) for w in raw if start <= w.start < end]
    else:
        words = _auto_words(project, project_dir, start, end)
    # Faster / slower playback moves every word in time
    sp = project.speed or 1.0
    return [Word(text=w.text, start=round(w.start / sp, 3), end=round(w.end / sp, 3)) for w in words]


def _auto_words(project: Project, project_dir: Path, start: float, end: float) -> list[Word]:
    """Words from SamClips' own transcript, or Whisper on the trimmed audio (cached)."""
    # 1) The video came from SamClips → its transcript already exists
    if project.source.source_id is not None:
        words = _source_transcript_words(project.source.source_id, start, end)
        if words is not None:
            return words
    # 2) Whisper on just this part; cached per (start, end, language)
    cache = project_dir / "captions" / f"words_{start:.2f}_{end:.2f}_{project.captions.language or 'auto'}.json"
    if cache.is_file():
        return [Word(**w) for w in json.loads(cache.read_text(encoding="utf-8"))]
    cache.parent.mkdir(parents=True, exist_ok=True)
    wav = cache.with_suffix(".wav")
    ffmpeg.run_ffmpeg(
        ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", project.source.path, "-vn", "-ac", "1", "-ar", "16000", str(wav)]  # noqa: E501
    )  # fmt: skip
    from samclips.services.transcribe import service as transcribe

    transcript = transcribe.transcribe(wav, cache.with_name("transcript.json"), language=project.captions.language)
    words = transcript.words
    cache.write_text(json.dumps([w.model_dump() for w in words]), encoding="utf-8")
    wav.unlink(missing_ok=True)
    cache.with_name("audio16k.wav").unlink(missing_ok=True)
    return words


def _source_transcript_words(source_id: int, start: float, end: float) -> list[Word] | None:
    """The trimmed part of a SamClips source's transcript, shifted to start at 0 (None = no transcript)."""
    from samclips.core.db import session_scope
    from samclips.core.models import Source
    from samclips.services.transcribe.schemas import Transcript

    with session_scope() as s:
        src = s.get(Source, source_id)
        path = Path(src.transcript_path) if src and src.transcript_path else None
    if path is None or not path.is_file():
        return None
    words = Transcript.load(path).words
    return [Word(text=w.text, start=w.start - start, end=w.end - start) for w in words if start <= w.start < end]


# --------------------------------------------------------------------------- .ass


def _alpha(opacity: float) -> str:
    """Opacity 0–1 → ASS alpha (00 = solid, FF = invisible)."""
    return f"{int((1 - max(0.0, min(1.0, opacity))) * 255):02X}"


def _esc(text: str) -> str:
    """Make text safe inside an ASS line."""
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(words: list[Word], project: Project, plan: Plan, duration: float) -> str:
    """The full .ass file for the captions (empty events when there are no words)."""
    c: Captions = project.captions
    s = plan.scale
    W, H = plan.width, plan.height
    size = int(c.size * s)
    outline = c.stroke.width * s if c.stroke.on else 0
    shad = 0  # the drop shadow is drawn as its own layer (below), so the main style has none
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{c.font},{size},{ass_color(c.color)},{ass_color(c.highlight)},{ass_color(c.stroke.color)},&H80000000,-1,0,0,0,100,100,{c.spacing * s:.1f},0,1,{outline:.1f},{shad},5,0,0,0,1
Style: Box,{c.font},{size},&HFF000000,&HFF000000,{ass_color(c.banner.color, int((1 - c.banner.opacity) * 255))},{ass_color(c.banner.color, int((1 - c.banner.opacity) * 255))},-1,0,0,0,100,100,{c.spacing * s:.1f},0,3,{c.banner.pad_x * s * 0.5:.1f},0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    if not words or c.source == "none":
        return header
    x, y = W // 2, int(H * c.y_pct / 100)
    pos = f"\\an5\\pos({x},{y})"
    hi, base = ass_color(c.highlight), ass_color(c.color)
    events: list[str] = []

    def word_text(w: Word) -> str:
        """Censor (optional) → casing → ASS-safe."""
        t = censor(w.text) if c.censor else w.text
        return _esc(apply_casing(t, c.casing))

    def emit(a: float, b: float, text: str, plain: str) -> None:
        """One caption event plus its banner / glow / shadow layers (same text, same place)."""
        a_t, b_t = ass_time(a), ass_time(b)
        if c.banner.style in ("fitted", "per_line"):
            events.append(f"Dialogue: 0,{a_t},{b_t},Box,,0,0,0,,{{{pos}}}{plain}")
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
            sx, sy = x + c.shadow.x * s, y + c.shadow.y * s
            sa = _alpha(c.shadow.opacity)
            shadow_alpha = "\\1a&H" + sa + "&\\3a&H" + sa + "&"
            events.append(
                f"Dialogue: 1,{a_t},{b_t},Cap,,0,0,0,,{{\\an5\\pos({sx:.0f},{sy:.0f})\\1c{ass_color(c.shadow.color)}"
                f"\\3c{ass_color(c.shadow.color)}{shadow_alpha}"
                f"\\blur{c.shadow.blur * s:.1f}}}{_layer_text(text, shadow_alpha)}"
            )
        if c.glow.on:
            # Glow = only a thick, blurred outline in the glow colour (the letters' fill is invisible)
            g = c.glow.intensity * s
            glow_alpha = "\\1a&HFF&\\3a&H" + _alpha(c.glow.opacity) + "&"
            events.append(
                f"Dialogue: 2,{a_t},{b_t},Cap,,0,0,0,,{{{pos}\\bord{g:.1f}\\3c{ass_color(c.glow.color)}"
                f"{glow_alpha}\\blur{g:.1f}}}{_layer_text(text, glow_alpha)}"
            )
        events.append(f"Dialogue: 3,{a_t},{b_t},Cap,,0,0,0,,{{{pos}}}{text}")

    # --- One word on screen at a time ---
    if c.animation == "one_by_one":
        for i, w in enumerate(words):
            nxt = words[i + 1].start if i + 1 < len(words) else w.end + 0.2
            end = max(w.start + 0.08, min(nxt, w.end + 0.4))
            t = word_text(w)
            pop = "{\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)}"
            emit(w.start, end, pop + t, t)
        return header + "\n".join(events) + "\n"

    # --- Groups of a few words ---
    groups = group_words(words, c.max_words)
    for gi, group in enumerate(groups):
        next_start = groups[gi + 1][0].start if gi + 1 < len(groups) else duration
        texts = [word_text(w) for w in group]
        plain = " ".join(texts)
        g_end = min(next_start, group[-1].end + 0.35)
        if c.animation == "static":
            emit(group[0].start, g_end, plain, plain)
            continue
        for i, w in enumerate(group):
            a = w.start
            b = group[i + 1].start if i + 1 < len(group) else g_end
            b = max(a + 0.05, min(b, next_start))
            parts = []
            for j, t in enumerate(texts):
                if j == i:
                    if c.animation == "pop_in":
                        parts.append(f"{{\\1c{hi}\\fscx80\\fscy80\\t(0,120,0.5,\\fscx100\\fscy100)}}{t}{{\\1c{base}}}")
                    else:
                        parts.append(f"{{\\1c{hi}}}{t}{{\\1c{base}}}")
                elif j > i and c.animation == "build_up":
                    # Not spoken yet → invisible but still taking its space (the line doesn't jump)
                    parts.append(f"{{\\alpha&HFF&}}{t}{{\\alpha&H00&}}")
                else:
                    parts.append(t)
            line = " ".join(parts)
            # pop_in_full: the whole line pops once, when it first appears
            if c.animation == "pop_in_full" and i == 0:
                line = "{\\fscx80\\fscy80\\t(0,150,0.5,\\fscx100\\fscy100)}" + line
            # The banner box must only cover the words that are visible
            box_text = " ".join(texts[: i + 1]) if c.animation == "build_up" else plain
            emit(a, b, line, box_text)
    return header + "\n".join(events) + "\n"


def _layer_text(text: str, visible: str) -> str:
    """
    The caption text for a shadow / glow copy: one colour (word highlight tags removed), and
    where the main line makes a word visible again ("\\alpha&H00&" after a build-up word) the
    copy uses its own transparency `visible` instead, so hidden words stay hidden in the copy too.
    """
    text = re.sub(r"\\1c&H[0-9A-Fa-f]+&", "", text)
    return text.replace("\\alpha&H00&", visible).replace("{}", "")
