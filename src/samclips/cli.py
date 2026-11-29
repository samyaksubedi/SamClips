"""
cli.py — the `samclips` terminal command.

    samclips init                 create data folders + database
    samclips doctor               check ffmpeg, NVENC, GPU, Claude
    samclips clip <url|file>      make clips now (or --queue to hand it to the worker)
    samclips style <id>           set a video's niche/creator style (--niche gta --creator ishowspeed)
    samclips templates            list style layers / show a merged template
    samclips index                Viral Indexer: learn a creator/niche style from viral Shorts
    samclips retranscribe <id>    transcribe again (e.g. --lang hi), re-pick moments, re-render
    samclips rerender <ids...>    render clips again after a style/code change
    samclips facecam <source>     show / detect / set the webcam box of a gaming video
    samclips worker               run background jobs forever
    samclips api                  start the web UI at http://127.0.0.1:8000
    samclips clips                list clips and their status
    samclips track run|show|summary   tracker: views of our posts, daily summary
    samclips earnings show|add    estimated + paid earnings
    samclips heal list|clear      self-healing browser scripts: repaired selectors
    samclips pause / resume       stop / restart all automation (also /pause in Telegram)
    (more groups: live, browser, telegram, scout, creators, channel, post, youtube — see --help)
"""

import shutil
import subprocess
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import select

from samclips import __version__, paths
from samclips.config import get_settings
from samclips.core.db import init_db, session_scope
from samclips.core.logging import setup_logging
from samclips.core.timefmt import clock

# Typer app = the command group; Console = pretty printing
app = typer.Typer(help="SamClips — local clipping automation", no_args_is_help=True)
console = Console()


@app.callback()
def _startup() -> None:
    """Runs before every command: logging + folders + database tables."""
    setup_logging()
    paths.ensure_dirs()
    init_db()


@app.command()
def init() -> None:
    """Create the data folders and database (also happens automatically)."""
    console.print(f"[green]Ready.[/] Data folder: {paths.data_dir()}")
    console.print(f"Database: {paths.db_path()}")


@app.command()
def check(fix: bool = typer.Option(False, "--fix", help="Also repair what's safe to repair")) -> None:
    """Find records that contradict each other (stuck posts, orphan schedules, old states) — and fix them."""
    from samclips.core.db import init_db
    from samclips.services import integrity

    init_db()
    found = integrity.check(fix=fix)
    if not found:
        console.print("[green]All consistent — nothing to fix.[/]")
        return
    table = Table(title="Data check" + (" (fixed)" if fix else " (run with --fix to repair)"))
    table.add_column("Found")
    table.add_column("How many", justify="right")
    table.add_column("Ids")
    table.add_column("Fixed")
    for f in found:
        ids = ", ".join(str(i) for i in f["ids"])
        table.add_row(f["what"], str(f["count"]), ids, "[green]yes[/]" if f["fixed"] else "—")
    console.print(table)


@app.command()
def doctor() -> None:
    """Check that every tool SamClips needs is installed and working."""
    from samclips.core import ffmpeg
    from samclips.core.gpu import cuda_device_count

    settings = get_settings()
    table = Table(title=f"SamClips {__version__} — system check")
    table.add_column("Check")
    table.add_column("Result")

    # ffmpeg / ffprobe on PATH
    table.add_row("ffmpeg", "OK" if shutil.which("ffmpeg") else "[red]missing[/]")
    table.add_row("ffprobe", "OK" if shutil.which("ffprobe") else "[red]missing[/]")

    # NVIDIA hardware encoder
    table.add_row("NVENC (GPU encoding)", "OK" if ffmpeg.nvenc_available() else "[yellow]not available → CPU x264[/]")

    # CUDA for Whisper
    gpus = cuda_device_count()
    table.add_row("CUDA GPUs for Whisper", str(gpus) if gpus else "[yellow]0 → CPU (slower)[/]")

    # Selected AI CLI
    ai_bin = settings.codex_bin if settings.ai_provider == "codex" else settings.claude_bin
    ai_path = shutil.which(ai_bin)
    ai_label = "Codex CLI" if settings.ai_provider == "codex" else "Claude CLI"
    ai_model = (settings.codex_model or "CLI default") if settings.ai_provider == "codex" else settings.claude_model
    if ai_path:
        version = subprocess.run([ai_path, "--version"], capture_output=True, text=True).stdout.strip()
        table.add_row(ai_label, f"OK ({version}, model: {ai_model})")
    else:
        table.add_row(ai_label, "[red]missing[/]")
    # Codex backup (takes over when Claude hits its limit)
    if settings.ai_provider == "claude" and settings.codex_fallback:
        from samclips.core import claude as claude_ai
        from samclips.core import codex

        codex_path = codex.find_binary()
        model = settings.codex_model or codex.default_model() or "CLI default"
        state = " — [yellow]ACTIVE (Claude limited)[/]" if claude_ai.is_on_backup() else ""
        table.add_row("Codex backup", f"OK (model: {model}){state}" if codex_path else "[yellow]Codex not found[/]")

    # Data folder + free disk space
    usage = shutil.disk_usage(paths.data_dir())
    table.add_row("Data folder", f"{paths.data_dir()} ({usage.free / 1e9:.0f} GB free)")
    console.print(table)


