"""
indexer/analyze.py — measure the style of each Short (a "style fingerprint").

Measured with Python (no AI):
    duration, camera cuts per 10 s, words per second, how much of the clip has speech,
    when the first word is spoken, and the words said in the first 3 seconds (the hook)
Judged by Claude from contact sheets (8 Shorts per image, 3 frames each → few calls):
    captions (yes/no, word-by-word or lines, colours, position, font look, uppercase),
    layout (facecam top + gameplay, full face, gameplay only, ...), hook text overlay, emojis
"""

import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np

from samclips.core import claude, ffmpeg
from samclips.services.indexer.collect import Candidate, YouTubeBlocked, _is_block, base_opts
from samclips.services.render.assets import FONTS
from samclips.services.transcribe import service as transcribe
from samclips.services.vision.frames import grab_frame
from samclips.services.vision.shots import detect_cuts

log = logging.getLogger(__name__)

# Size of one frame on a contact sheet (vertical, like a Short)
_CELL_W, _CELL_H = 180, 320
CLIPS_PER_SHEET = 8


@dataclass
class Fingerprint:
    """Everything we measured about one Short."""

    id: str
    group: str  # viral | normal
    title: str
    viral_score: float
    duration: float = 0.0
    cuts_per_10s: float = 0.0
    words_per_sec: float = 0.0
    speech_ratio: float = 0.0  # share of the clip with someone talking
    first_word_sec: float = 0.0
    hook_words: str = ""  # what's said in the first 3 seconds
    visual: dict = field(default_factory=dict)  # Claude's judgement (captions, layout, ...)

    def to_dict(self) -> dict:
        """Plain dict for JSON files."""
        return asdict(self)


def download_short(c: Candidate, folder: Path, info: dict | None = None) -> Path | None:
    """
    Download one Short at ≤720p (enough to judge style; small files). None if it fails.

    `info` = the details already fetched by collect.fetch_details: re-using them means
    YouTube is NOT asked about this video a second time (half the requests).
    Raises YouTubeBlocked at YouTube's bot wall so the whole run stops right away.
    """
    from yt_dlp import YoutubeDL

    target = folder / f"{c.id}.mp4"
    if target.exists():
        return target
    # Shared polite pacing + optional browser login (see collect.base_opts)
    opts = {
        **base_opts(),
        "format": "bv*[height<=1280][height>=480]+ba/b[height<=1280]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(folder / f"{c.id}.%(ext)s"),
        # Slow/unstable connections: wait longer for data and retry dropped pieces
        # (real run: 8 of 15 Shorts failed with "Read timed out" after the 20 s default)
        "socket_timeout": 60,
        "retries": 10,
        "fragment_retries": 10,
    }
    try:
        with YoutubeDL(opts) as ydl:
            if info is not None:
                ydl.process_ie_result(info, download=True)  # download from the saved details
            else:
                ydl.download([c.url])
    except Exception as exc:  # pragma: no cover - network dependent
        if _is_block(exc):
            raise YouTubeBlocked(str(exc)) from exc
        log.warning("Download failed for %s: %s", c.id, exc)
        return None
    return target if target.exists() else None


def measure(c: Candidate, video: Path, work_dir: Path) -> Fingerprint:
    """Measure the non-visual style numbers of one Short."""
    fp = Fingerprint(id=c.id, group=c.group, title=c.title, viral_score=c.viral_score)
    info = ffmpeg.probe(video)
    fp.duration = round(info.duration, 2)

    # Editing pace: camera cuts per 10 seconds
    cuts = detect_cuts(video, 0.0, info.duration)
    fp.cuts_per_10s = round(len(cuts) / max(1.0, info.duration) * 10, 2)

    # Speech: transcript → words per second, speech share, first word time, hook words
    if info.has_audio:
        t = transcribe.transcribe(video, work_dir / f"{c.id}.transcript.json")
        if t.words:
            spoken = sum(w.end - w.start for w in t.words)
            fp.words_per_sec = round(len(t.words) / max(1.0, info.duration), 2)
            fp.speech_ratio = round(min(1.0, spoken / max(1.0, info.duration)), 2)
            fp.first_word_sec = round(t.words[0].start, 2)
            fp.hook_words = " ".join(w.text for w in t.words if w.start < 3.0)
    return fp


