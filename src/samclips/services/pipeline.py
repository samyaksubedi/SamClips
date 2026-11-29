"""
services/pipeline.py — the Clip Factory: run every step for one source, in order.

    download → transcribe → find moments → render clips → (clips wait in the Review page)

Each step saves its result, so if something fails halfway, a retry skips the steps
that are already done (e.g. it won't download or transcribe the same video twice).
"""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from samclips import paths
from samclips.config import get_settings
from samclips.core import ffmpeg
from samclips.core.claude import ClaudeLimitError
from samclips.core.db import session_scope
from samclips.core.jobs import PermanentError, enqueue, job_handler
from samclips.core.models import Clip, Moment, Source
from samclips.core.ytdlp import RateLimitedError
from samclips.services.ingest import service as ingest
from samclips.services.moments import service as moments
from samclips.services.notify import review_bot
from samclips.services.render import service as render
from samclips.services.styles.default import get_template
from samclips.services.transcribe import service as transcribe
from samclips.services.transcribe.schemas import Transcript
from samclips.services.vision import profiles

log = logging.getLogger(__name__)


def create_source(url: str, clips_wanted: int | None = None, options: dict | None = None) -> int:
    """
    Register a source (link or file path) and return its id.

    If the same link was added before and didn't finish, that source is reused, so a
    re-run resumes where it stopped (no second download / transcription).
    `options` are per-video settings saved in options.json, e.g.
    {"language": "en", "niche": "gta", "creator": "ishowspeed"} (None values are ignored).
    """
    with session_scope() as s:
        # Look for an unfinished source with the same link
        existing = s.scalars(
            select(Source).where(Source.url == url, Source.status != "done").order_by(Source.id.desc())
        ).first()
        if existing is not None:
            if clips_wanted:
                existing.clips_wanted = clips_wanted
            existing.status, existing.error = "queued", None
            log.info("Resuming existing source #%d for %s", existing.id, url)
            source_id = existing.id
        else:
            # Otherwise create a brand-new source row
            src = Source(
                url=url,
                kind=ingest.detect_kind(url),
                clips_wanted=clips_wanted or get_settings().clips_per_source,
            )
            s.add(src)
            s.flush()
            source_id = src.id

    # Per-source options live in a small JSON file next to the video
    # (False is kept: e.g. gemini=False must override a setting that's on)
    given = {k: v for k, v in (options or {}).items() if v is not None and v != ""}
    if given:
        save_options(source_id, given)
    # Link the video to its creator (Creators pages): the creator style, else the live channel name
    name = given.get("creator") or given.get("creator_name")
    if name:
        from samclips.services import creators

        try:
            slug = creators.ensure(name, given.get("niche"))
            with session_scope() as s:
                s.get(Source, source_id).creator_slug = slug
        except Exception:  # grouping is a nicety; never block adding a video
            log.warning("Could not link source #%d to creator %r", source_id, name, exc_info=True)
    return source_id


def link_creator_from_channel(source_id: int) -> str | None:
    """
    Video with no creator yet → link it to the creator of the channel that uploaded it.

    "IShowSpeed" (from yt-dlp) → the existing creator IShowSpeed, or a new one (+ their YouTube
    picture). The channel decides, never the title: a Kai Cenat video titled "…with Speed" is Kai's.
    A creator chosen by hand always wins (this does nothing then). Returns the creator slug or None.
    """
    from samclips.services import avatars, creators
    from samclips.services.ingest.service import read_meta

    with session_scope() as s:
        src = s.get(Source, source_id)
        if src is None or src.creator_slug:
            return src.creator_slug if src else None
    meta = read_meta(source_id)
    name = (meta.get("channel_name") or "").strip()
    if not name:
        return None
    try:
        # A creator we know inside the channel name ("Kai Cenat Live" → kai-cenat), else a new one
        slug = creators.match(name) or creators.ensure(name)
        if not slug:
            return None
        with session_scope() as s:
            s.get(Source, source_id).creator_slug = slug
        log.info("Source #%d: linked to creator %s (uploader %r)", source_id, slug, name)
        # Their picture straight from the uploader's YouTube channel (only if they have none yet)
        if "youtube.com" in (meta.get("channel_url") or ""):
            avatars.from_channel(slug, meta["channel_url"])
        return slug
    except Exception:  # grouping is a nicety; never fail a clip because of it
        log.warning("Source #%d: could not link creator %r", source_id, name, exc_info=True)
        return None


