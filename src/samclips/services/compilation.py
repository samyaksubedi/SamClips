"""
services/compilation.py — "best moments" compilations (PLAN "Scaling safely" E).

Every `compilation_every`-th finished video (not live cuts) that has 2–3 more strong moments Claude
found but the clip budget didn't render gets ONE extra clip: those moments rendered with the normal
renderer (same face / facecam framing, captions, look) and joined back to back.

    maybe_queue(source_id)   after a video is done: queue a compilation when it's that video's turn,
                             there are enough unused strong moments and the clip budget has room
    make(source_id)          the job: render the pieces, join them, save as a clip for Review

The compilation is its own clip (a "compilation" source linked to the original video), so the
moments in it are never also posted one by one — they had no clip of their own.
"""

import json
import logging
import shutil
from pathlib import Path

from sqlalchemy import select

from samclips import paths
from samclips.config import get_settings
from samclips.core import ffmpeg
from samclips.core.db import session_scope
from samclips.core.jobs import PermanentError, enqueue, job_handler
from samclips.core.models import Clip, Moment, Source

log = logging.getLogger(__name__)

MIN_PIECES, MAX_PIECES = 2, 3
MAX_TOTAL_SEC = 75.0  # a compilation stays a Short
PIECE_MAX_SEC = 30.0  # longer moments are too long to be one of three


def _state_file() -> Path:
    """Counts finished videos, so every N-th one gets a compilation."""
    return paths.data_dir() / "compilation_state.json"


def pieces_for(source_id: int) -> list[int]:
    """Strong moments of this video WITHOUT a clip, best first, not overlapping, fitting a Short."""
    min_score = get_settings().min_clip_score
    with session_scope() as s:
        rows = s.execute(
            select(Moment.id, Moment.start_sec, Moment.end_sec, Moment.score)
            .outerjoin(Clip, Clip.moment_id == Moment.id)
            .where(Moment.source_id == source_id, Clip.id.is_(None), Moment.score >= min_score)
            .order_by(Moment.score.desc())
        ).all()
    chosen: list[tuple[int, float, float]] = []
    total = 0.0
    for mid, a, b, _score in rows:
        length = b - a
        if length > PIECE_MAX_SEC or total + length > MAX_TOTAL_SEC:
            continue
        if any(min(b, y) - max(a, x) > 0 for _m, x, y in chosen):
            continue  # overlaps a piece already chosen
        chosen.append((mid, a, b))
        total += length
        if len(chosen) == MAX_PIECES:
            break
    # Played in video order (the story makes sense), not score order
    return [mid for mid, _a, _b in sorted(chosen, key=lambda c: c[1])] if len(chosen) >= MIN_PIECES else []


def maybe_queue(source_id: int, options: dict) -> int | None:
    """Queue a compilation for this finished video when it's its turn. Returns the job id or None."""
    every = get_settings().compilation_every
    if every <= 0 or options.get("live") or options.get("origin") == "studio":
        return None
    state = _state_file()
    try:
        n = int(json.loads(state.read_text(encoding="utf-8")).get("done", 0)) + 1
    except (OSError, ValueError):
        n = 1
    state.write_text(json.dumps({"done": n}), encoding="utf-8")
    if n % every:
        return None
    from samclips.services.posting import budget

    with session_scope() as s:
        slug = s.get(Source, source_id).creator_slug
    room = budget.room(slug)
    if room == 0 or not pieces_for(source_id):
        return None
    return enqueue("make_compilation", {"source_id": source_id}, priority=4, max_attempts=1)


@job_handler("make_compilation")
def compilation_job(payload: dict) -> None:
    """Job entry point: payload = {"source_id": int}."""
    make(int(payload["source_id"]))


def _join(parts: list[Path], out: Path) -> None:
    """Join same-format clips back to back (re-encoded once, so every cut is clean)."""
    listing = out.with_suffix(".txt")
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
    ffmpeg.run_ffmpeg([
        "-f", "concat", "-safe", "0", "-i", str(listing),
        *ffmpeg.video_encoder_args(), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out),
    ])  # fmt: skip
    listing.unlink(missing_ok=True)