@app.command()
def clip(
    url: str = typer.Argument(..., help="YouTube/Twitch/Kick/Drive/direct link or a local file path"),
    count: int = typer.Option(None, "--count", "-n", help="How many clips to make"),
    queue: bool = typer.Option(False, "--queue", help="Hand to the background worker instead of running now"),
    lang: str = typer.Option(None, "--lang", help="Force speech language, e.g. hi, en (default: auto-detect)"),
    niche: str = typer.Option(None, "--niche", help="Style layer for the niche, e.g. gta"),
    creator: str = typer.Option(None, "--creator", help="Style layer for the creator, e.g. ishowspeed"),
    gemini: bool = typer.Option(
        None, "--gemini/--no-gemini", help="Also ask YouTube's Ask (Gemini) for moments (default: setting)"
    ),
) -> None:
    """Make vertical, captioned clips from a long video."""
    from samclips.services import pipeline

    # Per-video options (saved with the source, reused by re-renders)
    options = {"language": lang, "niche": niche, "creator": creator, "gemini": gemini}

    # Background mode: just add a job; `samclips worker` will pick it up
    if queue:
        source_id, job_id = pipeline.queue_source(url, count, options)
        console.print(f"Queued source #{source_id} as job #{job_id}. Run [bold]samclips worker[/] to process.")
        return

    # Foreground mode: run the whole pipeline now and show the results
    source_id = pipeline.create_source(url, count, options)
    console.print(f"Processing source #{source_id} ...")
    clip_ids = pipeline.process_source(source_id)
    review_url = f"http://127.0.0.1:{get_settings().api_port}"
    console.print(f"[green]Done:[/] {len(clip_ids)} clips. Review them with [bold]samclips api[/] → {review_url}")
    _print_clips(source_id=source_id)


@app.command()
def style(
    source_id: int = typer.Argument(..., help="Source id"),
    niche: str = typer.Option(None, "--niche", help="Niche layer, e.g. gta"),
    creator: str = typer.Option(None, "--creator", help="Creator layer, e.g. ishowspeed"),
) -> None:
    """Set the niche/creator style of a video (then `samclips rerender` its clips)."""
    from samclips.services import pipeline

    pipeline.save_options(source_id, {k: v for k, v in {"niche": niche, "creator": creator}.items() if v})
    template = pipeline.template_for(source_id)
    console.print(f"Source #{source_id} now uses template [bold]{template.name}[/]")


@app.command()
def templates(
    niche: str = typer.Option(None, "--niche", help="Show the merged template for this niche"),
    creator: str = typer.Option(None, "--creator", help="...and this creator"),
) -> None:
    """List template layers, or print the final merged template for a niche/creator."""
    import json as _json

    from samclips.services.styles import store

    # With a niche/creator: show the merged result; otherwise list what exists
    if niche or creator:
        console.print_json(_json.dumps(store.get_template(niche, creator).model_dump()))
        return
    for kind, names in store.list_layers().items():
        console.print(f"[bold]{kind}[/]: {', '.join(names) or '(none)'}")
    console.print(f"Your layers folder: {store.user_dir()}")


@app.command()
def index(
    creator: str = typer.Option(None, "--creator", help="Learn a creator's style, e.g. ishowspeed"),
    niche: str = typer.Option(None, "--niche", help="...or a niche's style, e.g. gta"),
    channel: str = typer.Option(None, "--channel", help="The creator's YouTube handle, e.g. @IShowSpeed"),
    query: str = typer.Option(None, "--query", help="YouTube search, e.g. 'ishowspeed gta 6'"),
    days: int = typer.Option(60, help="Only Shorts uploaded in the last N days"),
    viral: int = typer.Option(15, help="How many viral Shorts to analyse"),
    normal: int = typer.Option(15, help="How many normal Shorts to compare with"),
    keep_videos: bool = typer.Option(False, help="Keep the downloaded Shorts (default: delete after)"),
) -> None:
    """Viral Indexer: learn the style + playbook of a creator or niche from real viral Shorts."""
    from samclips.services.indexer.service import run_index

    # Exactly one of --creator / --niche says what the result is saved as
    if bool(creator) == bool(niche):
        raise typer.BadParameter("Give exactly one of --creator or --niche")
    kind, name = ("creator", creator) if creator else ("niche", niche)

    summary = run_index(
        kind, name, channel=channel, query=query, days=days, viral_n=viral, normal_n=normal, keep_videos=keep_videos
    )
    console.print(
        f"[green]Indexed {summary['analysed']} Shorts[/] ({summary['viral']} viral, {summary['normal']} normal)"
    )
    console.print(f"Template layer: {summary['layer_file']}")
    console.print(f"Playbook:       {summary['playbook_file']}\n")
    console.print(summary["playbook"])


@app.command()
def retranscribe(
    source_id: int = typer.Argument(..., help="Source id"),
    lang: str = typer.Option(None, "--lang", help="Language code, e.g. hi (default: auto-detect)"),
) -> None:
    """Transcribe a video again (e.g. wrong language detected), then re-pick moments and re-render."""
    from samclips.services import pipeline

    clip_ids = pipeline.redo_transcript(source_id, lang)
    console.print(f"[green]Done:[/] {len(clip_ids)} new clips for source #{source_id}")
    _print_clips(source_id=source_id)


@app.command()
def rerender(clip_ids: list[int] = typer.Argument(..., help="One or more clip ids")) -> None:
    """Render clips again with the current code/style (no re-download, no Claude)."""
    from samclips.services import pipeline

    # Re-render each clip; one failure doesn't stop the others
    for clip_id in clip_ids:
        try:
            pipeline.rerender_clip(clip_id)
            console.print(f"[green]Clip #{clip_id} re-rendered[/]")
        except Exception as exc:
            console.print(f"[red]Clip #{clip_id} failed:[/] {exc}")