def auto_approve(clip_id: int) -> bool:
    """
    A fresh clip whose moment score ≥ `auto_approve_score` (0 = off) → approved and scheduled like a
    tap on Approve, + a Telegram note with ↩️ Undo. Lower scores stay waiting for review. True if done.
    """
    from samclips.services.notify import messages
    from samclips.services.notify.telegram import notify
    from samclips.services.posting import scheduler

    threshold = get_settings().auto_approve_score
    if threshold <= 0:
        return False
    with session_scope() as s:
        c = s.get(Clip, clip_id)
        score = s.get(Moment, c.moment_id).score if c else 0
        if c is None or c.status != "pending_review" or score < threshold:
            return False
        c.status = "approved"
    posts = scheduler.on_approved(clip_id) or []
    # No separate Telegram note: the clip's preview (sent right after) says "🤖 Auto-approved — posts …"
    # with ↩️ Undo instead of Approve / Reject (notify/review_bot.py) — one message per clip
    if not review_bot._enabled():  # previews off → a short note instead
        notify(messages.build("🤖", f"Clip #{clip_id} auto-approved", facts=[("🗓", f"{len(posts)} post(s) scheduled")]))
    log.info("Clip #%d auto-approved (score %.0f ≥ %d), %d post(s) scheduled", clip_id, score, threshold, len(posts))
    return True


def _hype_for(source_id: int, video: Path):  # noqa: ANN202 - returns Hype | None
    """Audio-energy curve of a source (measured once, cached as energy.json). None if it fails."""
    from samclips.services.audio.energy import Hype, load_or_measure

    try:
        hype = Hype(load_or_measure(video, paths.source_dir(source_id) / "energy.json"))
    except Exception:
        # Energy tags are a bonus — never fail the pipeline because of them
        log.exception("Audio energy measurement failed for source #%d — continuing without", source_id)
        hype = None
    # The creator's viral signature has big movement in it (PLAN H) → movement tags too ("eyes")
    try:
        from samclips.services import viral

        with session_scope() as s:
            slug = s.get(Source, source_id).creator_slug
        if viral.wants_motion(slug) and ffmpeg.probe(video, allow_audio_only=True).width:
            from samclips.services.vision import motion

            return motion.with_motion(hype, motion.load_or_measure(video, paths.source_dir(source_id) / "motion.json"))
    except Exception:
        log.exception("Movement measurement failed for source #%d — continuing without", source_id)
    return hype


def _alert_clips_ready(source_id: int, title: str, picks: list, options: dict) -> None:
    """
    Telegram: new clips are waiting in Review. Normal videos: one message each. Live cuts come
    often, so at most one message per stream every 15 min (it says how many are waiting in total).
    """
    from samclips.services.notify import messages
    from samclips.services.notify.telegram import notify

    with session_scope() as s:
        waiting = s.scalar(select(func.count(Clip.id)).where(Clip.status == "pending_review")) or 0
    best = max(picks, key=lambda p: p.score) if picks else None
    hook, score = (best.hook, best.score) if best else (None, None)
    if options.get("live"):
        if review_bot._enabled():
            return  # every live clip already arrives as its own preview with buttons
        notify(
            messages.live_clips(title.split(" · ")[0], hook, score, waiting),
            key=f"live_clips_{options.get('session_id')}",
            cooldown_sec=15 * 60,
        )
    else:
        notify(messages.clips_ready(len(picks), title, hook, score, waiting))


def _gemini_for(source_id: int, url: str, duration: float) -> list:
    """
    YouTube "Ask" (Gemini) picks for a YouTube video, if enabled (setting `gemini_ask`, or the
    per-video option "gemini"). Cached in gemini.json so a retry never asks twice. Any problem
    (captcha page, logged out, no Ask button, daily limit, not enough RAM) → [] and the normal flow
    continues on its own.
    """
    from samclips.services.browser import youtube_ask
    from samclips.services.moments.service import MomentPick

    options = load_options(source_id)
    wanted = options.get("gemini", get_settings().gemini_ask)
    if not wanted or options.get("live") or not youtube_ask.is_youtube(url):
        return []
    cache = paths.source_dir(source_id) / "gemini.json"
    if cache.exists():
        return [MomentPick(**m) for m in json.loads(cache.read_text(encoding="utf-8"))]
    try:
        picks = youtube_ask.ask_moments(url, duration)
    except Exception as exc:  # never let the optional second opinion break the clip
        log.warning("Source #%d: Gemini Ask skipped — %s", source_id, exc)
        return []
    cache.write_text(json.dumps([vars(p) for p in picks], indent=2), encoding="utf-8")
    log.info("Source #%d: Gemini Ask added %d candidate(s)", source_id, len(picks))
    return picks


