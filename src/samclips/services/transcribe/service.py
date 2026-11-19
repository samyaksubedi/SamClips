"""
transcribe/service.py — turn a video's speech into words with timestamps.

Uses faster-whisper `large-v3-turbo` on the RTX 4050 (int8_float16 fits easily in 6 GB).
If the GPU can't be used, it falls back to CPU automatically (slower, same result).
"""

import logging
from pathlib import Path

from samclips import paths
from samclips.config import get_settings
from samclips.core import ffmpeg
from samclips.core.gpu import setup_cuda_dlls
from samclips.services.transcribe.schemas import Segment, Transcript, Word

log = logging.getLogger(__name__)

# The loaded model is kept in memory so the worker doesn't reload it (~5–10s) for every video
_model = None
_model_device: str | None = None


def _get_model():  # noqa: ANN202 - faster_whisper type is imported lazily
    """Load the Whisper model once (GPU first, CPU fallback) and reuse it."""
    global _model, _model_device
    if _model is not None:
        return _model

    # Register CUDA DLL folders BEFORE importing faster_whisper / ctranslate2
    setup_cuda_dlls()
    from faster_whisper import WhisperModel

    settings = get_settings()
    download_root = str(paths.models_dir() / "whisper")

    # Decide which devices to try, in order
    devices = ["cuda", "cpu"] if settings.whisper_device == "auto" else [settings.whisper_device]
    last_error: Exception | None = None
    for device in devices:
        try:
            # GPU uses the configured compute type; CPU always uses int8 (fastest on CPU)
            compute_type = settings.whisper_compute_type if device == "cuda" else "int8"
            _model = WhisperModel(
                settings.whisper_model, device=device, compute_type=compute_type, download_root=download_root
            )
            _model_device = device
            log.info("Whisper %s loaded on %s (%s)", settings.whisper_model, device, compute_type)
            return _model
        except Exception as exc:  # pragma: no cover - depends on hardware
            log.warning("Whisper could not load on %s: %s", device, exc)
            last_error = exc
    raise RuntimeError(f"Could not load Whisper on any device: {last_error}")


def transcribe(video_path: Path, out_path: Path, language: str | None = None) -> Transcript:
    """
    Transcribe `video_path` and save the result as JSON at `out_path`.

    Args:
        language: force a language code ("hi", "en", ...). None = detect automatically.
                  Forcing matters for mixed speech like Hinglish, which Whisper may
                  otherwise detect as English and TRANSLATE instead of transcribing.

    Returns the Transcript (language, segments, and every word with start/end seconds).
    """
    # Step 1: extract a small 16 kHz mono WAV (faster to process than the full video)
    wav_path = out_path.with_name("audio16k.wav")
    if not wav_path.exists():
        ffmpeg.extract_audio(video_path, wav_path)

    # Step 2: run Whisper
    #   vad_filter              skip long silences (faster, fewer made-up words)
    #   word_timestamps         per-word timing for captions
    #   language_detection_*    detect the language from several 30s pieces, not only the first one
    #   condition_on_previous_text=False  stops the "same sentence repeated forever" glitch
    model = _get_model()
    segments_iter, info = model.transcribe(
        str(wav_path),
        language=language,
        word_timestamps=True,
        vad_filter=True,
        beam_size=5,
        language_detection_segments=4,
        condition_on_previous_text=False,
    )

    # Step 3: collect segments + words (the iterator does the actual work as we loop)
    segments: list[Segment] = []
    words: list[Word] = []
    for seg in segments_iter:
        segments.append(Segment(start=seg.start, end=seg.end, text=seg.text.strip()))
        for w in seg.words or []:
            text = w.word.strip()
            if text:
                words.append(Word(text=text, start=round(w.start, 3), end=round(w.end, 3)))

    # Step 4: save to disk so later steps (and re-renders) don't need to transcribe again
    transcript = Transcript(language=info.language, duration=float(info.duration), segments=segments, words=words)
    transcript.save(out_path)
    log.info("Transcribed %.0fs of audio: %d words (%s, %s)", info.duration, len(words), info.language, _model_device)

    # Step 5: the WAV is only needed for transcription → delete it to save disk space
    wav_path.unlink(missing_ok=True)
    return transcript