@app.command()
def facecam(
    source_id: int = typer.Argument(..., help="Source id (see `samclips clips`)"),
    detect: bool = typer.Option(False, "--detect", help="Run detection again (ignore saved results)"),
    box: str = typer.Option(None, "--set", help="Set the box manually as x,y,w,h in source pixels"),
    none: bool = typer.Option(False, "--none", help="Mark this video/channel as having no facecam"),
    preview: bool = typer.Option(True, help="Save a preview image with the box drawn on it"),
) -> None:
    """Show, detect, or manually set the facecam box of a gaming video."""
    from pathlib import Path

    from samclips.core import ffmpeg
    from samclips.core.models import Source
    from samclips.services.vision import profiles
    from samclips.services.vision.facecam import Facecam

    # Load the source's video file
    with session_scope() as s:
        src = s.get(Source, source_id)
        if src is None or not src.video_path:
            raise typer.BadParameter(f"Source #{source_id} has no downloaded video")
        video = Path(src.video_path)
    info = ffmpeg.probe(video)

    # Manual override (box or "no facecam") is saved for this video and its channel
    if box or none:
        cam = None
        if box:
            x, y, w, h = (int(v) for v in box.split(","))
            cam = Facecam(x=x, y=y, w=w, h=h, confidence=1.0, method="manual")
        profiles.set_facecam(source_id, cam, info)
    else:
        cam = profiles.get_facecam(source_id, video, info, redetect=detect)

    console.print(f"Facecam for source #{source_id}: {cam if cam else 'none'}")

    # Draw the box on a frame so it's easy to check by eye
    if preview and cam:
        out = paths.source_dir(source_id) / "facecam_preview.jpg"
        t = info.duration / 2
        ffmpeg.run_ffmpeg(
            [
                "-ss",
                f"{t:.2f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                "-vf",
                f"drawbox=x={cam.x}:y={cam.y}:w={cam.w}:h={cam.h}:color=red:t=6,scale=960:-2",
                str(out),
            ]
        )
        console.print(f"Preview: {out}")


# ----------------------------------------------------------------- live (Phase 5)

live_app = typer.Typer(help="Live recorder: watchlist, recording, chat-spike clips", no_args_is_help=True)
app.add_typer(live_app, name="live")


@live_app.command("add")
def live_add(
    url: str = typer.Argument(
        ..., help="Channel: https://www.twitch.tv/NAME, https://www.youtube.com/@NAME, kick:NAME"
    ),
    niche: str = typer.Option(None, "--niche", help="Style layer for its clips, e.g. gta"),
    creator: str = typer.Option(None, "--creator", help="Creator style layer, e.g. ishowspeed"),
    lang: str = typer.Option(None, "--lang", help="Speech language, e.g. en"),
) -> None:
    """Add a channel to the live watchlist."""
    from samclips.services.live.watcher import add_channel

    channel_id = add_channel(url, niche=niche, creator=creator, language=lang)
    console.print(f"[green]Watching[/] {url} (#{channel_id}). Start the loop with [bold]samclips live run[/].")


@live_app.command("list")
def live_list() -> None:
    """Show the watchlist and recent recording sessions."""
    from samclips.core.models import LiveChannel, LiveSession

    with session_scope() as s:
        table = Table(title="Watchlist")
        for col in ("#", "Platform", "Channel", "Status", "Style", "Enabled", "Last check"):
            table.add_column(col)
        for r in s.scalars(select(LiveChannel).order_by(LiveChannel.id)).all():
            style = " ".join(x for x in (r.niche, r.creator, r.language) if x)
            checked = clock(_local(r.last_checked), local=False) if r.last_checked else "-"
            table.add_row(str(r.id), r.platform, r.handle, r.status, style, "yes" if r.enabled else "no", checked)
        console.print(table)

        sessions = Table(title="Recent sessions")
        for col in ("#", "Channel", "Status", "Chat msgs", "Spikes", "Clips", "Started", "Folder"):
            sessions.add_column(col)
        for sess in s.scalars(select(LiveSession).order_by(LiveSession.id.desc()).limit(10)).all():
            ch = s.get(LiveChannel, sess.channel_id)
            started = _local(sess.started_at)  # shown as "11-21 1:05 PM"
            sessions.add_row(
                str(sess.id), ch.handle if ch else "?", sess.status, str(sess.chat_messages), str(sess.spikes),
                str(sess.clips_queued), f"{started:%m-%d} {clock(started, local=False)}", sess.folder,
            )  # fmt: skip
        console.print(sessions)


def _local(dt):  # noqa: ANN001, ANN202 - datetime in, datetime out
    """DB times are stored in UTC without a zone → show them in this PC's local time."""
    from datetime import UTC

    return dt.replace(tzinfo=UTC).astimezone()


@live_app.command("remove")
def live_remove(channel_id: int = typer.Argument(..., help="Watchlist id (see `samclips live list`)")) -> None:
    """Stop watching a channel (its past recordings stay)."""
    from samclips.core.models import LiveChannel

    with session_scope() as s:
        row = s.get(LiveChannel, channel_id)
        if row is None:
            raise typer.BadParameter(f"No watchlist channel #{channel_id}")
        row.enabled = False
    console.print(f"Channel #{channel_id} disabled.")


@live_app.command("check")
def live_check(url: str = typer.Argument(..., help="Channel URL")) -> None:
    """Is this channel live right now? (one request)"""
    from samclips.services.live.platforms import check_live, parse_channel

    ch = parse_channel(url)
    info = check_live(ch)
    console.print(f"{ch.platform}:{ch.handle} → " + (f"[green]LIVE[/] {info.title}" if info else "offline"))


@live_app.command("run")
def live_run(minutes: float = typer.Option(None, help="Stop after N minutes (default: run until Ctrl+C)")) -> None:
    """The live loop: check watchlist, record live streams, turn chat spikes into clips."""
    from samclips.services.live.watcher import Watcher

    watcher = Watcher()
    console.print("Live watcher running — keep [bold]samclips worker[/] running too. Ctrl+C to stop.")
    try:
        watcher.run(max_minutes=minutes)
    except KeyboardInterrupt:
        watcher.stop()


@live_app.command("to-source")
def live_to_source(session_id: int = typer.Argument(..., help="Recording session id")) -> None:
    """Process a whole finished recording like a long VOD (all moments, chat + audio tags, judge)."""
    from samclips.services.live.watcher import session_to_source

    source_id = session_to_source(session_id)
    console.print(f"Session #{session_id} → source #{source_id} queued. Run [bold]samclips worker[/].")