def _chat_spikes_for(source_id: int):  # noqa: ANN202 - returns list[Spike] | None
    """
    Chat explosions for a source (None if there's no chat data):
        * chat.jsonl in the source folder  → recorded live by the live recorder (t = seconds into video)
        * a YouTube livestream VOD         → its chat replay, downloaded once with yt-dlp
    """
    from samclips.services.ingest.service import read_meta
    from samclips.services.live import chat as chat_mod
    from samclips.services.live import spikes as spikes_mod

    folder = paths.source_dir(source_id)
    try:
        messages = chat_mod.read_log(folder / "chat.jsonl")
        if not messages:
            page = read_meta(source_id).get("webpage_url") or ""
            if "youtube.com" in page or "youtu.be" in page:
                messages = chat_mod.youtube_replay(page, folder)
        if not messages:
            return None
        found = spikes_mod.detect(messages)
        (folder / "chat_spikes.json").write_text(json.dumps([s.to_dict() for s in found], indent=2), encoding="utf-8")
        log.info("Chat: %d messages → %d spikes", len(messages), len(found))
        return found
    except Exception:
        # Chat is a bonus signal — never fail the pipeline because of it
        log.exception("Chat replay/spikes failed for source #%d — continuing without", source_id)
        return None


def _playbook_for(source_id: int) -> str | None:
    """Combined Viral Index playbooks (niche + creator) for a source, if any exist."""
    from samclips.services.indexer.service import load_playbook

    opts = load_options(source_id)
    parts = []
    # Niche notes first (general), then creator notes (more specific)
    for kind in ("niche", "creator"):
        text = load_playbook(kind, opts.get(kind))
        if text:
            parts.append(f"## {kind}: {opts[kind]}\n{text}")
    # Learning from the reviewer: recently rejected moments of the same creator → "avoid similar"
    rejected = _recent_rejects(source_id)
    if rejected:
        parts.append(
            "## The reviewer REJECTED these recent clips — avoid similar moments/hooks\n"
            + "\n".join(f"- “{hook}” — {reason}" for hook, reason in rejected)
        )
    # Learning Loop (PLAN 6h): hooks of our most-viewed vs flopped posts (real views, tracker)
    try:
        from samclips.services.tracker.learning import performance_notes

        with session_scope() as s:
            creator = s.scalar(select(Source.creator_slug).where(Source.id == source_id))
        notes = performance_notes(creator)
        if notes:
            parts.append(notes)
        # Creator Playbook (PLAN F): best clip length, approval rate, reject reasons, your notes
        from samclips.services import playbook

        block = playbook.prompt_block(creator)
        if block:
            parts.append(block)
    except Exception:  # learning is a bonus — never block clip making
        log.warning("Couldn't build performance notes", exc_info=True)
    return "\n\n".join(parts) or None


REJECTS_IN_PROMPT = 10  # how many recent rejects Claude is shown
# Clips cleared in bulk (review backlog clean-up) — not a judgement on the clip, so the AI never
# learns "avoid clips like this" from them, and Stats don't count them as real rejections
BULK_REJECT_REASON = "Cleared in bulk (not reviewed)"


def _recent_rejects(source_id: int) -> list[tuple[str, str]]:
    """(hook, reason) of the latest rejected clips of this source's creator (or of any, if unknown)."""
    with session_scope() as s:
        creator = s.scalar(select(Source.creator_slug).where(Source.id == source_id))
        query = (
            select(Moment.hook, Clip.reject_reason)
            .join(Clip, Clip.moment_id == Moment.id)
            .join(Source, Moment.source_id == Source.id)
            .where(Clip.status == "rejected", Moment.hook != "")
            .where((Clip.reject_reason.is_(None)) | (Clip.reject_reason != BULK_REJECT_REASON))
            .order_by(Clip.id.desc())
            .limit(REJECTS_IN_PROMPT)
        )
        if creator:
            query = query.where(Source.creator_slug == creator)
        return [(hook, reason or "no reason given") for hook, reason in s.execute(query).all()]


def cleanup_rejected_files(days: float = 7) -> int:
    """
    Delete the video files of clips rejected more than `days` ago (disk). The clip row, its moment,
    hook and reject reason stay — they're what the learning uses. Returns how many were cleaned.
    """
    import time

    cutoff = time.time() - days * 86400
    cleaned = 0
    with session_scope() as s:
        for clip in s.scalars(select(Clip).where(Clip.status == "rejected", Clip.file_path.is_not(None))).all():
            folder = paths.clip_dir(clip.id)
            video = Path(clip.file_path)
            if video.exists() and video.stat().st_mtime > cutoff:
                continue
            for name in ("clip.mp4", "clip_before.mp4", "thumb.jpg"):
                (folder / name).unlink(missing_ok=True)
            clip.file_path = None
            cleaned += 1
    if cleaned:
        log.info("Deleted the files of %d rejected clip(s) older than %g days", cleaned, days)
    return cleaned


