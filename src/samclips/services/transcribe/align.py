"""
transcribe/align.py — precise word timing for captions (PLAN Phase 2e, Part A).

Problem (measured 2026-11-20): Whisper's word timestamps are off by ±0.2 s normally and up to
1–1.5 s with loud game audio / music / overlapping voices → captions out of sync with the voice.

Fix, per clip (only the moment being rendered, so it's cheap):
    1. cut the moment's audio from the source (+1 s on each side)
    2. Demucs (htdemucs) keeps only the VOICES (drops game music / explosions / effects)
    3. wav2vec2 forced alignment (torchaudio MMS_FA, multilingual) places Whisper's own words on
       that voice track to ~20–50 ms
    4. sanity checks: a word the aligner moved by > MAX_SHIFT_SEC keeps Whisper's time (alignment
       slipped there), times stay in order; anything failing → Whisper's times unchanged

Words without Latin letters (numbers, Devanagari) can't be aligned by MMS_FA without romanising;
they're placed between their aligned neighbours.
"""

import logging
import re
import subprocess
import threading
from pathlib import Path

import numpy as np

from samclips.services.transcribe.schemas import Word

log = logging.getLogger(__name__)

PAD_SEC = 1.0  # extra audio on each side of the moment (words at the edges align better)
MAX_SHIFT_SEC = 2.0  # aligned time this far from Whisper's = the alignment slipped → keep Whisper's
_SR = 16_000  # aligner sample rate
_DEMUCS_SR = 44_100  # Demucs sample rate (stereo)

_lock = threading.Lock()  # models are loaded once and used by one job at a time
_models: dict = {}


def refine_words(video: Path, words: list[Word], start: float, end: float, *, isolate_voice: bool = True) -> list[Word]:
    """
    Return `words` with precise times for the ones inside [start, end] (others unchanged).
    Never raises: on any problem the original words come back.
    """
    inside = [i for i, w in enumerate(words) if start - PAD_SEC <= w.start < end + PAD_SEC]
    if len(inside) < 2:
        return words
    a = max(0.0, start - PAD_SEC)
    b = end + PAD_SEC
    try:
        with _lock:
            audio = _load_audio(video, a, b, isolate_voice)
            times = _align([words[i].text for i in inside], audio)
    except Exception:
        log.warning("Word alignment failed — keeping Whisper's timing", exc_info=True)
        return words
    out = list(words)
    moved = kept = 0
    for idx, t in zip(inside, times, strict=True):
        w = words[idx]
        if t is None:
            continue
        s, e = t[0] + a, t[1] + a
        if abs(s - w.start) > MAX_SHIFT_SEC:
            kept += 1
            continue
        out[idx] = Word(text=w.text, start=round(s, 3), end=round(max(e, s + 0.05), 3))
        moved += 1
    _fill_and_order(out, inside)
    shifts = [abs(out[i].start - words[i].start) for i in inside]
    log.info(
        "Aligned %d/%d words (median shift %.2fs, max %.2fs, %d kept Whisper time)",
        moved, len(inside), float(np.median(shifts)), max(shifts), kept,
    )  # fmt: skip
    return out


# ---------------------------------------------------------------- audio


def _load_audio(video: Path, a: float, b: float, isolate_voice: bool) -> np.ndarray:
    """Mono 16 kHz float32 audio of [a, b] — voices only when `isolate_voice`."""
    if not isolate_voice:
        return _ffmpeg_pcm(video, a, b, _SR, 1)
    import torch
    import torchaudio.functional as AF

    model = _demucs()
    stereo = _ffmpeg_pcm(video, a, b, _DEMUCS_SR, 2).reshape(-1, 2).T  # (2, n)
    from demucs.apply import apply_model

    device = _device()
    mix = torch.from_numpy(stereo.copy()).to(device)
    ref = mix.mean(0)
    mix = (mix - ref.mean()) / (ref.std() + 1e-8)  # Demucs' usual normalisation
    with torch.inference_mode():
        sources = apply_model(model, mix[None], device=device, split=True, overlap=0.1, progress=False)[0]
    vocals = sources[model.sources.index("vocals")] * (ref.std() + 1e-8) + ref.mean()
    voice = AF.resample(vocals.mean(0).float().cpu(), _DEMUCS_SR, _SR)
    return voice.numpy().astype(np.float32)


def _ffmpeg_pcm(video: Path, a: float, b: float, sr: int, channels: int) -> np.ndarray:
    """Decode [a, b] of the video's audio to float32 PCM."""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(video),
        "-vn", "-ac", str(channels), "-ar", str(sr), "-f", "f32le", "-",
    ]  # fmt: skip
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


# ---------------------------------------------------------------- alignment


def _align(texts: list[str], audio: np.ndarray) -> list[tuple[float, float] | None]:
    """(start, end) in seconds within `audio` for each word (None = couldn't be aligned)."""
    import torch

    bundle, model, tokenizer, aligner = _mms()
    norm = [_normalise(t) for t in texts]
    usable = [i for i, n in enumerate(norm) if n]
    if len(usable) < 2:
        raise ValueError("not enough alignable words")
    wave = torch.from_numpy(audio)[None].to(_device())
    with torch.inference_mode():
        emission, _ = model(wave)
    spans = aligner(emission[0], tokenizer([norm[i] for i in usable]))
    sec_per_frame = audio.shape[0] / _SR / emission.shape[1]
    result: list[tuple[float, float] | None] = [None] * len(texts)
    for i, span in zip(usable, spans, strict=True):
        result[i] = (span[0].start * sec_per_frame, span[-1].end * sec_per_frame)
    return result


def _normalise(text: str) -> str:
    """What MMS_FA can read: lower-case a–z and apostrophes ('Don't!' → "don't", '30' → '')."""
    return re.sub(r"[^a-z']", "", text.lower().replace("’", "'")).strip("'")


def _fill_and_order(words: list[Word], inside: list[int]) -> None:
    """Keep times increasing; words left unaligned sit between their neighbours."""
    for k, idx in enumerate(inside):
        prev_end = words[inside[k - 1]].end if k else None
        w = words[idx]
        if prev_end is not None and w.start < prev_end - 0.02:
            # Overlap with the previous word → start right after it (keep a minimal length)
            start = prev_end
            words[idx] = Word(text=w.text, start=round(start, 3), end=round(max(w.end, start + 0.05), 3))


# ---------------------------------------------------------------- models (loaded once)


def _device() -> str:
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def _mms():  # noqa: ANN202
    """torchaudio's multilingual forced-alignment bundle (downloaded once, ~1.2 GB)."""
    if "mms" not in _models:
        import torchaudio

        bundle = torchaudio.pipelines.MMS_FA
        model = bundle.get_model(with_star=False).to(_device()).eval()
        _models["mms"] = (bundle, model, bundle.get_tokenizer(), bundle.get_aligner())
        log.info("Alignment model loaded on %s", _device())
    return _models["mms"]


def _demucs():  # noqa: ANN202
    """Demucs htdemucs voice/music separator (downloaded once, ~80 MB)."""
    if "demucs" not in _models:
        from demucs.pretrained import get_model

        _models["demucs"] = get_model("htdemucs").to(_device()).eval()
        log.info("Voice separation model loaded on %s", _device())
    return _models["demucs"]