@app.command()
def worker(
    once: bool = typer.Option(False, help="Exit when the queue is empty (one process, every lane)"),
    lane: str = typer.Option(None, "--lane", help="Run one lane only: clipping | posting | background | all"),
) -> None:
    """
    Run the background worker (Ctrl+C to stop). By default it starts the three lanes (clipping,
    posting, background) as separate processes and restarts any that crash (core/lanes.py);
    setting worker_mode=single keeps the old one-process worker.
    """
    import os

    from samclips.core.jobs import run_worker
    from samclips.core.lanes import run_supervisor

    if once:
        run_worker(once=True)
    elif lane:
        # A lane started by the supervisor gets its pid, so it stops when the supervisor is gone
        parent = int(os.environ.get("SAMCLIPS_SUPERVISOR_PID") or 0) or None
        run_worker(lane=lane, parent=parent)
    elif get_settings().worker_mode == "single":
        run_worker()
    else:
        run_supervisor()


@app.command()
def api(
    host: str = typer.Option(None, help="Bind address (default from settings)"),
    port: int = typer.Option(None, help="Port (default from settings)"),
) -> None:
    """Start the local web UI (Review page)."""
    import uvicorn

    settings = get_settings()
    # factory=True → uvicorn calls create_app() to build the app
    uvicorn.run(
        "samclips.api.app:create_app",
        factory=True,
        host=host or settings.api_host,
        port=port or settings.api_port,
    )


@app.command()
def desktop(
    no_worker: bool = typer.Option(False, "--no-worker", help="Open only the window + API (no background worker)"),
) -> None:
    """Open SamClips as a desktop app: its own window, tray icon, worker in the background."""
    from samclips import desktop as app_window

    app_window.run(start_worker=not no_worker)


@app.command("install-desktop")
def install_desktop(
    startup: bool = typer.Option(False, "--startup", help="Also start SamClips when Windows starts"),
    remove: bool = typer.Option(False, "--remove", help="Remove the shortcuts again"),
) -> None:
    """Make Start Menu + Desktop shortcuts for the SamClips desktop app (optionally start with Windows)."""
    from samclips import desktop as app_window

    links = app_window.uninstall() if remove else app_window.install(startup=startup)
    for link in links:
        console.print(f"[green]{'Removed' if remove else 'Made'}[/] {link}")


@app.command("autostart")
def autostart(
    action: str = typer.Argument("status", help="on | off | status"),
) -> None:
    """Start SamClips (the desktop app + worker lanes) when you log in to Windows (PLAN A1)."""
    import os
    import sys
    from pathlib import Path

    startup = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    link = startup / "SamClips.cmd"
    if action == "status":
        console.print(f"Autostart is {'[green]ON[/]' if link.exists() else 'off'} ({link})")
        return
    if action == "off":
        link.unlink(missing_ok=True)
        console.print("Autostart [yellow]off[/] — SamClips no longer starts with Windows.")
        return
    if action != "on":
        raise typer.BadParameter("use on, off or status")
    # pythonw = no console window; the app starts the worker lanes itself (crashed lanes are restarted)
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
    startup.mkdir(parents=True, exist_ok=True)
    link.write_text(
        f'@echo off\r\ncd /d "{Path.cwd()}"\r\nstart "" "{windowless}" -m samclips desktop\r\n', encoding="utf-8"
    )
    console.print(f"Autostart [green]on[/] — SamClips opens in the tray when you log in ({link}).")


@app.command("reset")
def reset_all(
    yes: bool = typer.Option(False, "--yes", help="Really delete (without it: only show what would go)"),
) -> None:
    """Start over: delete clips, videos, campaigns, creators, posts, jobs and their files (keeps logins + settings)."""
    from samclips.services import reset as resetter

    info = resetter.plan()
    for table, n in info["rows"].items():
        console.print(f"  {table:16} {n} rows")
    for folder, size in {**info["folders"], **info["files"]}.items():
        console.print(f"  {folder:16} {size / 1e9:.2f} GB")
    if not yes:
        console.print("[yellow]Nothing deleted.[/] Close SamClips (tray -> Quit), then run `samclips reset --yes`.")
        return
    try:
        done = resetter.reset()
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from exc
    console.print(f"[green]Reset done[/] — {done['freed_gb']} GB freed. Database backup: {done['backup']}")


@app.command(name="clips")
def list_clips(source: int = typer.Option(None, help="Only clips from this source id")) -> None:
    """List clips with their status."""
    _print_clips(source_id=source)


def _print_clips(source_id: int | None = None) -> None:
    """Print a table of clips (optionally only for one source)."""
    from samclips.core.models import Clip, Moment

    with session_scope() as s:
        # Join clips with their moments so we can show hook/score
        query = select(Clip, Moment).join(Moment, Clip.moment_id == Moment.id).order_by(Clip.id.desc())
        if source_id is not None:
            query = query.where(Moment.source_id == source_id)
        rows = s.execute(query.limit(50)).all()

        table = Table(title="Clips")
        for col in ("Clip", "Source", "Status", "Length", "Score", "Hook", "File"):
            table.add_column(col)
        for c, m in rows:
            table.add_row(
                str(c.id),
                str(m.source_id),
                c.status,
                f"{c.duration_sec or 0:.0f}s",
                f"{m.score:.0f}",
                (m.hook or "")[:40],
                c.file_path or (c.error or "")[:40],
            )
        console.print(table)


# ---------------------------------------------------------------- bot browsers (PLAN 4.2)

browser_app = typer.Typer(help="Bot browsers: one separate Brave per account", no_args_is_help=True)
app.add_typer(browser_app, name="browser")

# Where each bot browser opens for its first login
_LOGIN_URLS = {"ask": "https://accounts.google.com/ServiceLogin?continue=https://www.youtube.com/"}


