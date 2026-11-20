"""
live/watcher.py — the always-on live loop (`samclips live run`).

Every few seconds:
    1. CHECK   each enabled watchlist channel every `live_check_every_sec` (one yt-dlp request each)
    2. RECORD  a channel that went live → new LiveSession + Recorder (video pieces + chat log),
               up to `live_max_parallel` at once, only while enough disk is free
    3. SPIKES  every 30 s per recording: read the chat log, find chat explosions
    4. CLIP    each new strong spike (score ≥ live_spike_min_score, max N per hour) → cut the window
               around it (45 s before → 12 s after, because chat reacts late) → it becomes a normal
               Source with its chat slice → a `process_source` job (the worker transcribes it,
               Claude picks the best 15–60 s, renders it) → it lands in the Review page
    5. FINISH  when a stream ends: session marked ended, recording kept (or deleted) per settings

Run `samclips worker` next to it — the worker does the transcription/Claude/rendering.
"""

import json
import logging
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from samclips import paths
from samclips.config import get_settings
from samclips.core.db import session_scope
from samclips.core.jobs import enqueue
from samclips.core.models import LiveChannel, LiveSession, Source
from samclips.services.live import spikes as spikes_mod
from samclips.services.live.chat import read_log
from samclips.services.live.platforms import Channel, check_live, parse_channel
from samclips.services.live.recorder import Recorder

log = logging.getLogger(__name__)

TICK_SEC = 5  # main loop pace
SPIKE_EVERY_SEC = 30  # how often each recording's chat is scanned for spikes


class _Active:
    """In-memory state of one running recording."""

    def __init__(self, session_id: int, channel_row_id: int, recorder: Recorder, opts: dict):
        self.session_id = session_id
        self.channel_row_id = channel_row_id
        self.recorder = recorder
        self.opts = opts  # niche / creator / language for clips
        self.handled: set[float] = set()  # spike start times already clipped (or skipped)
        self.clip_times: list[float] = []  # wall times clips were made (for the per-hour cap)
        self.clips_made = 0  # total clips queued from this recording
        self.last_scan = 0.0


def add_channel(url: str, *, niche: str | None = None, creator: str | None = None, language: str | None = None) -> int:
    """Put a channel on the watchlist (or update its options). Returns its id."""
    ch = parse_channel(url)
    with session_scope() as s:
        row = s.scalars(select(LiveChannel).where(LiveChannel.url == ch.url)).first()
        if row is None:
            row = LiveChannel(url=ch.url, platform=ch.platform, handle=ch.handle)
            s.add(row)
        row.niche, row.creator, row.language, row.enabled = niche, creator, language, True
        s.flush()
        return row.id


