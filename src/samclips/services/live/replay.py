"""
live/replay.py — test the live detectors on a saved recording (PLAN Phase 5b, step 4).

    report = replay(session_id)

Runs the chat-spike and audio-spike detectors over a whole saved recording, exactly as the live loop
would have, and compares what they'd have cut with a REFERENCE: the moments Claude picked when the
same recording went through the full long-video flow (`samclips live to-source <session>`).

    caught    share of the reference's good moments (score ≥ cutoff) inside a detector's clip window
    hit rate  share of a detector's windows that contain a good reference moment
    per hour  how many cuts a detector would make per hour of stream

Lets us tune thresholds on real data (e.g. `--chat-ratio 2.5`) instead of guessing.
"""

import json
import logging
from pathlib import Path

from sqlalchemy import select

from samclips import paths
from samclips.config import get_settings
from samclips.core.db import session_scope
from samclips.core.models import LiveSession, Moment, Source
from samclips.services.audio import energy as energy_mod
from samclips.services.live import audio_spikes, spikes
from samclips.services.live.chat import read_log
from samclips.services.live.recorder import Recorder

log = logging.getLogger(__name__)


def replay(session_id: int, *, chat_ratio: float | None = None, audio_density: float | None = None) -> dict:
    """Detector windows + comparison with the reference moments for one saved recording."""
    rec = _open_recording(session_id)
    segs = rec.segments()
    if not segs:
        raise ValueError(f"Recording #{session_id} has no video pieces left on disk")
    origin, end = segs[0][1], segs[-1][2]
    hours = (end - origin) / 3600

    # --- chat detector (same code as live) ---
    messages = read_log(rec.folder / "chat.jsonl")
    kwargs = {"min_ratio": chat_ratio} if chat_ratio else {}
    chat = [
        sp.clip_window() for sp in spikes.detect(messages, origin=origin, **kwargs)
        if sp.score >= get_settings().live_spike_min_score
    ]  # fmt: skip

    # --- audio detector (whole recording measured piece by piece, placed on the wall clock) ---
    db: list[float] = []
    cen: list[float] = []
    for f, start, _end in segs:
        e = energy_mod.measure(f)
        pos = int(round((start - origin) / energy_mod.HOP))
        if pos > len(db):  # gap between pieces → silence
            db += [-90.0] * (pos - len(db))
            cen += [0.0] * (pos - len(cen))
        del db[pos:], cen[pos:]
        db += e.db
        cen += e.centroid
    old = audio_spikes.MIN_DENSITY
    if audio_density:
        audio_spikes.MIN_DENSITY = audio_density
    try:
        audio = [sp.clip_window() for sp in audio_spikes.detect(db, cen)]
    finally:
        audio_spikes.MIN_DENSITY = old

    # --- reference: Claude's picks from the full-video pass (times relative to the first piece) ---
    ref = _reference(session_id)
    cutoff = get_settings().min_clip_score
    good = [(a, b) for a, b, score in ref if score >= cutoff]

    def stats(windows: list[tuple[float, float]]) -> dict:
        caught = [m for m in good if any(w0 <= (m[0] + m[1]) / 2 <= w1 for w0, w1 in windows)]
        useful = [w for w in windows if any(w[0] <= (m[0] + m[1]) / 2 <= w[1] for m in good)]
        return {
            "cuts": len(windows),
            "per_hour": round(len(windows) / hours, 1) if hours else 0,
            "caught": f"{len(caught)}/{len(good)}" if good else "no reference",
            "hit_rate": f"{len(useful)}/{len(windows)}" if windows else "-",
        }

    return {
        "session": session_id,
        "minutes": round(hours * 60, 1),
        "chat_messages": len(messages),
        "reference_good_moments": len(good),
        "chat": stats(chat),
        "audio": stats(audio),
        "chat_or_audio": stats(chat + audio),
        "windows": {"chat": chat, "audio": audio, "reference": good},
    }


def _open_recording(session_id: int) -> Recorder:
    """A read-only Recorder for an ended session's folder (pieces, timing, chat)."""
    folder = paths.recordings_dir() / str(session_id)
    if not (folder / "parts.json").exists():
        raise ValueError(f"No saved recording #{session_id}")
    rec = Recorder.__new__(Recorder)
    rec.folder = folder
    rec.parts = json.loads((folder / "parts.json").read_text(encoding="utf-8"))
    return rec


def _reference(session_id: int) -> list[tuple[float, float, float]]:
    """(start, end, score) of Claude's picks for the full-recording source of this session, if any."""
    with session_scope() as s:
        sess = s.get(LiveSession, session_id)
        if sess is None:
            return []
        full = str(Path(sess.folder) / "full.mp4")
        sid = s.scalar(select(Source.id).where(Source.url == full).order_by(Source.id.desc()))
        if sid is None:
            return []
        return [
            (m.start_sec, m.end_sec, m.score) for m in s.scalars(select(Moment).where(Moment.source_id == sid)).all()
        ]