@browser_app.command("login")
def browser_login(
    name: str = typer.Argument(..., help="Bot browser name, e.g. ask"),
    url: str = typer.Option(None, "--url", help="Page to open (default: the right login page for that name)"),
) -> None:
    """Open a bot browser so you can log in once by hand (close the window when done)."""
    from samclips.services.browser.session import login

    target = url or _LOGIN_URLS.get(name, "https://www.google.com/")
    console.print(f"Opening bot browser [bold]{name}[/] ({paths.browser_dir(name)}). Log in, then close the window.")
    login(name, target)
    console.print(f"[green]Saved.[/] Bot browser '{name}' keeps this login.")


@app.command()
def ask(
    url: str = typer.Argument(..., help="A YouTube video link"),
    minutes: float = typer.Option(60, "--minutes", help="Video length (used to check Gemini's timestamps)"),
) -> None:
    """Test YouTube's Ask (Gemini) on one video: print the moments it suggests."""
    from samclips.services.browser import youtube_ask

    picks = youtube_ask.ask_moments(url, minutes * 60)
    table = Table(title=f"Gemini picks ({len(picks)})")
    for col in ("#", "Start", "End", "Hook", "Reason"):
        table.add_column(col)
    for i, p in enumerate(picks, 1):
        table.add_row(str(i), _mmss(p.start), _mmss(p.end), p.hook, p.reason[:80])
    console.print(table)


def _mmss(sec: float) -> str:
    """Seconds → H:MM:SS."""
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


# ---------------------------------------------------------------- Telegram (PLAN 7b)

telegram_app = typer.Typer(help="Telegram alerts", no_args_is_help=True)
app.add_typer(telegram_app, name="telegram")


@telegram_app.command("setup")
def telegram_setup(token: str = typer.Option(None, "--token", help="Bot token from @BotFather")) -> None:
    """Connect your Telegram: saves the bot token + your chat id to .env."""
    from samclips.config import get_settings
    from samclips.services.notify import messages, telegram

    token = token or get_settings().telegram_bot_token or typer.prompt("Bot token from @BotFather", hide_input=True)
    telegram.save_to_env("SAMCLIPS_TELEGRAM_BOT_TOKEN", token)
    console.print("Now send any message (e.g. 'hi') to your bot in Telegram…")
    import time

    for _ in range(60):  # wait up to 2 minutes for that message
        chat_id = telegram.find_chat_id(token)
        if chat_id:
            telegram.save_to_env("SAMCLIPS_TELEGRAM_CHAT_ID", chat_id)
            telegram.notify(messages.connected())
            console.print(f"[green]Connected[/] (chat id {chat_id}). A test message was sent.")
            return
        time.sleep(2)
    console.print("[red]No message seen.[/] Send your bot a message and run this again.")


@telegram_app.command("bot")
def telegram_bot() -> None:
    """Handle Telegram review buttons (normally runs inside `samclips api`; use this if the API is off)."""
    from samclips.services.notify.review_bot import run_bot

    run_bot()


@telegram_app.command("preview")
def telegram_preview(clip_id: int = typer.Argument(..., help="Clip number")) -> None:
    """Send one clip's preview with buttons to Telegram (e.g. to test)."""
    from samclips.services.notify.review_bot import send_preview

    send_preview(clip_id)
    console.print("[green]Sent.[/]")


@telegram_app.command("test")
def telegram_test(text: str = typer.Argument("SamClips test alert ✅")) -> None:
    """Send a test alert."""
    from samclips.services.notify import messages, telegram

    ok = telegram.notify(messages.test(text))
    console.print("[green]Sent.[/]" if ok else "[red]Not sent[/] — run `samclips telegram setup` first.")


@app.command("check-sync")
def check_sync(clip_ids: list[int] = typer.Argument(..., help="Clip numbers, e.g. 40 41 47")) -> None:
    """Measure how closely each clip's captions match the voice (target: 95 % within 0.1 s)."""
    from samclips.services.render.sync_check import check_clip

    table = Table(title="Caption ↔ voice sync")
    for col in ("Clip", "Words", "Median off", "95% within", "≤0.1 s", "Worst (time, offset)"):
        table.add_column(col)
    for cid in clip_ids:
        r = check_clip(paths.clip_dir(cid))
        if "error" in r:
            table.add_row(str(cid), str(r["groups"]), "-", "-", "-", r["error"])
            continue
        table.add_row(
            str(cid), str(r["groups"]), f"{r['median']:.2f}s", f"{r['p95']:.2f}s", f"{r['within_0_1s']:.0f}%",
            ", ".join(f"{t}s:{o:+.2f}" for t, o in r["worst"][:3]),
        )  # fmt: skip
    console.print(table)


# ---------------------------------------------------------------- Campaign Scout (PLAN Phase 4)

scout_app = typer.Typer(help="Campaign Scout: find + rank clipping campaigns", no_args_is_help=True)
app.add_typer(scout_app, name="scout")


@scout_app.command("run")
def scout_run(site: str = typer.Option(None, "--site", help="Only this site, e.g. contentrewards")) -> None:
    """Scan the clipping sites now (uses the logged-in `hub` bot browser; read only)."""
    from samclips.services.scout import service
    from samclips.services.scout.sites import BY_KEY, SITES

    report = service.scan([BY_KEY[site]] if site else SITES)
    for key, line in report["sites"].items():
        console.print(f"  {key}: {line}")
    console.print(f"[green]{report['new']} new campaigns, {report['alerted']} Telegram alerts.[/]")


