"""
tests/test_compilation.py — "best moments" compilations from unused strong moments (PLAN E).
"""

from pathlib import Path

import pytest

from samclips import config, paths
from samclips.core import db
from samclips.core.ffmpeg import probe, run_ffmpeg
from samclips.core.models import Clip, Moment, Source
from samclips.services import compilation, pipeline
from samclips.services.render import service as render
from samclips.services.transcribe.schemas import Transcript


@pytest.fixture
def video_source(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """A finished 'video' with a transcript and 4 moments: one rendered, three unused (one too weak)."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    sid = pipeline.create_source("https://youtu.be/comp", 1, {"niche": "gta"})
    folder = paths.source_dir(sid)
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "source.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=blue:s=108x192:d=4", "-f", "lavfi", "-i", "anullsrc", "-shortest",
                "-c:v", "libx264", "-c:a", "aac", str(video)])  # fmt: skip
    tr = folder / "transcript.json"
    Transcript(language="en", duration=4, segments=[], words=[]).save(tr)
    with db.session_scope() as s:
        src = s.get(Source, sid)
        src.status, src.video_path, src.transcript_path = "done", str(video), str(tr)
        for a, b, score, rendered in ((0, 20, 95, True), (100, 120, 90, False), (300, 315, 85, False),
                                      (500, 520, 30, False)):  # fmt: skip
            m = Moment(source_id=sid, start_sec=a, end_sec=b, score=score, hook=f"hook {a}", title=f"t{a}")
            s.add(m)
            s.flush()
            if rendered:
                s.add(Clip(moment_id=m.id, status="pending_review"))
    yield sid
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_pieces_are_unused_strong_moments_in_video_order(video_source) -> None:  # noqa: ANN001
    """The rendered moment and the weak one are left out; the rest come in video order."""
    with db.session_scope() as s:
        starts = {m.id: m.start_sec for m in s.query(Moment).all()}
    assert [starts[m] for m in compilation.pieces_for(video_source)] == [100, 300]


def test_make_joins_rendered_pieces_into_a_review_clip(video_source, monkeypatch, tmp_path) -> None:  # noqa: ANN001
    """Each piece rendered (stubbed: a 1-s clip), joined by ffmpeg → one 2-s Review clip on its own source."""
    hooks = []

    def fake_render(*, out_dir: Path, hook_text: str, **_kw):  # noqa: ANN202
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "clip.mp4"
        # 288×512: big enough for the GPU encoder used by the join (NVENC refuses tiny frames)
        run_ffmpeg(["-f", "lavfi", "-i", "color=c=red:s=288x512:d=1:r=30", "-f", "lavfi", "-i",
                    "anullsrc=r=44100", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(out)])  # fmt: skip
        hooks.append(hook_text)
        return render.RenderResult(path=out, duration=1.0, layouts={})

    monkeypatch.setenv("SAMCLIPS_AUTO_APPROVE_SCORE", "0")  # Review path (the real .env may auto-approve 90+)
    config.get_settings.cache_clear()
    monkeypatch.setattr(render, "render_clip", fake_render)
    monkeypatch.setattr(pipeline, "_facecam_for", lambda *a: None)
    monkeypatch.setattr(pipeline.review_bot, "send_preview_async", lambda cid: None)
    clip_id = compilation.make(video_source)
    assert hooks == ["hook 100", ""]  # one headline for the whole compilation
    with db.session_scope() as s:
        clip = s.get(Clip, clip_id)
        comp = s.get(Moment, clip.moment_id).source
        assert clip.status == "pending_review" and comp.kind == "compilation"
        path = Path(clip.file_path)
    assert path.is_file() and 1.8 <= probe(path).duration <= 2.3
    assert pipeline.load_options(comp.id)["compilation_of"] == video_source
    assert pipeline.load_options(comp.id)["niche"] == "gta"  # same look / rules as the original


def test_only_every_nth_video_queues_one(video_source, monkeypatch) -> None:  # noqa: ANN001
    """compilation_every 2 → the 1st finished video doesn't, the 2nd does; live cuts never."""
    monkeypatch.setenv("SAMCLIPS_COMPILATION_EVERY", "2")
    config.get_settings.cache_clear()
    assert compilation.maybe_queue(video_source, {}) is None
    assert compilation.maybe_queue(video_source, {}) is not None
    assert compilation.maybe_queue(video_source, {"live": True}) is None
