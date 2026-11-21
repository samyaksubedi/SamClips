"""
live/watcher.py — the always-on live loop (`samclips live run`).

Every few seconds:
    1. CHECK   each enabled watchlist channel every `live_check_every_sec` (one yt-dlp request each)
    2. RECORD  a channel that went live → new LiveSession + Recorder (video pieces + chat log),
               up to `live_max_parallel` at once, only while enough disk is free
    3. DETECT  every 30 s per recording, three detectors (PLAN Phase 5b):
                 chat  — chat explosions (spikes.py)
                 audio — sustained screaming/laughing vs the stream's last 10 min (audio_spikes.py)
                 sweep — every `live_sweep_min` minutes the newest minutes go through the full
                         Whisper + Claude flow (finds funny lines / stories nobody reacted to)
    4. CLIP    each new strong spike (max N per hour) → cut the window around it → a normal Source
               (+ chat slice) → a `process_source` job (the worker transcribes it, Claude picks the
               best 15–60 s, renders it) → Review page. A window already cut by another detector
               isn't cut again; sweep cuts skip moments a spike already clipped.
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
from samclips.core.resources import check_ram
from samclips.services.live import spikes as spikes_mod
from samclips.services.live.audio_spikes import LiveAudio
from samclips.services.live.chat import read_log
from samclips.services.live.platforms import Channel, check_live, parse_channel
from samclips.services.live.recorder import Recorder
from samclips.services.notify import messages
from samclips.services.notify.telegram import notify

log = logging.getLogger(__name__)

TICK_SEC = 5  # main loop pace
SPIKE_EVERY_SEC = 30  # how often each recording's chat is scanned for spikes
SWEEP_OVERLAP_SEC = 60  # each Claude sweep starts 1 min before the previous one ended (edge moments)


def _overlap_share(w0: float, w1: float, windows: list[tuple[float, float]]) -> float:
    """Largest share of [w0, w1] already covered by one earlier cut window (0–1)."""
    length = max(1e-9, w1 - w0)
    return max((max(0.0, min(w1, b) - max(w0, a)) / length for a, b in windows), default=0.0)


class _Active:
    """In-memory state of one running recording."""

    def __init__(self, session_id: int, channel_row_id: int, recorder: Recorder, opts: dict):
        self.session_id = session_id
        self.channel_row_id = channel_row_id
        self.recorder = recorder
        self.opts = opts  # niche / creator / language for clips
        self.handled: set[tuple[str, float]] = set()  # (detector, spike start) already clipped/skipped
        self.clip_times: list[float] = []  # wall times clips were made (for the per-hour cap)
        self.clips_made = 0  # total clips queued from this recording
        self.last_scan = 0.0
        self.cut_windows: list[tuple[float, float]] = []  # wall-time windows already cut (any detector)
        self.audio: LiveAudio | None = None  # growing loudness curve (created with the first piece)
        self.swept_until: float | None = None  # wall time up to which the Claude sweep has looked


def add_channel(
    url: str,
    *,
    niche: str | None = None,
    creator: str | None = None,
    language: str | None = None,
    once: bool = False,
    campaign_id: int | None = None,
) -> int:
    """
    Put a channel on the watchlist (or update its options). Returns its id.
    `once`: only for the stream that is live now (a Record tap) — switched off again when it ends.
    A channel you already watch for good stays watched for good.
    `campaign_id`: the joined campaign this stream is recorded for (None = a normal recording).
    """
    ch = parse_channel(url)
    with session_scope() as s:
        row = s.scalars(select(LiveChannel).where(LiveChannel.url == ch.url)).first()
        if row is None:
            row = LiveChannel(url=ch.url, platform=ch.platform, handle=ch.handle)
            s.add(row)
        always = bool(row.enabled and not row.once and row.id is not None)
        row.once = None if (always or not once) else True
        if once and always:
            return row.id  # already watched for good → keep its options as they are
        row.niche, row.creator, row.language, row.enabled = niche, creator, language or row.language, True
        row.campaign_id = campaign_id
        s.flush()
        return row.id


class Watcher:
    """The live loop. `run()` blocks until `stop()` (Ctrl+C in the CLI)."""

    @property
    def settings(self):  # noqa: ANN201 - Settings
        """Always the current settings (changed from the dashboard / Telegram → used on the next check)."""
        return get_settings()

    def __init__(self) -> None:
        self.stop_event = threading.Event()
        self.active: dict[int, _Active] = {}  # channel row id → running recording
        self.last_ram_check = 0.0
        self.last_discover = 0.0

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
                # Heartbeat for Telegram /status ("live watcher running?")
                from samclips.core import control

                control.beat("live")
                # Low-RAM alert (Telegram) about once a minute while recording
                if self.active and time.time() - self.last_ram_check > 60:
                    self.last_ram_check = time.time()
                    check_ram(f"{len(self.active)} live recording(s)")
                # Discovery: campaign creators live right now that we don't record yet → Telegram
                every = self.settings.live_discover_min * 60
                if every > 0 and time.time() - self.last_discover > every:
                    self.last_discover = time.time()
                    try:
                        from samclips.services.live import discover

                        discover.alert_new(self.settings.live_discover_query)
                    except Exception:  # search failed / rate-limited → try again next round
                        log.warning("Live discovery failed", exc_info=True)
                for act in list(self.active.values()):
                    self._scan_spikes(act)
                    self._housekeep(act)
                    if act.recorder.finished:
                        self._finish(act, stream_ended=True)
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
            stale_folders = [Path(sess.folder) for sess in stale]
            for sess in stale:
                sess.status, sess.ended_at = "ended", sess.ended_at or datetime.now(UTC)
            for row in s.scalars(select(LiveChannel).where(LiveChannel.status != "idle")).all():
                row.status, row.last_checked = "idle", None
            # Raw pieces of sessions that ended over 2 days ago (kept a while for `live replay` /
            # `live to-source`); clips and full videos made from them stay
            old_cutoff = datetime.now(UTC) - timedelta(days=2)
            old_folders = [
                Path(x.folder)
                for x in s.scalars(select(LiveSession).where(LiveSession.status == "ended")).all()
                if x.ended_at and x.ended_at.replace(tzinfo=UTC) < old_cutoff
            ]
        if stale:
            log.warning("Closed %d session(s) left open by a crash", len(stale))
        if not self.settings.live_keep_recordings:
            # A crashed session's raw pieces are deleted like a normal stream end (was a disk leak:
            # ~7 GB left behind by restarts on 2026-11-20)
            freed = 0
            for folder in stale_folders + old_folders:
                for seg in folder.glob("seg_*.ts"):
                    freed += seg.stat().st_size
                    seg.unlink(missing_ok=True)
            if freed:
                log.info("Freed %.1f GB of raw recording pieces", freed / 1e9)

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
                (r.id, r.url, r.niche, r.creator, r.language, r.campaign_id)
                for r in rows
                if r.id not in self.active
                and (r.last_checked is None or r.last_checked.replace(tzinfo=UTC) < due_before)
            ]
        for row_id, url, niche, creator, language, campaign_id in due:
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
            # Paused from Telegram (/pause): no NEW recordings (running ones go on)
            from samclips.core import control

            if control.is_paused():
                log.info("%s is live but SamClips is paused — not recording", channel.handle)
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
            opts = {"niche": niche, "creator": creator, "language": language}
            if campaign_id:
                opts["campaign_id"] = campaign_id  # every cut of this stream is a campaign clip
            self._start(row_id, channel, live, opts)

    def _start(self, row_id: int, channel: Channel, live, opts: dict) -> None:  # noqa: ANN001
        """Create a LiveSession and start its Recorder."""
        with session_scope() as s:
            session = LiveSession(
                channel_id=row_id, title=live.title, folder="", status="recording", campaign_id=opts.get("campaign_id")
            )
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
        notify(messages.live_started(channel.handle, live.title))

    # ------------------------------------------------------------------ 3+4. spikes → clips

    def _scan_spikes(self, act: _Active, force: bool = False) -> None:
        """Run the chat + audio detectors (and the sweep) and turn new strong hits into clip jobs."""
        if not force and time.time() - act.last_scan < SPIKE_EVERY_SEC:
            return
        act.last_scan = time.time()
        rec = act.recorder
        if not rec.parts:
            return
        origin = rec.parts[0]["wall_start"]
        recorded_until = rec.recorded_until()

        # --- Detector 1: chat explosions ---
        messages = read_log(rec.folder / "chat.jsonl")
        found = spikes_mod.detect(messages, origin=origin)
        hits: list[tuple[str, float, float, float, str]] = []  # (detector, key, w0, w1, title label)
        for sp in found:
            if sp.score >= self.settings.live_spike_min_score:
                w0, w1 = (origin + t for t in sp.clip_window())
                hits.append(("chat", sp.start, w0, w1, f"chat {sp.ratio:.1f}x · {', '.join(sp.top[:3])}"))

        # --- Detector 2: sustained screaming / laughing in the stream audio ---
        audio_found = []
        if self.settings.live_audio_spikes:
            if act.audio is None:
                act.audio = LiveAudio(origin)
            act.audio.update(rec, time.time())
            audio_found = act.audio.spikes()
            for sp in audio_found:
                w0, w1 = (origin + t for t in sp.clip_window())
                kind = "screaming" if sp.screaming else "loud"
                hits.append(("audio", sp.start, w0, w1, f"audio {kind} {sp.density:.0%}"))

        # Handle hits in time order; each window is cut once, whichever detector saw it first
        for detector, key, w0, w1, label in sorted(hits, key=lambda h: h[2]):
            if (detector, key) in act.handled:
                continue
            if w1 > recorded_until and not force:
                continue  # the video after the spike isn't on disk yet → try again next scan
            act.handled.add((detector, key))
            # Mostly cut already (by the other detector, or an earlier version of this spike)? → skip
            if _overlap_share(w0, w1, act.cut_windows) > 0.5:
                continue
            # Per-hour cap so one hype stream can't flood the review queue
            act.clip_times = [t for t in act.clip_times if t > time.time() - 3600]
            if len(act.clip_times) >= self.settings.live_max_clips_per_hour:
                log.info("Session #%d: %s spike skipped (hourly cap reached)", act.session_id, detector)
                continue
            if self._queue_cut(act, w0, w1, name=f"{detector}_{int(key):06d}", label=label):
                act.clip_times.append(time.time())

        # --- Detector 3: the Claude sweep over everything recorded since the last sweep ---
        self._sweep(act, origin, recorded_until, force)

        # Keep the session's counters fresh for the dashboard
        with session_scope() as s:
            sess = s.get(LiveSession, act.session_id)
            sess.chat_messages, sess.spikes = len(messages), len(found) + len(audio_found)
            sess.clips_queued = act.clips_made
        (rec.folder / "spikes.json").write_text(json.dumps([sp.to_dict() for sp in found], indent=2), encoding="utf-8")
        (rec.folder / "audio_spikes.json").write_text(
            json.dumps([sp.to_dict() for sp in audio_found], indent=2), encoding="utf-8"
        )

    def _sweep(self, act: _Active, origin: float, recorded_until: float, force: bool) -> None:
        """
        Every `live_sweep_min` minutes: cut the newest minutes (+1 min overlap with the previous
        sweep) and send them through the normal Whisper + Claude flow. Moments a spike already
        clipped are excluded, so the sweep only adds what the spikes missed.
        """
        every = self.settings.live_sweep_min * 60
        if every <= 0:
            return
        if act.swept_until is None:
            act.swept_until = origin
        new = recorded_until - act.swept_until
        # On stop (force): sweep the remainder too, if there's a meaningful amount
        if new < every and not (force and new >= 120):
            return
        w0 = max(origin, act.swept_until - SWEEP_OVERLAP_SEC)
        # Never reach back past the rolling buffer (those pieces are deleted)
        if not self.settings.live_keep_recordings:
            w0 = max(w0, recorded_until - self.settings.live_buffer_min * 60 + 30)
        w1 = recorded_until
        act.swept_until = w1
        # Spike windows inside this sweep → "exclude" ranges in the cut's own seconds
        exclude = [[max(0.0, a - w0), min(w1, b) - w0] for a, b in act.cut_windows if b > w0 and a < w1]
        from samclips.core.timefmt import clock

        stamp = clock(datetime.fromtimestamp(w0), local=False)  # "1:05 PM" (already local time)
        self._queue_cut(
            act,
            w0,
            w1,
            name=f"sweep_{int(w0 - origin):06d}",
            label=f"sweep from {stamp} ({(w1 - w0) / 60:.0f} min)",
            clips_wanted=0,  # auto: ~1 per 6 min; only moments scoring ≥ the cutoff are rendered
            extra={"exclude": exclude} if exclude else None,
            priority=10,
            remember=False,  # a sweep doesn't block later spikes in the same minutes
        )

    def _queue_cut(
        self,
        act: _Active,
        w0: float,
        w1: float,
        *,
        name: str,
        label: str,
        clips_wanted: int = 1,
        extra: dict | None = None,
        priority: int = 12,
        remember: bool = True,
    ) -> bool:
        """Cut [w0, w1] into a file → new Source (+ its chat slice) → process_source job."""
        from samclips.services.ingest.service import write_meta
        from samclips.services.pipeline import create_source

        rec = act.recorder
        cut_dir = rec.folder / "cuts"
        cut_dir.mkdir(exist_ok=True)
        cut = rec.cut(w0, w1, cut_dir / f"{name}.mp4")
        if cut is None:
            return False
        # The cut becomes a normal Source with the channel's style/language.
        # "live" = strict mode: only clips scoring above the cutoff, no weak fallback.
        # "detector" is kept in the options so the dashboard / stats can show which one found it.
        detector = name.split("_")[0]
        # session_id + wall_start let the pipeline compare picks across cuts in stream time (no duplicates)
        options = {
            **act.opts,
            "live": True,
            "detector": detector,
            "session_id": act.session_id,
            "creator_name": rec.channel.handle,  # links clips to the streamer on the Creators pages
            "wall_start": w0,
            **(extra or {}),
        }
        source_id = create_source(str(cut), clips_wanted=clips_wanted, options=options)
        with session_scope() as s:
            s.get(Source, source_id).title = f"{rec.channel.handle} live · {label}"
        # Tag the cut with its channel → the facecam is detected once per streamer and reused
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
        chat_file.write_text("".join(m.to_json() + "\n" for m in rec.chat_between(w0, w1)), encoding="utf-8")
        job_id = enqueue("process_source", {"source_id": source_id}, priority=priority)
        if remember:
            act.cut_windows.append((w0, w1))
        act.clips_made += 1
        log.info("Session #%d: %s → source #%d, job #%d", act.session_id, label, source_id, job_id)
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
            notify(
                messages.disk_low(free_gb, act.recorder.channel.handle),
                key="disk_low",
                cooldown_sec=3600,
            )

    # ------------------------------------------------------------------ 5. finish

    def _finish(self, act: _Active, *, stream_ended: bool = False) -> None:
        """
        Mark a finished recording as ended; optionally delete the raw pieces.
        `stream_ended` = the stream really ended (alert the user) vs. the app is just stopping.
        """
        self.active.pop(act.channel_row_id, None)
        with session_scope() as s:
            sess = s.get(LiveSession, act.session_id)
            if sess and sess.status == "recording":
                sess.status, sess.ended_at = "ended", datetime.now(UTC)
            row = s.get(LiveChannel, act.channel_row_id)
            if row:
                row.status = "idle"
                row.last_checked = None  # check again soon (it may come back after a crash)
                if stream_ended and row.once:
                    # Recorded from a [🔴 Record] tap → that stream only; the next one asks again
                    row.enabled, row.once, row.campaign_id = False, None, None
        if not self.settings.live_keep_recordings:
            for seg in act.recorder.folder.glob("seg_*.ts"):
                seg.unlink(missing_ok=True)
        log.info("Session #%d ended", act.session_id)
        if stream_ended:
            notify(messages.stream_ended(act.recorder.channel.handle, act.clips_made))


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
        if sess.campaign_id:
            opts["campaign_id"] = sess.campaign_id  # recorded for a campaign → the full video is too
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