@scout_app.command("list")
def scout_list(
    n: int = typer.Option(20, "-n", help="How many"),
    site: str = typer.Option(None, "--site", help="Only this site"),
) -> None:
    """Best campaigns for us right now (gambling hidden)."""
    from samclips.services.scout import service

    table = Table(title="Best campaigns")
    for col in ("Score", "Site", "Campaign", "Pay", "Left", "Kind"):
        table.add_column(col)
    for c in service.top(n, site):
        if c.pay_model == "pool" and c.pool_usd:
            pay = f"${c.pool_usd:,.0f} pool"
        else:
            pay = f"${c.rate_per_1k:g}/1K" if c.rate_per_1k else "-"
        left = f"${max(0, c.budget_usd - (c.spent_usd or 0)):,.0f}" if c.budget_usd else "-"
        status = "" if c.status == "open" else f" [{c.status}]"
        table.add_row(f"{c.score:.0f}", c.site, f"{c.title[:60]}{status}", pay, left, c.kind)
    console.print(table)


# ---------------------------------------------------------------- Creators (PLAN Phase 3b)

creators_app = typer.Typer(help="Creators: group videos, clips and campaigns per streamer", no_args_is_help=True)
app.add_typer(creators_app, name="creators")


@creators_app.command("sync")
def creators_sync() -> None:
    """Create creators from live channels / styles / strong campaigns and link everything to them."""
    from samclips.services import creators

    console.print(creators.sync())


@creators_app.command("add")
def creators_add(
    name: str = typer.Argument(..., help='e.g. "Kai Cenat"'),
    alias: list[str] = typer.Option(None, "--alias", help="Other spellings, e.g. --alias kaicenat"),
    niche: str = typer.Option(None, "--niche"),
) -> None:
    """Add a creator (or extra aliases to one), then re-link videos and campaigns."""
    from samclips.core.models import Creator
    from samclips.services import creators

    slug = creators.ensure(name, niche)
    if alias:
        with session_scope() as s:
            row = s.scalars(select(Creator).where(Creator.slug == slug)).one()
            row.aliases = sorted({*row.aliases, *(a.lower() for a in alias)})
    console.print(f"[green]{slug}[/] — {creators.sync()}")


@scout_app.command("rules")
def scout_rules(campaign_id: int = typer.Argument(..., help="Campaign number (see `samclips scout list`)")) -> None:
    """Read a campaign's rules now (page + linked rules doc) and send the checklist to Telegram."""
    from samclips.services.scout import brief

    console.print_json(data=brief.read_brief(campaign_id))


@scout_app.command("join")
def scout_join(campaign_id: int = typer.Argument(..., help="Campaign number")) -> None:
    """Join a campaign on its site (clicks Join in the hub browser), then read its rules."""
    from samclips.services.scout import brief

    brief.join(campaign_id)
    console.print(f"[green]Joined campaign #{campaign_id}.[/]")


# ---------------------------------------------------------------- Channels + accounts (PLAN Phase 6a)

channel_app = typer.Typer(help="Channels (our social accounts) for posting", no_args_is_help=True)
app.add_typer(channel_app, name="channel")


@channel_app.command("add")
def channel_add(
    name: str = typer.Argument(..., help='e.g. "GTA 6 Moments"'),
    niche: str = typer.Option("gta", "--niche"),
    per_day: int = typer.Option(4, "--per-day", help="Posts per account per day"),
    audience: str = typer.Option("tier1", "--audience", help="When to post: tier1 | us | uk | au | local"),
) -> None:
    """Create a channel (its bot browser folder is browser/<slug>)."""
    from samclips.core.models import Channel
    from samclips.services.creators import slugify

    slug = slugify(name)
    with session_scope() as s:
        s.add(Channel(slug=slug, name=name, niche=niche, posts_per_day=per_day, audience=audience))
    console.print(f"[green]Channel {name}[/] ({slug}). Next: `samclips channel account {slug} tiktok @handle`, "
                  f"then `samclips browser login {slug}`.")  # fmt: skip


@channel_app.command("account")
def channel_account(
    channel: str = typer.Argument(..., help="Channel slug"),
    platform: str = typer.Argument(..., help="tiktok | youtube | instagram | x"),
    handle: str = typer.Argument(..., help="@handle"),
) -> None:
    """Add a social account to a channel."""
    from samclips.core.models import Account, Channel

    if platform not in ("tiktok", "youtube", "instagram", "x"):
        raise typer.BadParameter("platform must be tiktok, youtube, instagram or x")
    with session_scope() as s:
        ch = s.scalars(select(Channel).where(Channel.slug == channel)).first()
        if ch is None:
            raise typer.BadParameter(f"No channel {channel!r} (see `samclips channel list`)")
        s.add(Account(channel_id=ch.id, platform=platform, handle=handle))
    console.print(f"[green]{platform} {handle}[/] added to {channel}.")


@channel_app.command("audience")
def channel_audience(
    channel: str = typer.Argument(..., help="Channel slug"),
    audience: str = typer.Argument(..., help="tier1 | us | uk | au | local"),
) -> None:
    """Choose who a channel posts for (posting windows in that audience's time zones)."""
    from samclips.core.models import Channel
    from samclips.services.posting.audiences import PRESETS

    if audience not in PRESETS:
        raise typer.BadParameter(f"audience must be one of {', '.join(PRESETS)}")
    with session_scope() as s:
        ch = s.scalars(select(Channel).where(Channel.slug == channel)).first()
        if ch is None:
            raise typer.BadParameter(f"No channel {channel!r}")
        ch.audience = audience
    console.print(f"[green]{channel}[/] now posts for: {PRESETS[audience]['label']}")


@channel_app.command("list")
def channel_list() -> None:
    """Channels and their accounts."""
    from samclips.core.models import Account, Channel
    from samclips.services.posting.audiences import PRESETS

    table = Table(title="Channels")
    for col in ("Channel", "Niche", "Per day", "Posts for", "Accounts"):
        table.add_column(col)
    with session_scope() as s:
        for ch in s.scalars(select(Channel)).all():
            accs = s.scalars(select(Account).where(Account.channel_id == ch.id)).all()
            table.add_row(
                f"{ch.name} ({ch.slug})", ch.niche or "-", str(ch.posts_per_day),
                PRESETS.get(ch.audience or "tier1", PRESETS["tier1"])["label"],
                ", ".join(f"{a.platform} {a.handle} [{a.status}]" for a in accs) or "-",
            )  # fmt: skip
    console.print(table)