def template_for(source_id: int):  # noqa: ANN201 - returns StyleTemplate
    """The Style Template for a source: defaults ← its niche layer ← its creator layer."""
    opts = load_options(source_id)
    return get_template(opts.get("niche"), opts.get("creator"))


def save_options(source_id: int, updates: dict) -> None:
    """Merge `updates` into sources/<id>/options.json (per-video settings like language)."""
    path = paths.source_dir(source_id) / "options.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    current.update(updates)
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")


def load_options(source_id: int) -> dict:
    """Read sources/<id>/options.json ({} if missing)."""
    path = paths.source_dir(source_id) / "options.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def redo_transcript(source_id: int, language: str | None) -> list[int]:
    """
    Transcribe a source again (e.g. with the right language), then pick moments and render again.
    Old moments/clips of this source are replaced.
    """
    save_options(source_id, {"language": language})
    with session_scope() as s:
        src = s.get(Source, source_id)
        if src is None:
            raise ValueError(f"Source #{source_id} not found")
        # Forget the old transcript so process_source makes a new one
        if src.transcript_path:
            Path(src.transcript_path).unlink(missing_ok=True)
        src.transcript_path = None
    return process_source(source_id)


def queue_source(url: str, clips_wanted: int | None = None, options: dict | None = None) -> tuple[int, int]:
    """
    Create a source and put a `process_source` job in the queue. Returns (source_id, job_id).
    A Google Drive FOLDER link becomes one source per video in it (same options); the first one's
    ids are returned (the others are logged).
    """
    urls = ingest.expand(url) if ingest.is_drive_folder(url) else [url]
    first: tuple[int, int] | None = None
    for u in urls:
        source_id = create_source(u, clips_wanted, options)
        job_id = enqueue("process_source", {"source_id": source_id}, priority=10)
        first = first or (source_id, job_id)
    if len(urls) > 1:
        log.info("Drive folder %s → %d videos queued", url, len(urls))
    assert first is not None
    return first


def _live_clipped(options: dict) -> list[tuple[float, float]]:
    """
    Wall-clock ranges of moments already clipped from the same live session (other cuts).
    Only clips that weren't rejected/failed count. Cheap: a session has a few dozen sources at most.
    """
    session = options.get("session_id")
    if session is None:
        return []
    ranges: list[tuple[float, float]] = []
    since = datetime.now(UTC) - timedelta(days=2)  # a live session never runs longer than this
    with session_scope() as s:
        rows = s.execute(
            select(Moment.source_id, Moment.start_sec, Moment.end_sec)
            .join(Clip, Clip.moment_id == Moment.id)
            .join(Source, Source.id == Moment.source_id)
            .where(Clip.status.notin_(("rejected", "failed", "skipped")))
            .where(Source.created_at >= since)
        ).all()
    cache: dict[int, dict] = {}
    for source_id, start, end in rows:
        opts = cache.setdefault(source_id, load_options(source_id))
        if opts.get("session_id") == session and opts.get("wall_start") is not None:
            ranges.append((opts["wall_start"] + start, opts["wall_start"] + end))
    return ranges


def _set_status(source_id: int, status: str, error: str | None = None) -> None:
    """Update a source's pipeline status (shown in the UI)."""
    with session_scope() as s:
        src = s.get(Source, source_id)
        if src:
            src.status, src.error = status, error


@job_handler("process_source")
def process_source_job(payload: dict) -> None:
    """Job-queue entry point: payload = {"source_id": int}."""
    process_source(int(payload["source_id"]))


