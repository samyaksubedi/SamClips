"""
live/recorder.py — record one live stream (+ its chat) until it ends.

Files in the session folder (C:\\SamClipsData\\recordings\\<session id>\\):
    seg_p00_0000.ts ...   video in 10-minute pieces (.ts survives crashes; any piece is playable)
    segments_p00.csv      ffmpeg's list of finished pieces with their start/end times
    parts.json            wall-clock start of each "part" (a new part starts after a reconnect)
    chat.jsonl            every chat message, one JSON per line (t = Unix time it arrived)

Why parts: stream URLs expire after some hours (YouTube ~6 h). When ffmpeg stops but the
channel is still live, we fetch a fresh URL and continue in a new part.

Times: everything is mapped to WALL-CLOCK time (Unix seconds), because chat messages are
timestamped that way. `cut(w0, w1)` turns a wall-clock window into a video file.
"""

import csv
import json
import logging
import subprocess
import sys
import threading
import time
from pathlib import Path

from samclips.services.live import chat as chat_mod
from samclips.services.live.platforms import Channel, LiveInfo, check_live

log = logging.getLogger(__name__)


class Recorder:
    """Records video segments + chat for one live session in background threads."""

    def __init__(
        self, folder: Path, channel: Channel, live: LiveInfo, *, segment_sec: int = 600, max_height: int = 1080
    ):
        self.folder = folder
        self.channel = channel
        self.live = live
        self.segment_sec = segment_sec
        self.max_height = max_height
        self.stop_event = threading.Event()
        self.chat_count = 0
        self.parts: list[dict] = []  # [{"part": 0, "wall_start": 1800000000.0}]
        self._proc: subprocess.Popen | None = None
        self._streamlink: subprocess.Popen | None = None
        self._threads: list[threading.Thread] = []
        folder.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """Start recording video and chat in background threads."""
        for target, name in ((self._video_loop, "video"), (self._chat_loop, "chat")):
            t = threading.Thread(target=target, name=f"rec-{self.channel.handle}-{name}", daemon=True)
            t.start()
            self._threads.append(t)
        log.info("Recording %s:%s → %s", self.channel.platform, self.channel.handle, self.folder)

    def stop(self) -> None:
        """Ask everything to stop; ffmpeg finishes the current segment cleanly."""
        self.stop_event.set()
        # Twitch: stopping Streamlink ends ffmpeg's input → ffmpeg closes the last segment itself
        if self._streamlink and self._streamlink.poll() is None:
            self._streamlink.terminate()
        elif self._proc and self._proc.poll() is None:
            try:
                # ffmpeg reading URLs: 'q' on stdin = quit gracefully
                assert self._proc.stdin is not None
                self._proc.stdin.write(b"q")
                self._proc.stdin.flush()
            except (OSError, AssertionError):
                self._proc.terminate()

    @property
    def finished(self) -> bool:
        """True once the video thread has ended (stream over or stopped)."""
        return bool(self._threads) and not self._threads[0].is_alive()

    def join(self, timeout: float = 30) -> None:
        """Wait for the threads to finish."""
        for t in self._threads:
            t.join(timeout)

    # ------------------------------------------------------------------ video

    def _video_loop(self) -> None:
        """Run ffmpeg; when it stops while the channel is still live, continue in a new part."""
        live = self.live
        part = 0
        while not self.stop_event.is_set():
            self._record_part(part, live)
            if self.stop_event.is_set():
                break
            # ffmpeg ended by itself: stream over, or the URL expired → check again
            fresh = check_live(self.channel, self.max_height)
            if fresh is None:
                log.info("%s went offline — recording finished", self.channel.handle)
                break
            live, part = fresh, part + 1
            log.info("%s still live — continuing in part %d", self.channel.handle, part)

    def _record_part(self, part: int, live: LiveInfo) -> None:
        """
        One recording run: copy the stream (no re-encoding) into 10-minute .ts segments.

        Twitch → Streamlink feeds ffmpeg (Streamlink SKIPS Twitch's ad breaks, which anonymous
        viewers would otherwise record as "Commercial break in progress").
        YouTube/Kick → ffmpeg reads the HLS URL(s) directly (YouTube: separate video + audio).
        """
        segment_out = [
            "-c", "copy", "-f", "segment", "-segment_time", str(self.segment_sec), "-reset_timestamps", "1",
            "-segment_list", str(self.folder / f"segments_p{part:02d}.csv"), "-segment_list_type", "csv",
            str(self.folder / f"seg_p{part:02d}_%04d.ts"),
        ]  # fmt: skip
        # Remember when this part started (wall clock) — maps video time ↔ chat time
        self.parts.append({"part": part, "wall_start": time.time()})
        (self.folder / "parts.json").write_text(json.dumps(self.parts), encoding="utf-8")
        log_file = (self.folder / f"ffmpeg_p{part:02d}.log").open("wb")
        streamlink = None

        if self.channel.platform == "twitch":
            # Streamlink (ad-free) → stdout → ffmpeg stdin
            h = self.max_height
            streamlink = subprocess.Popen(
                [sys.executable, "-m", "streamlink", "--stdout", self.channel.url, f"{h}p60,{h}p,best"],
                stdout=subprocess.PIPE,
                stderr=log_file,
            )
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", "pipe:0",
                   "-map", "0:v:0", "-map", "0:a:0?", *segment_out]  # fmt: skip
            self._proc = subprocess.Popen(cmd, stdin=streamlink.stdout, stdout=subprocess.DEVNULL, stderr=log_file)
        else:
            inputs: list[str] = []
            for url in live.stream_urls:
                # Reconnect options help ffmpeg ride out short network hiccups
                inputs += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "10", "-i", url]
            # Two inputs = YouTube's separate video + audio; one input = combined stream
            two = len(live.stream_urls) == 2
            maps = ["-map", "0:v:0", "-map", "1:a:0"] if two else ["-map", "0:v:0", "-map", "0:a:0?"]
            # Keep YouTube's own clock for BOTH inputs (-copyts), then shift ALL streams together so the
            # file starts near 0 (-avoid_negative_ts make_zero). Without this ffmpeg reset each input to
            # 0 on its own, and the audio could play up to ~2 s before its picture (measured 2026-11-20:
            # the two streams' first pieces started 2.0 s apart; clip "Speed hits 63 million" had the
            # voice 2 s early). Not "-start_at_zero": that shifts each input separately (same bug).
            sync_in = ["-copyts"] if two else []
            sync_out = ["-avoid_negative_ts", "make_zero"] if two else []
            cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                *sync_in,
                *inputs,
                *maps,
                *sync_out,
                *segment_out,
            ]
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_file)

        self._streamlink = streamlink
        self._proc.wait()
        if streamlink and streamlink.poll() is None:
            streamlink.terminate()
        log_file.close()

    # ------------------------------------------------------------------ chat

    def _chat_loop(self) -> None:
        """Write every chat message to chat.jsonl until stopped (Kick: currently unavailable)."""
        readers = {
            "twitch": lambda: chat_mod.twitch_live(self.channel.handle, self.stop_event),
            "youtube": lambda: chat_mod.youtube_live(self.live.webpage_url, self.stop_event, self.folder / "chatwork"),
            "kick": lambda: chat_mod.kick_live(self.channel.handle, self.stop_event),
        }
        reader = readers.get(self.channel.platform)
        if reader is None:
            return
        with (self.folder / "chat.jsonl").open("a", encoding="utf-8") as fh:
            for msg in reader():
                fh.write(msg.to_json() + "\n")
                fh.flush()
                self.chat_count += 1
                if self.stop_event.is_set() or self.finished:
                    break

    # ------------------------------------------------------------------ timeline + cutting

    def segments(self) -> list[tuple[Path, float, float]]:
        """
        All recorded pieces as (file, wall_start, wall_end) — including the one being written now.

        Wall times are anchored on each file's LAST-WRITE time (a live recording is written in
        real time, so "last write" ≈ the wall-clock moment its last frame aired). This stays
        correct even when skipped Twitch ads or network hiccups leave gaps in the video.
        """
        # Remembered times per finished piece (needed once old pieces are deleted by the rolling buffer)
        times: dict[str, tuple[float, float]] = self.__dict__.setdefault("_times", {})
        result: list[tuple[Path, float, float]] = []
        for p in self.parts:
            part = p["part"]
            durations: list[tuple[Path, float]] = []
            csv_path = self.folder / f"segments_p{part:02d}.csv"
            if csv_path.exists():
                with csv_path.open(newline="", encoding="utf-8") as fh:
                    for row in csv.reader(fh):
                        if len(row) >= 3:
                            durations.append((self.folder / row[0], float(row[2]) - float(row[1])))
            # Finished pieces: end = file mtime, start = end − duration (cached for after deletion)
            last_end = p["wall_start"]
            for f, dur in durations:
                if f.name not in times and f.exists():
                    end = f.stat().st_mtime
                    times[f.name] = (end - dur, end)
                if f.name in times:
                    last_end = times[f.name][1]
                    if f.exists():
                        result.append((f, *times[f.name]))
            # The piece currently growing (not in the CSV yet): from the previous end to its last write
            growing = self.folder / f"seg_p{part:02d}_{len(durations):04d}.ts"
            if growing.exists():
                result.append((growing, last_end, growing.stat().st_mtime))
        return result

    def trim_buffer(self, keep_seconds: float) -> int:
        """
        Rolling buffer: delete finished pieces that ended more than `keep_seconds` ago
        (spike clips were already cut from them). Returns how many files were deleted.
        """
        cutoff = time.time() - keep_seconds
        deleted = 0
        segs = self.segments()
        # Never delete the newest (growing) piece
        for f, _start, end in segs[:-1]:
            if end < cutoff:
                f.unlink(missing_ok=True)
                deleted += 1
        return deleted

    def recorded_until(self) -> float:
        """Wall-clock time up to which video is on disk (a few seconds behind 'now' while live)."""
        segs = self.segments()
        return min(segs[-1][2], time.time() - 5) if segs else 0.0

    def cut(self, wall_start: float, wall_end: float, out_path: Path) -> Path | None:
        """
        Save the wall-clock window [wall_start, wall_end] as an MP4 (stream copy, no re-encode).
        Joins pieces if the window crosses a segment boundary. None if nothing is recorded there.
        """
        pieces = [(f, a, b) for f, a, b in self.segments() if b > wall_start and a < wall_end and f.exists()]
        if not pieces:
            return None
        first_start = pieces[0][1]
        offset = max(0.0, wall_start - first_start)
        # Concat LIST (not "concat:" protocol): every piece restarts its timestamps at 0, and the
        # list method shifts each piece to follow the previous one, so durations stay correct
        list_file = out_path.with_suffix(".txt")
        list_file.write_text("".join(f"file '{f.as_posix()}'\n" for f, _, _ in pieces), encoding="utf-8")
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-ss", f"{offset:.2f}", "-t", f"{wall_end - wall_start:.2f}", "-c", "copy", "-movflags", "+faststart",
            str(out_path),
        ]  # fmt: skip
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        list_file.unlink(missing_ok=True)
        if proc.returncode != 0 or not out_path.exists():
            log.warning("Cut failed: %s", (proc.stderr or "")[-400:])
            return None
        return out_path

    def chat_between(self, wall_start: float, wall_end: float) -> list[chat_mod.ChatMessage]:
        """Chat messages in a window, with t converted to seconds from wall_start (for a cut clip)."""
        return [
            chat_mod.ChatMessage(t=m.t - wall_start, author=m.author, text=m.text)
            for m in chat_mod.read_log(self.folder / "chat.jsonl")
            if wall_start <= m.t <= wall_end
        ]