@app.command("av-shift")
def av_shift(
    source_id: int = typer.Argument(..., help="Source (video) number whose picture lags its sound"),
    seconds: float = typer.Option(2.0, "--seconds", help="How many seconds the picture is late (YouTube: 2.0)"),
) -> None:
    """Repair a recording whose voice comes before the picture (old YouTube lives), then re-render its clips."""
    from samclips.core.models import Clip, Moment, Source
    from samclips.services import pipeline
    from samclips.services.vision import av_sync

    with session_scope() as s:
        video = Path(s.get(Source, source_id).video_path)
        clip_ids = [c for c in s.scalars(
            select(Clip.id).join(Moment, Clip.moment_id == Moment.id).where(Moment.source_id == source_id)
        ).all()]  # fmt: skip
    backup = video.with_name(video.stem + "_before_avfix" + video.suffix)
    if not backup.exists():
        shutil.copy2(video, backup)
    av_sync.shift_picture(backup, video, seconds)
    console.print(f"[green]Picture moved {seconds:g} s earlier[/] (original kept: {backup.name})")
    for cid in clip_ids:
        pipeline.rerender_clip(cid)
        console.print(f"  clip #{cid} re-rendered")


@scout_app.command("clip")
def scout_clip(
    campaign_id: int = typer.Argument(..., help="Campaign number (its rules must be read first)"),
    videos: int = typer.Option(2, "--videos", help="How many of the newest footage videos to clip"),
) -> None:
    """Make clips for a campaign: newest footage from its rules' links, clipped to its rules."""
    from samclips.services.scout import campaign_clips

    for sid in campaign_clips.start(campaign_id, videos=videos):
        console.print(f"[green]Queued video #{sid}[/] for campaign #{campaign_id} (run `samclips worker`).")


@live_app.command("discover")
def live_discover(query: str = typer.Option("gta 6", "--query", help="What to search live streams for")) -> None:
    """Who's live right now (YouTube), campaign creators first."""
    from samclips.services.live import discover

    table = Table(title=f"Live now: {query}")
    for col in ("Channel", "Viewers", "Creator", "Campaigns", "Recording?", "Title"):
        table.add_column(col)
    for st in discover.find(query):
        table.add_row(
            st.channel, f"{st.viewers:,}", st.creator_name or "-", str(st.campaigns or "-"),
            "yes" if st.watching else "-", st.title[:50],
        )  # fmt: skip
    console.print(table)


@live_app.command("replay")
def live_replay(
    session: int = typer.Argument(..., help="Recording session number (see `samclips live list`)"),
    chat_ratio: float = typer.Option(None, "--chat-ratio", help="Try another chat threshold (default 3.0)"),
    audio_density: float = typer.Option(None, "--audio-density", help="Try another audio threshold (default 0.6)"),
) -> None:
    """Test the live detectors on a saved recording vs Claude's full-video picks (`live to-source` first)."""
    from samclips.services.live.replay import replay

    r = replay(session, chat_ratio=chat_ratio, audio_density=audio_density)
    console.print(f"Recording #{r['session']}: {r['minutes']} min, {r['chat_messages']:,} chat messages, "
                  f"{r['reference_good_moments']} good reference moments")  # fmt: skip
    table = Table(title="Detectors vs Claude's full-video picks")
    for col in ("Detector", "Cuts", "Per hour", "Good moments caught", "Cuts with a good moment"):
        table.add_column(col)
    for name in ("chat", "audio", "chat_or_audio"):
        st = r[name]
        table.add_row(name.replace("_", " "), str(st["cuts"]), str(st["per_hour"]), st["caught"], st["hit_rate"])
    console.print(table)


# ---------------------------------------------------------------- Posting (PLAN Phase 6d–f)

post_app = typer.Typer(help="Post clips to our accounts (dry run by default)", no_args_is_help=True)
app.add_typer(post_app, name="post")


@post_app.command("test")
def post_test(
    clip_id: int = typer.Argument(..., help="Clip to try (any clip with a video file)"),
    platform: str = typer.Option("instagram", "--platform", help="instagram | youtube | tiktok"),
    channel: str = typer.Option(None, "--channel", help="Channel slug (default: the first channel)"),
    real: bool = typer.Option(False, "--real", help="Actually publish (default: dry run, stop before Share)"),
) -> None:
    """Try posting one clip now, outside the schedule (dry run unless --real)."""
    from samclips.core.models import Account, Channel, Clip, Moment
    from samclips.services.posting import instagram, tiktok, youtube
    from samclips.services.posting.instagram import DryRun

    with session_scope() as s:
        ch = (
            s.scalars(select(Channel).where(Channel.slug == channel)).first()
            if channel
            else s.scalars(select(Channel)).first()
        )
        acc = s.scalars(select(Account).where(Account.channel_id == ch.id, Account.platform == platform)).first()
        clip = s.get(Clip, clip_id)
        m = s.get(Moment, clip.moment_id)
        video, handle, slug = Path(clip.file_path), acc.handle, ch.slug
        tags = " ".join(f"#{h.lstrip('#')}" for h in (m.hashtags or []))
        caption, title, hashtags = f"{m.caption}\n\n{tags}".strip(), m.title or m.hook, list(m.hashtags or [])
    try:
        if platform == "instagram":
            url = instagram.post_reel(slug, handle, video, caption, dry_run=not real)
        elif platform == "tiktok":
            url = tiktok.post_video(slug, handle, video, caption, dry_run=not real)
        else:
            url = youtube.upload(slug, video, title, caption, hashtags, dry_run=not real)
        console.print(f"[green]Posted:[/] {url}")
    except DryRun as d:
        console.print(f"[yellow]Dry run OK[/] — stopped before publishing. Screenshot: {d.screenshot}")