def process_source(source_id: int) -> list[int]:
    """
    Run the whole Clip Factory for one source. Returns the ids of the clips created.

    Any exception marks the source as failed and is re-raised (so the job queue can retry).
    """
    settings = get_settings()
    try:
        # --- Load the source row ---
        with session_scope() as s:
            src = s.get(Source, source_id)
            if src is None:
                raise ValueError(f"Source #{source_id} not found")
            url, video_path, transcript_path = src.url, src.video_path, src.transcript_path
            title, clips_wanted = src.title, src.clips_wanted

        # --- Step 1: download (skipped if the file is already there) ---
        if not video_path or not Path(video_path).exists():
            _set_status(source_id, "downloading")
            # Long online video (e.g. a 12-hour stream VOD) → audio first; only the clipped parts are
            # downloaded as video later (≈ 30× less to download, same moment finding)
            if _use_audio_first(url):
                result = ingest.download_audio(url, source_id)
                save_options(source_id, {"audio_first": True})
                log.info("Source #%d: long video → audio first (clipped parts downloaded later)", source_id)
            else:
                result = ingest.download(url, source_id)
            info = ffmpeg.probe(result.video_path, allow_audio_only=True)
            with session_scope() as s:
                src = s.get(Source, source_id)
                src.kind, src.video_path = result.kind, str(result.video_path)
                # Keep a title that was set before (e.g. live clips), else use the downloaded one
                src.title = src.title or result.title
                src.duration_sec, src.width, src.height = info.duration, info.width, info.height
                video_path, title = src.video_path, src.title
        video = Path(video_path)
        info = ffmpeg.probe(video, allow_audio_only=True)
        # A pasted link without a chosen creator → the uploader's channel decides (new creator if needed)
        link_creator_from_channel(source_id)

        # --- Step 2: transcribe (skipped if transcript.json exists) ---
        if transcript_path and Path(transcript_path).exists():
            transcript = Transcript.load(Path(transcript_path))
        else:
            _set_status(source_id, "transcribing")
            out = paths.source_dir(source_id) / "transcript.json"
            if info.has_audio:
                transcript = transcribe.transcribe(video, out, language=load_options(source_id).get("language"))
            else:
                # No audio track at all → empty transcript (the video is then skipped cleanly below)
                transcript = Transcript(language="", duration=info.duration, segments=[], words=[])
                transcript.save(out)
            with session_scope() as s:
                s.get(Source, source_id).transcript_path = str(out)

        # --- Step 3: find moments (Claude) — remove old picks first so retries don't duplicate ---
        _set_status(source_id, "finding_moments")
        # The template (niche/creator layers) can set the clip length; playbooks from the Viral
        # Indexer tell Claude what kind of moments/hooks go viral for this creator and niche
        template = template_for(source_id)
        # How many to render: the number you typed, or automatic by video length (1 per 6 min, 2–25)
        target = clips_wanted or moments.auto_clip_count(
            info.duration, settings.clips_every_min, settings.clips_min, settings.clips_max
        )
        log.info("Source #%d: %.0f min video → rendering up to %d clips", source_id, info.duration / 60, target)
        # Made for a campaign? → its rules steer the moment picking, clip length and post text
        from samclips.services.scout import campaign_clips

        brief = campaign_clips.brief_for_source(load_options(source_id))
        min_sec = template.clip_min_sec or settings.clip_min_sec
        max_sec = template.clip_max_sec or settings.clip_max_sec
        playbook = _playbook_for(source_id)
        if brief:
            min_sec, max_sec = campaign_clips.clip_length(brief, min_sec, max_sec)
            playbook = "\n\n".join(x for x in (campaign_clips.rules_block(brief), playbook) if x)
        picks = moments.find_moments(
            transcript,
            title=title or video.stem,
            count=target,
            min_sec=min_sec,
            max_sec=max_sec,
            playbook=playbook,
            judge_model=settings.claude_judge_model,
            hype=_hype_for(source_id, video),
            chat=_chat_spikes_for(source_id),
            extra=_gemini_for(source_id, url, info.duration),
        )
        if brief:
            name = campaign_clips.creator_name_for(load_options(source_id))
            for p in picks:
                campaign_clips.apply_to_pick(p, brief, name)
        # Nothing clip-worthy (e.g. gameplay with almost no talking) is a normal result, not an
        # error: finish as "skipped" so the job isn't retried (retries would just re-ask Claude)
        options = load_options(source_id)
        is_live = bool(options.get("live"))
        # Live sweep cuts: drop moments already clipped by a chat/audio spike in this window
        # ("exclude" = [[start, end], ...] in this video's seconds) → no duplicate clips
        exclude = options.get("exclude") or []
        # Live cuts of the same stream overlap (two spikes 50 s apart, or a sweep) → Claude can pick
        # the SAME moment twice. Drop picks already clipped from another cut, compared in stream time.
        if is_live and options.get("wall_start") is not None:
            exclude = exclude + [
                [a - options["wall_start"], b - options["wall_start"]] for a, b in _live_clipped(options)
            ]
        if exclude:
            before = len(picks)
            picks = [p for p in picks if not any(a <= (p.start + p.end) / 2 <= b for a, b in exclude)]
            if len(picks) < before:
                log.info("Source #%d: %d pick(s) dropped (already clipped by a spike)", source_id, before - len(picks))
        strong = [p for p in picks if p.score >= settings.min_clip_score]
        if not picks or (is_live and not strong):
            reason = "no usable moments" if not picks else f"no moment scored ≥ {settings.min_clip_score}"
            _set_status(source_id, "skipped", reason)
            log.info("Source #%d skipped: %s", source_id, reason)
            return []

        # Clip budget (posting/budget.py): render only what the accounts can post — a number you typed
        # is kept; the automatic count (and live cuts) are trimmed to the free room, the rest stay saved
        from samclips.services.posting import budget

        with session_scope() as s:
            creator_slug = s.get(Source, source_id).creator_slug
        n = budget.render_count(target, typed=bool(clips_wanted) and not is_live, live=is_live,
                                creator_slug=creator_slug)  # fmt: skip
        if n < target:
            log.info("Source #%d: clip budget → rendering %d of %d (the rest are saved)", source_id, n, target)
        # Render the best ones above the quality cutoff. Normal videos: if none pass, still render the
        # single best so you get something. Live spike cuts: only strong moments (they're many, cheap).
        render_picks = strong[:n] if is_live else (strong[:n] or picks[:1])
        render_set = {id(p) for p in render_picks}
        log.info(
            "Source #%d: %d candidates, %d pass score ≥%d → rendering %d, saving %d for later",
            source_id,
            len(picks),
            sum(p.score >= settings.min_clip_score for p in picks),
            settings.min_clip_score,
            len(render_picks),
            len(picks) - len(render_picks),
        )

        with session_scope() as s:
            src = s.get(Source, source_id)
            src.moments.clear()
            s.flush()
            # Every candidate is saved (moments without a clip = "render later" candidates)
            moment_ids = []
            for p in picks:
                m = Moment(
                    source_id=source_id,
                    start_sec=p.start,
                    end_sec=p.end,
                    hook=p.hook,
                    title=p.title,
                    caption=p.caption,
                    hashtags=p.hashtags,
                    reason=p.reason,
                    teaser_start=p.teaser_start,
                    teaser_end=p.teaser_end,
                    score=p.score,
                    picked_by=p.picked_by,
                )
                s.add(m)
                s.flush()
                if id(p) in render_set:
                    moment_ids.append(m.id)

        # --- Step 4: render the chosen moments into clips ---
        _set_status(source_id, "rendering")
        # Facecam is looked up once per source (cached per video + per channel)
        facecam = None if info.width == 0 else _facecam_for(source_id, video, info, template)
        clip_ids = []
        for moment_id in moment_ids:
            clip_ids.append(_render_moment(moment_id, video, info, transcript, template, facecam))

        # --- Done: clips are now waiting in the Review page ---
        _set_status(source_id, "done")
        log.info("Source #%d done: %d clips ready for review", source_id, len(clip_ids))
        if render_picks:  # a live cut the budget had no room for saves its moments quietly
            _alert_clips_ready(source_id, title or video.stem, render_picks, options)
        # Every N-th video: one "best moments" compilation from strong moments that weren't rendered
        try:
            from samclips.services import compilation

            compilation.maybe_queue(source_id, options)
        except Exception:  # a bonus clip — never fail the video over it
            log.warning("Couldn't queue a compilation for source #%d", source_id, exc_info=True)
        return clip_ids

    except (ClaudeLimitError, RateLimitedError):
        _set_status(source_id, "queued")
        raise
    except Exception as exc:
        _set_status(source_id, "failed", str(exc)[:2000])
        raise