class Watcher:
    """The live loop. `run()` blocks until `stop()` (Ctrl+C in the CLI)."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self.stop_event = threading.Event()
        self.active: dict[int, _Active] = {}  # channel row id → running recording

    # ------------------------------------------------------------------ main loop

    def run(self, max_minutes: float | None = None) -> None:
        """Loop until stopped (or for `max_minutes`, used by tests)."""
        deadline = time.time() + max_minutes * 60 if max_minutes else None
        self._recover_crashed()
        log.info(
            "Live watcher started (check every %ss, max %d parallel)",
            self.settings.live_check_every_sec,
            self.settings.live_max_parallel,
        )
        try:
            while not self.stop_event.is_set():
                if deadline and time.time() > deadline:
                    break
                self._check_channels()
                for act in list(self.active.values()):
                    self._scan_spikes(act)
                    self._housekeep(act)
                    if act.recorder.finished:
                        self._finish(act)
                self.stop_event.wait(TICK_SEC)
        finally:
            # Stop all recordings cleanly (last segments closed, sessions marked ended)
            for act in list(self.active.values()):
                act.recorder.stop()
                act.recorder.join(30)
                self._scan_spikes(act, force=True)
                self._finish(act)
            log.info("Live watcher stopped")

    def _recover_crashed(self) -> None:
        """
        Close sessions left "recording" by a crash / killed process (nothing is recording them
        any more), so their channels are checked again and a new session starts if still live.
        """
        with session_scope() as s:
            stale = s.scalars(select(LiveSession).where(LiveSession.status == "recording")).all()
            for sess in stale:
                sess.status, sess.ended_at = "ended", sess.ended_at or datetime.now(UTC)
            for row in s.scalars(select(LiveChannel).where(LiveChannel.status != "idle")).all():
                row.status, row.last_checked = "idle", None
        if stale:
            log.warning("Closed %d session(s) left open by a crash", len(stale))

    def stop(self) -> None:
        """Ask the loop to stop."""
        self.stop_event.set()

    # ------------------------------------------------------------------ 1+2. check + start recording

    def _check_channels(self) -> None:
        """Check due channels; start a recording for each one that is live."""
        now = datetime.now(UTC)
        due_before = now - timedelta(seconds=self.settings.live_check_every_sec)
        with session_scope() as s:
            rows = s.scalars(select(LiveChannel).where(LiveChannel.enabled.is_(True))).all()
            due = [
                (r.id, r.url, r.niche, r.creator, r.language)
                for r in rows
                if r.id not in self.active
                and (r.last_checked is None or r.last_checked.replace(tzinfo=UTC) < due_before)
            ]
        for row_id, url, niche, creator, language in due:
            if self.stop_event.is_set():
                return
            channel = parse_channel(url)
            live = check_live(channel, self.settings.live_max_height)
            with session_scope() as s:
                row = s.get(LiveChannel, row_id)
                row.last_checked = datetime.now(UTC)
                row.status = "live" if live else "idle"
            if live is None:
                continue
            if len(self.active) >= self.settings.live_max_parallel:
                log.info("%s is live but %d recordings are already running", channel.handle, len(self.active))
                continue
            free_gb = shutil.disk_usage(paths.data_dir()).free / 1e9
            if free_gb < self.settings.live_min_free_gb:
                log.warning(
                    "Not recording %s: only %.0f GB free (min %.0f)",
                    channel.handle,
                    free_gb,
                    self.settings.live_min_free_gb,
                )
                continue
            self._start(row_id, channel, live, {"niche": niche, "creator": creator, "language": language})

    def _start(self, row_id: int, channel: Channel, live, opts: dict) -> None:  # noqa: ANN001
        """Create a LiveSession and start its Recorder."""
        with session_scope() as s:
            session = LiveSession(channel_id=row_id, title=live.title, folder="", status="recording")
            s.add(session)
            s.flush()
            session.folder = str(paths.recordings_dir() / str(session.id))
            session_id, folder = session.id, Path(session.folder)
            s.get(LiveChannel, row_id).status = "recording"
        recorder = Recorder(
            folder, channel, live, segment_sec=self.settings.live_segment_sec, max_height=self.settings.live_max_height
        )
        recorder.start()
        self.active[row_id] = _Active(session_id, row_id, recorder, opts)
        log.info("Session #%d: recording %s — %s", session_id, channel.handle, live.title)

    # ------------------------------------------------------------------ 3+4. spikes → clips

    def _scan_spikes(self, act: _Active, force: bool = False) -> None:
        """Find chat spikes in this recording and turn new strong ones into clip jobs."""
        if not force and time.time() - act.last_scan < SPIKE_EVERY_SEC:
            return
        act.last_scan = time.time()
        rec = act.recorder
        if not rec.parts:
            return
        origin = rec.parts[0]["wall_start"]
        messages = read_log(rec.folder / "chat.jsonl")
        found = spikes_mod.detect(messages, origin=origin)
        recorded_until = rec.recorded_until()

        for spike in found:
            key = spike.start
            if key in act.handled or spike.score < self.settings.live_spike_min_score:
                continue
            # Wall-clock window around the spike (chat reacts AFTER the moment)
            w0, w1 = (origin + t for t in spike.clip_window())
            if w1 > recorded_until and not force:
                continue  # the video after the spike isn't on disk yet → try again next scan
            act.handled.add(key)
            # Per-hour cap so one hype stream can't flood the review queue
            act.clip_times = [t for t in act.clip_times if t > time.time() - 3600]
            if len(act.clip_times) >= self.settings.live_max_clips_per_hour:
                log.info("Session #%d: spike at %.0fs skipped (hourly cap reached)", act.session_id, spike.start)
                continue
            if self._clip_spike(act, spike, w0, w1):
                act.clip_times.append(time.time())
                act.clips_made += 1

        # Keep the session's counters fresh for the dashboard
        with session_scope() as s:
            sess = s.get(LiveSession, act.session_id)
            sess.chat_messages, sess.spikes = len(messages), len(found)
            sess.clips_queued = act.clips_made
        (rec.folder / "spikes.json").write_text(json.dumps([sp.to_dict() for sp in found], indent=2), encoding="utf-8")

    def _clip_spike(self, act: _Active, spike: spikes_mod.Spike, w0: float, w1: float) -> bool:
        """Cut the spike window into a file → new Source (+ its chat slice) → process_source job."""
        from samclips.services.pipeline import create_source

        rec = act.recorder
        cut_dir = rec.folder / "cuts"
        cut_dir.mkdir(exist_ok=True)
        cut = rec.cut(w0, w1, cut_dir / f"spike_{int(spike.start):06d}.mp4")
        if cut is None:
            return False
        # The cut becomes a normal Source: 1 clip, with the channel's style/language
        # "live" = strict mode: only clips scoring above the cutoff, no weak fallback
        source_id = create_source(str(cut), clips_wanted=1, options={**act.opts, "live": True})
        with session_scope() as s:
            src = s.get(Source, source_id)
            src.title = f"{rec.channel.handle} live · chat {spike.ratio:.1f}x · {', '.join(spike.top[:3])}"
        # Tag the cut with its channel → the facecam is detected once per streamer and reused
        # (same framing on every clip, and no re-detection for each spike)
        from samclips.services.ingest.service import write_meta

        paths.source_dir(source_id).mkdir(parents=True, exist_ok=True)
        write_meta(
            paths.source_dir(source_id),
            {
                "channel_key": f"{rec.channel.platform}:{rec.channel.handle}",
                "channel_name": rec.channel.handle,
                "webpage_url": rec.channel.url,
            },
        )
        # Its chat slice (t = seconds into the cut) → the pipeline adds CHAT EXPLODED tags for Claude
        chat_file = paths.source_dir(source_id) / "chat.jsonl"
        chat_file.parent.mkdir(parents=True, exist_ok=True)
        chat_file.write_text("".join(m.to_json() + "\n" for m in rec.chat_between(w0, w1)), encoding="utf-8")
        job_id = enqueue("process_source", {"source_id": source_id}, priority=12)
        log.info(
            "Session #%d: chat spike %.1fx (%d msgs, top %s) → source #%d, job #%d",
            act.session_id, spike.ratio, spike.messages, spike.top[:3], source_id, job_id,
        )  # fmt: skip
        return True

    # ------------------------------------------------------------------ disk housekeeping

    def _housekeep(self, act: _Active) -> None:
        """
        Keep disk use bounded while recording:
          * rolling buffer — delete pieces older than live_buffer_min (unless keeping full recordings)
          * emergency — if free disk falls below half the minimum, stop this recording
        Only runs right after a spike scan (every ~30 s), so it's cheap.
        """
        if time.time() - act.last_scan > 1:  # piggy-back on the spike scan timing
            return
        if not self.settings.live_keep_recordings:
            deleted = act.recorder.trim_buffer(self.settings.live_buffer_min * 60)
            if deleted:
                log.info("Session #%d: rolling buffer removed %d old piece(s)", act.session_id, deleted)
        free_gb = shutil.disk_usage(paths.data_dir()).free / 1e9
        if free_gb < self.settings.live_min_free_gb / 2:
            log.error(
                "Session #%d: only %.0f GB free — stopping this recording to protect the disk", act.session_id, free_gb
            )
            act.recorder.stop()

    # ------------------------------------------------------------------ 5. finish

    def _finish(self, act: _Active) -> None:
        """Mark a finished recording as ended; optionally delete the raw pieces."""
        self.active.pop(act.channel_row_id, None)
        with session_scope() as s:
            sess = s.get(LiveSession, act.session_id)
            if sess and sess.status == "recording":
                sess.status, sess.ended_at = "ended", datetime.now(UTC)
            row = s.get(LiveChannel, act.channel_row_id)
            if row:
                row.status = "idle"
                row.last_checked = None  # check again soon (it may come back after a crash)
        if not self.settings.live_keep_recordings:
            for seg in act.recorder.folder.glob("seg_*.ts"):
                seg.unlink(missing_ok=True)
        log.info("Session #%d ended", act.session_id)


def session_to_source(session_id: int) -> int:
    """
    Turn a whole finished recording into one long Source (+ its full chat log) and queue it,
    so the normal long-video flow (all chunks + judge + chat/audio tags) picks the best moments.
    """
    from samclips.services.pipeline import create_source

    with session_scope() as s:
        sess = s.get(LiveSession, session_id)
        if sess is None:
            raise ValueError(f"Session #{session_id} not found")
        folder = Path(sess.folder)
        channel = s.get(LiveChannel, sess.channel_id)
        opts = {"niche": channel.niche, "creator": channel.creator, "language": channel.language}
        title = f"{channel.handle} live · {sess.title or ''}".strip(" ·")

    # Join all pieces into one file (stream copy) and build the matching chat log
    rec = Recorder.__new__(Recorder)
    rec.folder, rec.parts, rec._threads, rec.segment_sec = (
        folder,
        json.loads((folder / "parts.json").read_text()),
        [],
        600,
    )
    segs = rec.segments()
    if not segs:
        raise RuntimeError(f"Session #{session_id} has no recorded video")
    full = rec.cut(segs[0][1], segs[-1][2], folder / "full.mp4")
    if full is None:
        raise RuntimeError("Could not join the recording")
    source_id = create_source(str(full), options=opts)
    with session_scope() as s:
        s.get(Source, source_id).title = title
    chat_file = paths.source_dir(source_id) / "chat.jsonl"
    chat_file.parent.mkdir(parents=True, exist_ok=True)
    chat_file.write_text(
        "".join(m.to_json() + "\n" for m in rec.chat_between(segs[0][1], segs[-1][2])), encoding="utf-8"
    )
    enqueue("process_source", {"source_id": source_id}, priority=8)
    return source_id