youtube_app = typer.Typer(help="YouTube upload API connection", no_args_is_help=True)
app.add_typer(youtube_app, name="youtube")


@youtube_app.command("connect")
def youtube_connect(channel: str = typer.Argument(..., help="Channel slug, e.g. clipped-in-vice")) -> None:
    """One-time Google sign-in so SamClips can upload Shorts through the official API."""
    from samclips.services.posting import youtube

    console.print(f"[green]Connected[/] to YouTube channel: {youtube.connect(channel)}")


@creators_app.command("pictures")
def creators_pictures(refresh: bool = typer.Option(False, "--refresh", help="Fetch again even if cached")) -> None:
    """Fetch creators' profile pictures (YouTube avatar, else their campaign's picture)."""
    from samclips.services import avatars

    console.print(f"[green]{avatars.sync(refresh=refresh)} picture(s) saved[/] in {avatars.folder()}")


# ---------------------------------------------------------------- tracker + earnings (PLAN 6h)

track_app = typer.Typer(help="Tracker: views of our posts, daily summary", no_args_is_help=True)
app.add_typer(track_app, name="track")


@track_app.command("run")
def track_run(post: int = typer.Option(None, "--post", help="Only this post id (default: every due post)")) -> None:
    """Read posts' views now (normally the worker does this on a schedule)."""
    from samclips.services.tracker import service

    if post:
        ok = service.track_post(post)
        console.print("[green]Updated[/]" if ok else "[red]Couldn't read it[/] (see the post's stats error)")
    else:
        console.print(f"[green]{service.track_due()} post(s) updated[/]")


@track_app.command("show")
def track_show() -> None:
    """Table of posted clips with their latest numbers."""
    from samclips.core.models import Post

    table = Table("Post", "Platform", "Views", "Likes", "Read at", "Link")
    with session_scope() as s:
        for p in s.scalars(select(Post).where(Post.status == "posted").order_by(Post.posted_at.desc())).all():
            table.add_row(
                str(p.id), p.platform, f"{p.views:,}" if p.views is not None else "—",
                f"{p.likes:,}" if p.likes is not None else "—", str(_local(p.stats_at)) if p.stats_at else "—",
                p.post_url or "",
            )  # fmt: skip
    console.print(table)


@track_app.command("summary")
def track_summary(send: bool = typer.Option(False, "--send", help="Also send it to Telegram")) -> None:
    """Print (or send) the daily summary now."""
    import re

    from samclips.services.notify.telegram import notify
    from samclips.services.tracker import summary

    text = summary.build_text(summary.day_numbers(), title="Summary so far")
    console.print(re.sub(r"<[^>]+>", "", text))  # Telegram HTML → plain text for the terminal
    if send:
        console.print("[green]Sent[/]" if notify(text) else "[yellow]Not sent[/] (Telegram not set up?)")


earnings_app = typer.Typer(help="Earnings: estimated (views × rate) and paid", no_args_is_help=True)
app.add_typer(earnings_app, name="earnings")


@earnings_app.command("show")
def earnings_show() -> None:
    """Estimated + paid earnings per campaign."""
    from samclips.services.tracker import earnings

    sm = earnings.summary()
    table = Table("Campaign", "Site", "Posts", "Views", "Estimated")
    for c in sm.campaigns:
        est = "pool" if c.pay_model == "pool" else f"${c.estimated_usd:,.2f}"
        table.add_row(c.title[:50], c.site, str(c.posts), f"{c.views:,}", est)
    console.print(table)
    console.print(f"Estimated total [bold]${sm.estimated_usd:,.2f}[/] · paid [bold]${sm.paid_usd:,.2f}[/]")


@earnings_app.command("add")
def earnings_add(
    site: str = typer.Argument(..., help="contentrewards | vyro | promotefun | clipster | clipstake"),
    amount: float = typer.Argument(..., help="Amount received in USD"),
    note: str = typer.Option("", "--note", help="e.g. 'Kai Cenat pool payout'"),
    campaign: int = typer.Option(None, "--campaign", help="Campaign number, if it was for one"),
) -> None:
    """Record money a clipping site paid you."""
    from samclips.services.tracker import earnings

    pid = earnings.add_payout(site, amount, note, campaign)
    console.print(f"[green]Payout #{pid} saved[/]: ${amount:,.2f} from {site}")


# ---------------------------------------------------------------- self-healing browser scripts

heal_app = typer.Typer(help="Self-healing browser scripts: repaired selectors", no_args_is_help=True)
app.add_typer(heal_app, name="heal")


@heal_app.command("list")
def heal_list() -> None:
    """Selectors Claude repaired after a site changed (trial = not proven by a dry run yet)."""
    from samclips.services.browser import healing

    table = Table("Script", "Element", "Status", "Selector", "Found")
    for script, keys in healing.all_fixes().items():
        for key, fix in keys.items():
            table.add_row(
                script, key, fix.get("status", ""), " | ".join(fix.get("selectors", [])), fix.get("found_at", "")
            )
    console.print(table)


@heal_app.command("clear")
def heal_clear(script: str = typer.Argument(..., help="Script name, e.g. instagram / tiktok / youtube_studio")) -> None:
    """Forget the repairs of one script (the code's own selectors are used again)."""
    from samclips.services.browser import healing

    removed = healing.clear(script)
    console.print(f"[green]{removed} repair(s) removed[/] for {script}")


# ---------------------------------------------------------------- pause / resume (also Telegram /pause)


@app.command()
def pause() -> None:
    """Pause: the worker takes no jobs, nothing is posted / scanned, no new recordings."""
    from samclips.core import control

    control.pause("terminal")
    console.print("[yellow]Paused[/] — `samclips resume` to start again")


@app.command()
def resume() -> None:
    """Undo `samclips pause`."""
    from samclips.core import control

    control.resume()
    console.print("[green]Resumed[/]")