@job_handler("render_moment")
def render_moment_job(payload: dict) -> None:
    """
    Job for the dashboard's "Render" button on a saved candidate: payload = {"moment_id": int}.
    Uses the same style, facecam and video as the original run.
    """
    moment_id = int(payload["moment_id"])
    with session_scope() as s:
        m = s.get(Moment, moment_id)
        if m is None:
            raise ValueError(f"Moment #{moment_id} not found")
        source_id = m.source_id
        video_path, transcript_file = m.source.video_path, m.source.transcript_path
    # The video's file was freed by the disk upkeep (all its clips were done) → say so, don't retry
    if not video_path or not Path(video_path).exists():
        raise PermanentError("This video's file was deleted to save disk space — add the video again to render it")
    if not transcript_file or not Path(transcript_file).exists():
        raise PermanentError("This video has no transcript any more — add the video again to render it")
    video, transcript_path = Path(video_path), Path(transcript_file)
    info = ffmpeg.probe(video, allow_audio_only=True)
    template = template_for(source_id)
    facecam = None if info.width == 0 else _facecam_for(source_id, video, info, template)
    _render_moment(moment_id, video, info, Transcript.load(transcript_path), template, facecam)


@job_handler("rerender_clip")
def rerender_clip_job(payload: dict) -> None:
    """Job-queue entry point for the dashboard's Re-render button: payload = {"clip_id": int}."""
    rerender_clip(int(payload["clip_id"]))