def build_sheet(items: list[tuple[int, Path]], out_path: Path) -> Path:
    """
    Contact sheet image: 2 columns x 4 rows of Shorts, each Short = 3 frames (20%, 50%, 80%)
    with its number written in the corner. Claude refers to Shorts by these numbers.
    """
    rows = []
    for number, video in items:
        info = ffmpeg.probe(video)
        cells = []
        for frac in (0.2, 0.5, 0.8):
            frame = grab_frame(video, info, info.duration * frac, width=360)
            cell = np.zeros((_CELL_H, _CELL_W, 3), dtype=np.uint8)
            if frame is not None:
                # Fit the frame into the cell (Shorts are vertical; horizontal videos get bars)
                h, w = frame.shape[:2]
                scale = min(_CELL_W / w, _CELL_H / h)
                small = cv2.resize(frame, (int(w * scale), int(h * scale)))
                y, x = (_CELL_H - small.shape[0]) // 2, (_CELL_W - small.shape[1]) // 2
                cell[y : y + small.shape[0], x : x + small.shape[1]] = small
            cells.append(cell)
        strip = np.hstack(cells)
        # Big readable number on a red tag
        cv2.rectangle(strip, (0, 0), (70, 40), (0, 0, 200), -1)
        cv2.putText(strip, f"#{number}", (6, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
        rows.append(strip)

    # Pad to a full grid, then arrange as 2 columns
    blank = np.zeros_like(rows[0])
    while len(rows) % 2:
        rows.append(blank)
    half = len(rows) // 2
    grid = np.hstack([np.vstack(rows[:half]), np.vstack(rows[half:])])
    cv2.imwrite(str(out_path), grid, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return out_path


# What Claude reports for each Short on a sheet
_VISUAL_ITEM = {
    "type": "object",
    "properties": {
        "number": {"type": "integer"},
        "has_captions": {"type": "boolean"},
        "caption_style": {"type": "string", "enum": ["word_by_word", "short_lines", "full_sentences", "none"]},
        "caption_color": {"type": "string", "description": "hex like #FFFFFF"},
        "highlight_color": {"type": "string", "description": "hex of the highlighted word, or empty"},
        "caption_position": {"type": "string", "enum": ["upper", "center", "lower", "none"]},
        "caption_font": {"type": "string", "enum": [*FONTS.keys(), "other"]},
        "uppercase": {"type": "boolean"},
        "words_on_screen": {"type": "integer"},
        "layout": {
            "type": "string",
            "enum": ["facecam_top_gameplay_bottom", "full_face", "full_gameplay", "fit_with_blur",
                     "two_people_stacked", "other"],
        },
        "hook_text_overlay": {"type": "boolean"},
        "emojis": {"type": "boolean"},
    },
    "required": ["number", "has_captions", "caption_style", "caption_color", "highlight_color",
                 "caption_position", "caption_font", "uppercase", "words_on_screen", "layout",
                 "hook_text_overlay", "emojis"],
}  # fmt: skip
_VISUAL_SCHEMA = {
    "type": "object",
    "properties": {"clips": {"type": "array", "items": _VISUAL_ITEM}},
    "required": ["clips"],
}


def judge_visuals(sheet: Path, numbers: list[int]) -> dict[int, dict]:
    """Ask Claude to describe the captions and layout of every Short on one contact sheet."""
    prompt = (
        "This contact sheet shows short vertical videos (TikTok/Shorts/Reels). Each row strip is ONE video "
        f"(3 frames: early, middle, late), labelled with a red #number. Videos on this sheet: {numbers}.\n"
        "For every video describe its burned-in captions and layout. caption_font: pick the closest of the "
        "listed fonts by look (Anton/Bebas Neue = tall condensed, Archivo Black = wide heavy, Luckiest Guy/"
        "Bangers = rounded cartoon), or 'other'. hook_text_overlay = a text box/title shown on top of the "
        "video (not captions). Ignore the red number tags."
    )
    try:
        answer = claude.ask_json(prompt, _VISUAL_SCHEMA, purpose="index_visuals", images=[sheet])
    except claude.ClaudeLimitError:
        raise
    except claude.ClaudeError as exc:
        log.warning("Claude could not judge sheet %s: %s", sheet.name, exc)
        return {}
    return {int(item["number"]): item for item in answer.get("clips", []) if int(item.get("number", -1)) in numbers}
