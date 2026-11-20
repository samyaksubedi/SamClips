"""
tests/test_live_detectors.py — Phase 5b: audio spikes + window de-duplication (no ffmpeg, no network).
"""

import numpy as np

from samclips.services.live.audio_spikes import detect
from samclips.services.live.watcher import _overlap_share


def _curve(minutes: float, loud_at: list[tuple[float, float]], loud_db: float = -8.0) -> tuple[list, list]:
    """A fake stream: normal talking (-30 dB ± noise) with loud high-pitched stretches [(start_s, end_s)]."""
    rng = np.random.default_rng(0)
    n = int(minutes * 60 / 0.5)
    db = -30 + rng.normal(0, 4, n)
    cen = np.full(n, 900.0)
    for a, b in loud_at:
        db[int(a / 0.5) : int(b / 0.5)] = loud_db
        cen[int(a / 0.5) : int(b / 0.5)] = 2500.0
    return db.tolist(), cen.tolist()


def test_sustained_scream_is_a_spike() -> None:
    """15 s of screaming after 10 min of normal talk → one spike there, marked as screaming."""
    db, cen = _curve(12, [(660, 675)])
    spikes = detect(db, cen)
    assert len(spikes) == 1 and 650 <= spikes[0].peak <= 680 and spikes[0].screaming


def test_short_shout_is_not_a_spike() -> None:
    """A 2-second shout isn't sustained energy → ignored."""
    db, cen = _curve(12, [(660, 662)])
    assert detect(db, cen) == []


def test_no_spikes_before_enough_history() -> None:
    """The first 3 minutes only build the baseline (we don't know the streamer's normal yet)."""
    db, cen = _curve(4, [(60, 80)])
    assert detect(db, cen) == []


def test_overlap_share() -> None:
    """A window mostly inside an earlier cut counts as already clipped; a new one doesn't."""
    cuts = [(100.0, 200.0)]
    assert _overlap_share(120, 190, cuts) == 1.0
    assert _overlap_share(180, 280, cuts) == 0.2
    assert _overlap_share(300, 400, cuts) == 0.0


def test_live_clipped_finds_same_session_moments_in_stream_time(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """Two overlapping spike cuts: the 2nd sees the 1st's clipped moment in wall time (no duplicate)."""
    from samclips import config
    from samclips.core import db
    from samclips.core.models import Clip, Moment
    from samclips.services import pipeline

    # Throw-away database + data folder (never the real one)
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    try:
        first = pipeline.create_source("a.mp4", 1, {"live": True, "session_id": 7, "wall_start": 1000.0})
        other = pipeline.create_source("b.mp4", 1, {"live": True, "session_id": 8, "wall_start": 1000.0})
        with db.session_scope() as s:
            for src in (first, other):
                m = Moment(source_id=src, start_sec=40.0, end_sec=70.0)
                s.add(m)
                s.flush()
                s.add(Clip(moment_id=m.id, status="pending_review"))
        # Only session 7's clip counts, at wall time 1040–1070
        assert pipeline._live_clipped({"session_id": 7}) == [(1040.0, 1070.0)]
    finally:
        db.get_engine().dispose()
        config.get_settings.cache_clear()