def rerender_clip(clip_id: int) -> None:
    """
    Render an existing clip again (e.g. after a caption/style fix) without
    downloading, transcribing or asking Claude again. Overwrites the clip file.
    """
    # Look up everything we need: the moment + the source's video and transcript
    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        if clip is None:
            raise ValueError(f"Clip #{clip_id} not found")
        m = clip.moment
        src = m.source
        source_id = src.id
        # The source video/transcript may have been cleaned up → clear error, no pointless retries
        # (the error is saved when this block ends; we raise right after it, outside the session)
        missing = not src.video_path or not Path(src.video_path).exists() or not src.transcript_path
        if missing:
            clip.error = "Source video or transcript no longer on disk — re-add the video to render again"
            clip.status = "failed"
    if missing:
        raise PermanentError("Source video or transcript no longer on disk")

    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        m = clip.moment
        src = m.source
        video, transcript_path = Path(src.video_path), Path(src.transcript_path)
        start, end, hook = m.start_sec, m.end_sec, m.hook
        teaser = (m.teaser_start, m.teaser_end) if m.teaser_start is not None else None
        clip.status = "rendering"

    template = template_for(source_id)
    info = ffmpeg.probe(video, allow_audio_only=True)
    try:
        # Audio-first sources: render from the downloaded part of the video (times shifted onto it)
        video, info, offset = _clip_video(source_id, video, info, start, end, teaser)
        words, start, end, teaser = _shift(Transcript.load(transcript_path).words, start, end, teaser, offset)
        result = render.render_clip(
            video_path=video,
            video_info=info,
            words=words,
            start=start,
            end=end,
            hook_text=hook,
            template=template,
            out_dir=paths.clip_dir(clip_id),
            facecam=_facecam_for(source_id, video, info, template),
            teaser=teaser,
        )
        apply_logo(source_id, result.path)  # logo campaigns: the logo again on the fresh render
        # Back to the review queue with the fresh file
        with session_scope() as s:
            c = s.get(Clip, clip_id)
            c.file_path, c.duration_sec = str(result.path), result.duration
            c.status, c.error, c.template_name = "pending_review", None, template.name
            c.look = result.look or None  # a re-render takes the next look in the rotation
        review_bot.send_preview_async(clip_id)
    except Exception as exc:
        with session_scope() as s:
            c = s.get(Clip, clip_id)
            c.status, c.error = "failed", str(exc)[:2000]
        raise


def _facecam_for(source_id: int, video: Path, info: ffmpeg.VideoInfo, template):  # noqa: ANN001, ANN202
    """Facecam box for a source, only when the template's layout can use it."""
    if template.layout not in ("auto", "facecam_split"):
        return None
    try:
        return profiles.get_facecam(source_id, video, info)
    except Exception:
        # Facecam detection is a bonus; never fail the whole render because of it
        log.exception("Facecam detection failed for source #%d — continuing without", source_id)
        return None


SECTION_PAD_SEC = 20.0  # extra video around a clipped part (cut edges, teaser, silence trimming)


def _use_audio_first(url: str) -> bool:
    """Download audio first? Only online videos longer than `audio_first_min_minutes` (0 = never)."""
    minutes = get_settings().audio_first_min_minutes
    # Twitch VODs only: their part downloads work (30 s at 1080p in ~10 s). YouTube refuses part
    # downloads (403 on direct links, yt-dlp sections fail: ffmpeg 69) -> full download there.
    if minutes <= 0 or ingest.detect_kind(url) != "ytdlp" or "twitch.tv/" not in url:
        return False
    duration = ingest.remote_duration(url)
    return bool(duration and duration >= minutes * 60)


def _clip_video(source_id: int, video: Path, info: ffmpeg.VideoInfo, start: float, end: float, teaser):  # noqa: ANN001, ANN202
    """
    (video, info, offset) to render [start, end] (+ teaser) from. Normal sources: the full video,
    offset 0. Audio-first sources: a downloaded part starting `offset` seconds into the video; if
    that fails, the whole video is downloaded once and used from then on.
    """
    if not load_options(source_id).get("audio_first"):
        return video, info, 0.0
    lo = max(0.0, min(start, teaser[0] if teaser else start) - SECTION_PAD_SEC)
    hi = max(end, teaser[1] if teaser else end) + SECTION_PAD_SEC
    with session_scope() as s:
        url = s.get(Source, source_id).url
    try:
        part = ingest.download_section(url, source_id, lo, hi)
        return part, ffmpeg.probe(part), lo
    except Exception:
        log.warning("Source #%d: part download failed — downloading the full video instead", source_id, exc_info=True)
        result = ingest.download(url, source_id)
        with session_scope() as s:
            s.get(Source, source_id).video_path = str(result.video_path)
        save_options(source_id, {"audio_first": False})
        return result.video_path, ffmpeg.probe(result.video_path), 0.0