def make(source_id: int) -> int | None:
    """Render 2–3 unused strong moments of the video, join them, save as a Review clip. Returns its id."""
    from samclips.services import pipeline
    from samclips.services.render import service as render
    from samclips.services.transcribe.schemas import Transcript

    moment_ids = pieces_for(source_id)
    if not moment_ids:
        log.info("Source #%d: no compilation (not enough unused strong moments)", source_id)
        return None
    with session_scope() as s:
        src = s.get(Source, source_id)
        if not src.video_path or not Path(src.video_path).exists() or not src.transcript_path:
            raise PermanentError("The video's file is gone — no compilation")
        video, title, slug = Path(src.video_path), src.title or "video", src.creator_slug
        transcript = Transcript.load(Path(src.transcript_path))
        moments = [s.get(Moment, mid) for mid in moment_ids]
        texts = [(m.start_sec, m.end_sec, m.hook, m.title, m.caption, list(m.hashtags or []), m.score) for m in moments]
    info = ffmpeg.probe(video, allow_audio_only=True)
    template = pipeline.template_for(source_id)
    work = paths.tmp_dir() / f"compilation_{source_id}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    parts, total = [], 0.0
    try:
        for i, (a, b, hook, *_rest) in enumerate(texts):
            v, vinfo, offset = pipeline._clip_video(source_id, video, info, a, b, None)
            words, start, end, _t = pipeline._shift(transcript.words, a, b, None, offset)
            facecam = pipeline._facecam_for(source_id, v, vinfo, template)
            # Only the first piece shows a hook (one headline for the whole compilation)
            result = render.render_clip(
                video_path=v, video_info=vinfo, words=words, start=start, end=end,
                hook_text=hook if i == 0 else "", template=template, out_dir=work / f"part{i}", facecam=facecam,
            )  # fmt: skip
            parts.append(result.path)
            total += result.duration
        # One clip of its own, on a "compilation" source linked to the original video
        best = max(texts, key=lambda t: t[6])
        with session_scope() as s:
            comp = Source(url=f"compilation:{source_id}", kind="compilation", title=f"{title} — best moments",
                          status="done", duration_sec=total, clips_wanted=1, creator_slug=slug)  # fmt: skip
            s.add(comp)
            s.flush()
            m = Moment(source_id=comp.id, start_sec=0.0, end_sec=total, hook=texts[0][2], title=best[3],
                       caption=best[4], hashtags=best[5], score=best[6], picked_by="compilation",
                       reason=f"{len(parts)} best unused moments of video #{source_id}")  # fmt: skip
            s.add(m)
            s.flush()
            clip = Clip(moment_id=m.id, status="rendering", template_name=template.name, duration_sec=total)
            s.add(clip)
            s.flush()
            clip_id, comp_id = clip.id, comp.id
        out_dir = paths.clip_dir(clip_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        _join(parts, out_dir / "clip.mp4")
        with session_scope() as s:
            c = s.get(Clip, clip_id)
            c.file_path, c.status = str(out_dir / "clip.mp4"), "pending_review"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # Same options as the original (campaign rules, creator, niche) → same posting + submit flow
    opts = {k: v for k, v in pipeline.load_options(source_id).items() if k not in ("exclude", "audio_first")}
    pipeline.save_options(comp_id, {**opts, "compilation_of": source_id})
    # Logo campaign → the logo on the joined clip too (the pieces were rendered without it)
    try:
        pipeline.apply_logo(comp_id, out_dir / "clip.mp4")
    except Exception as exc:
        with session_scope() as s:
            c = s.get(Clip, clip_id)
            c.status, c.error = "failed", str(exc)[:500]
        raise
    log.info("Compilation clip #%d: %d moments of video #%d (%.0f s)", clip_id, len(parts), source_id, total)
    pipeline.auto_approve(clip_id)
    pipeline.review_bot.send_preview_async(clip_id)
    return clip_id
