"""
core/lanes.py — three worker lanes instead of one queue for everything (PLAN "Scaling safely" A).

With one worker, a 40-minute transcription of a long VOD made a post (and its 30-minute campaign
submit window) wait behind it. Now each kind of work has its own process:

    clipping     downloads, Whisper, Claude moment picking, renders, compilations, viral examples
                 (ONE at a time: the 6 GB GPU fits one Whisper / one render)
    posting      uploads, campaign submits, "delete everywhere" (the channel bot browsers)
    background   Campaign Scout, rules, join / leave, view tracking, Viral Indexer — and the
                 periodic checks (due posts, tracker, daily summary, hourly upkeep, live alerts)

`samclips worker` starts the SUPERVISOR: it runs one `samclips worker --lane <name>` process per
lane, restarts a lane that crashed (Telegram "🔁 restarted", backing off if it keeps crashing) and
stops them all when it is stopped. Each lane process also exits by itself when the supervisor is
gone (the desktop app's Quit kills the supervisor only).

Setting worker_mode = "single" keeps the old one-process worker.
"""

import logging
import subprocess
import sys
import time

log = logging.getLogger(__name__)

LANES: dict[str, tuple[str, ...]] = {
    "clipping": ("process_source", "render_moment", "rerender_clip", "make_compilation", "viral_example"),
    "posting": ("publish_post", "submit_post", "delete_clip_everywhere"),
}
LANE_NAMES = ("clipping", "posting", "background")
RESTART_MIN_SEC = 10  # first restart delay; doubles while a lane keeps crashing (max 10 min)
STABLE_SEC = 600  # a lane that ran this long before dying counts as healthy again


def lane_of(job_type: str) -> str:
    """Which lane runs a job type (anything not listed is background work)."""
    for lane, types in LANES.items():
        if job_type in types:
            return lane
    return "background"


def types_for(lane: str) -> tuple[tuple[str, ...] | None, tuple[str, ...] | None]:
    """(only these types, never these types) for a lane — background = everything not in the others."""
    if lane == "all":
        return None, None
    if lane in LANES:
        return LANES[lane], None
    if lane == "background":
        return None, tuple(t for types in LANES.values() for t in types)
    raise ValueError(f"Unknown lane {lane!r} (use one of {', '.join(LANE_NAMES)} or all)")


def runs_periodic(lane: str) -> bool:
    """Only one process runs the periodic checks (else posts would be queued twice)."""
    return lane in ("all", "background")


def _flags() -> int:
    """No console window for the lane processes on Windows."""
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _spawn(lane: str) -> subprocess.Popen:
    """Start one lane process (its output goes to the normal SamClips log); it knows our pid."""
    import os

    env = {**os.environ, "SAMCLIPS_SUPERVISOR_PID": str(os.getpid())}
    return subprocess.Popen(
        [sys.executable, "-m", "samclips", "worker", "--lane", lane], creationflags=_flags(), env=env
    )


def run_supervisor(lanes: tuple[str, ...] = LANE_NAMES, poll_sec: float = 5.0) -> None:
    """Run every lane as its own process and keep them running (blocks until stopped)."""
    from samclips.core import control

    procs: dict[str, subprocess.Popen] = {lane: _spawn(lane) for lane in lanes}
    started = {lane: time.time() for lane in lanes}
    delay = dict.fromkeys(lanes, RESTART_MIN_SEC)
    due: dict[str, float] = {}
    log.info("Worker supervisor started lanes: %s", ", ".join(lanes))
    try:
        while True:
            control.beat("supervisor")
            for lane, proc in list(procs.items()):
                if proc.poll() is None:
                    continue
                now = time.time()
                if lane not in due:  # just died → schedule a restart
                    healthy = now - started[lane] >= STABLE_SEC
                    delay[lane] = RESTART_MIN_SEC if healthy else min(600, delay[lane] * 2)
                    due[lane] = now + delay[lane]
                    log.warning("Lane %s stopped (exit %s) — restarting in %ds", lane, proc.returncode, delay[lane])
                    _tell_restart(lane, proc.returncode, delay[lane])
                elif now >= due[lane]:
                    procs[lane], started[lane] = _spawn(lane), now
                    due.pop(lane)
            time.sleep(poll_sec)
    finally:
        for proc in procs.values():
            if proc.poll() is None:
                proc.terminate()
        log.info("Worker supervisor stopped")


def _tell_restart(lane: str, code: int | None, wait: int) -> None:
    """Telegram note when a lane crashed (once an hour per lane at most)."""
    try:
        from samclips.services.notify import messages
        from samclips.services.notify.telegram import notify

        notify(messages.build("🔁", f"Worker lane '{lane}' stopped — restarting",
                              facts=[("💬", f"exit code {code}"), ("⏳", f"back in {wait} s")]),
               key=f"lane_restart:{lane}", cooldown_sec=3600)  # fmt: skip
    except Exception:  # alerts are best-effort
        log.debug("restart alert failed", exc_info=True)


def watch_parent(ppid: int | None, every_sec: float = 5.0) -> None:
    """
    In a lane process: stop the whole process as soon as the supervisor is gone (the desktop app's
    Quit / a killed supervisor) — even in the middle of a job, like the old single worker did.
    The interrupted job is re-queued when the lane starts again (requeue_interrupted).
    """
    import os
    import threading

    if not ppid:
        return

    def loop() -> None:
        while True:
            time.sleep(every_sec)
            if not parent_alive(ppid):
                log.info("Supervisor %d is gone — this lane stops", ppid)
                os._exit(0)

    threading.Thread(target=loop, daemon=True, name="watch-supervisor").start()


def parent_alive(ppid: int | None) -> bool:
    """Is the supervisor that started this lane still running? (None = not started by one)"""
    if not ppid:
        return True
    import psutil

    return psutil.pid_exists(ppid)