def _shift(words: list, start: float, end: float, teaser, offset: float):  # noqa: ANN001, ANN202
    """Move words / clip range / teaser onto a part of the video that starts at `offset`."""
    if not offset:
        return words, start, end, teaser
    from samclips.services.transcribe.schemas import Word

    moved = [Word(text=w.text, start=w.start - offset, end=w.end - offset) for w in words if w.end > offset]
    return moved, start - offset, end - offset, ((teaser[0] - offset, teaser[1] - offset) if teaser else None)


def apply_logo(source_id: int, video: Path) -> bool:
    """
    A video made for a LOGO campaign (PLAN L): burn the campaign's logo into the finished clip, in the
    corner / size its rules say, then check a frame to prove it's there. Returns True when a logo was
    added; raises LogoMissing when the campaign needs one but it can't be added (the clip then fails
    instead of going out without it). Other videos: nothing happens (False).
    """
    from samclips.services.render import logo as logo_render
    from samclips.services.scout import logo as logo_scout

    spec = logo_scout.for_source(load_options(source_id))
    if spec is None:
        return False
    png, corner, size = spec
    logo_render.burn(video, png, corner, size)
    if not logo_render.check(video, png, corner, size):
        raise logo_scout.LogoMissing("the logo isn't visible in the clip after adding it — check the logo file")
    return True


def _look_weights(source_id: int) -> dict[str, float] | None:
    """The creator's look scores from their Creator Playbook (None = no playbook / no look data yet)."""
    try:
        from samclips.services import playbook

        with session_scope() as s:
            slug = s.get(Source, source_id).creator_slug
        return playbook.look_weights(slug) if slug else None
    except Exception:  # a playbook problem must never stop a render
        log.debug("No look weights for source #%d", source_id, exc_info=True)
        return None


def _render_moment(  # noqa: ANN001 - template/facecam types are imported lazily elsewhere
    moment_id: int, video: Path, info: ffmpeg.VideoInfo, transcript: Transcript, template, facecam=None
) -> int:
    """Render one moment; a single failed clip doesn't stop the others."""
    # Create the clip row first so we have an id for its folder
    with session_scope() as s:
        m = s.get(Moment, moment_id)
        clip = Clip(moment_id=moment_id, template_name=template.name, status="rendering")
        s.add(clip)
        s.flush()
        clip_id, start, end, hook = clip.id, m.start_sec, m.end_sec, m.hook
        teaser = (m.teaser_start, m.teaser_end) if m.teaser_start is not None else None
        source_id = m.source_id

    try:
        # Audio-first sources: download just this part (+ padding) and shift all times onto it
        video, info, offset = _clip_video(source_id, video, info, start, end, teaser)
        words, start, end, teaser = _shift(transcript.words, start, end, teaser, offset)
        if facecam is None and offset:
            facecam = _facecam_for(source_id, video, info, template)
        result = render.render_clip(
            video_path=video,
            video_info=info,
            words=words,
            start=start,
            end=end,
            hook_text=hook,
            template=template,
            out_dir=paths.clip_dir(clip_id),
            facecam=facecam,
            teaser=teaser,
            look_weights=_look_weights(source_id),
        )
        # Logo campaign → its logo in the required corner, proven by a frame check (else: failed)
        apply_logo(source_id, result.path)
        # Rendered OK → ready for review (+ which look it got, for the Creator Playbook)
        with session_scope() as s:
            c = s.get(Clip, clip_id)
            c.file_path, c.duration_sec, c.status = str(result.path), result.duration, "pending_review"
            c.look = result.look or None
        # Score high enough → approved + scheduled by itself (the preview below still comes)
        auto_approve(clip_id)
        # Phone preview with Approve / Reject buttons (background upload)
        review_bot.send_preview_async(clip_id)
    except render.ClipTooShort as exc:
        # Not an error: the moment just doesn't have enough video → skipped, not shown for review
        log.info("Clip #%d skipped: %s", clip_id, exc)
        with session_scope() as s:
            c = s.get(Clip, clip_id)
            c.status, c.error = "skipped", str(exc)
    except Exception as exc:
        # Keep the error on the clip so the UI can show what went wrong
        log.exception("Clip #%d failed to render", clip_id)
        with session_scope() as s:
            c = s.get(Clip, clip_id)
            c.status, c.error = "failed", str(exc)[:2000]
    return clip_id
