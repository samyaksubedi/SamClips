"""
transcribe/speakers.py — "who is speaking" for captions (PLAN Phase 2e, Part B).

Problem: in GTA story mode the game's characters talk too, and in Kai Cenat's streams several
people talk — Whisper writes it all down as if the streamer said it, so captions show NPC lines.

Fix, per clip (only the moment being rendered):
    1. the moment's audio, voices only (Demucs — the same track caption timing uses, align.py)
    2. pyannote speaker diarization ("speaker-diarization-community-1", pyannote 4, GPU) → speaker turns
       [(0.0, 3.2, "SPEAKER_00"), (3.2, 4.0, "SPEAKER_01"), …]
    3. every word gets the speaker whose turn overlaps it most
    4. the STREAMER = the speaker with the most talking time in the clip (the streamer talks
       most in their own stream; a stored voice print per creator is a later upgrade)
    5. caption policy (setting `caption_speakers`):
         all            caption everyone (default — same as before)
         streamer_only  drop words said by other speakers from the captions

Setup (once): pyannote's model is free but "gated":
    1. make a Hugging Face account → accept the terms on
       https://huggingface.co/pyannote/speaker-diarization-community-1
    2. create a READ token at https://huggingface.co/settings/tokens
    3. .env:  SAMCLIPS_HF_TOKEN=hf_…   and   SAMCLIPS_CAPTION_SPEAKERS=streamer_only
    4. install the extra:  uv sync --extra speakers   (stop the worker first)
Without a token or the package, nothing changes (captions show every word, as before).

Never raises into the renderer: any problem → the words come back unchanged.
"""

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from samclips.config import get_settings
from samclips.services.transcribe.schemas import Word

log = logging.getLogger(__name__)

PIPELINE_NAME = "pyannote/speaker-diarization-community-1"  # pyannote 4 (works with huggingface_hub 1.x+)
_SR = 16_000
_lock = threading.Lock()  # the model is loaded once and used by one render at a time
_pipeline = None


@dataclass
class Turn:
    """One stretch of time in which one speaker talks (seconds on the SOURCE timeline)."""

    start: float
    end: float
    speaker: str


def available() -> bool:
    """True when diarization can run: a token is set and pyannote is installed."""
    if not get_settings().hf_token:
        return False
    try:
        import pyannote.audio  # noqa: F401
    except ImportError:
        return False
    return True


def caption_words(video: Path, words: list[Word], start: float, end: float) -> list[Word]:
    """
    The words of [start, end] that should be CAPTIONED under the `caption_speakers` policy.
    'all' (or diarization not set up) → `words` unchanged.
    """
    policy = get_settings().caption_speakers
    if policy == "all" or not words:
        return words
    if not available():
        log.debug("caption_speakers=%s but diarization isn't set up (token / pyannote) — captioning all", policy)
        return words
    try:
        turns = diarize(video, start, end)
    except Exception:
        log.warning("Speaker diarization failed — captioning every word", exc_info=True)
        return words
    return filter_streamer(words, turns)


def diarize(video: Path, start: float, end: float) -> list[Turn]:
    """Speaker turns inside [start, end] of the video (times on the source timeline)."""
    import torch

    from samclips.services.transcribe import align

    pad = align.PAD_SEC
    a = max(0.0, start - pad)
    with _lock:
        # Voices only (Demucs) at 16 kHz mono — same audio the caption aligner uses
        audio = align._load_audio(video, a, end + pad, isolate_voice=True)
        pipeline = _get_pipeline()
        waveform = torch.from_numpy(audio.copy())[None]  # (1, n)
        result = pipeline({"waveform": waveform, "sample_rate": _SR})
    # pyannote 3.x returns an Annotation; 4.x returns an object with .speaker_diarization
    annotation = getattr(result, "speaker_diarization", result)
    turns = [
        Turn(seg.start + a, seg.end + a, str(label)) for seg, _track, label in annotation.itertracks(yield_label=True)
    ]
    log.info("Diarization: %d turns, %d speakers", len(turns), len({t.speaker for t in turns}))
    return turns


def _get_pipeline():  # noqa: ANN202 - pyannote type imported lazily
    """Load the pyannote pipeline once (GPU when available) with the Hugging Face token."""
    global _pipeline
    if _pipeline is None:
        import torch
        from pyannote.audio import Pipeline

        token = get_settings().hf_token
        try:  # pyannote 4.x takes `token=`, 3.x `use_auth_token=`
            pipe = Pipeline.from_pretrained(PIPELINE_NAME, token=token)
        except TypeError:
            pipe = Pipeline.from_pretrained(PIPELINE_NAME, use_auth_token=token)
        if pipe is None:
            raise RuntimeError(f"Couldn't load {PIPELINE_NAME} — accept its terms on Hugging Face first")
        if torch.cuda.is_available():
            pipe.to(torch.device("cuda"))
        _pipeline = pipe
    return _pipeline


# ---------------------------------------------------------------- pure logic (tested)


def speaker_of(word: Word, turns: list[Turn]) -> str | None:
    """The speaker whose turns overlap this word the most (None = nobody's turn covers it)."""
    best, best_overlap = None, 0.0
    for t in turns:
        overlap = min(word.end, t.end) - max(word.start, t.start)
        if overlap > best_overlap:
            best, best_overlap = t.speaker, overlap
    if best is None:
        # A word in a tiny gap between turns → the nearest turn (within 0.3 s)
        mid = (word.start + word.end) / 2
        near = [(min(abs(mid - t.start), abs(mid - t.end)), t.speaker) for t in turns]
        near = [n for n in near if n[0] <= 0.3]
        if near:
            best = min(near)[1]
    return best


def main_speaker(turns: list[Turn]) -> str | None:
    """The speaker with the most talking time (= the streamer in their own stream)."""
    totals: dict[str, float] = {}
    for t in turns:
        totals[t.speaker] = totals.get(t.speaker, 0.0) + (t.end - t.start)
    return max(totals, key=totals.get) if totals else None


def filter_streamer(words: list[Word], turns: list[Turn]) -> list[Word]:
    """
    Keep the main speaker's words (and words nobody's turn covers — better a caption too many
    than missing the streamer). One speaker only / no turns → all words.
    """
    streamer = main_speaker(turns)
    if streamer is None or len({t.speaker for t in turns}) < 2:
        return words
    kept = [w for w in words if speaker_of(w, turns) in (streamer, None)]
    log.info("Captions: kept %d of %d words (speaker %s = streamer)", len(kept), len(words), streamer)
    return kept
