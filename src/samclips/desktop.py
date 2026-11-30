"""
desktop.py — SamClips as a desktop app (PLAN "Studio — manual editor", last step).

    samclips desktop            open SamClips in its own window (like YIZERGE: a WebView2 window)
    samclips install-desktop    Start Menu + Desktop shortcuts (and, with --startup, start with Windows)

What `samclips desktop` does:
    1. starts the API (dashboard + Studio) inside this process — unless one is already running,
       then the window simply opens on that one
    2. starts the background worker (clips, posting, scans) as a hidden process — unless its
       heartbeat shows it is already running
    3. opens the dashboard in a native window (Microsoft Edge WebView2, built into Windows 10/11)
    4. puts an icon in the tray: Open SamClips / Pause–Resume / Start with Windows / Quit. Closing
       the window hides it (the worker keeps going) unless "Keep running when closed" is off;
       "Quit" stops what this app started.

Only one copy runs: opening SamClips again just brings the open window to the front.
The window size follows Windows display scaling (setting app_zoom, Settings → Desktop app).
"""

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from samclips import paths
from samclips.config import get_settings

log = logging.getLogger(__name__)

APP_NAME = "SamClips"
# Name of the Windows mutex that marks "a SamClips window is already open" (one per user session)
_MUTEX_NAME = "Local\\SamClipsDesktop"
# Zoom limits (WebView2 zoom factor) — auto never goes below / above these
_ZOOM_MIN, _ZOOM_MAX = 0.6, 1.5
# Kept for the life of the process: while this handle exists, other launches see "already open"
_mutex_handle = None


# --------------------------------------------------------------------------- icon


def icon_path() -> Path:
    """The app icon (.ico), drawn once: an orange rounded square with a white "S"."""
    target = paths.data_dir() / "assets" / "samclips.ico"
    if target.is_file():
        return target
    from PIL import Image, ImageDraw, ImageFont

    target.parent.mkdir(parents=True, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((8, 8, size - 8, size - 8), radius=60, fill=(255, 106, 26, 255))
    try:
        font = ImageFont.truetype("segoeuib.ttf", 170)
    except OSError:
        font = ImageFont.load_default(170)
    w = draw.textlength("S", font=font)
    draw.text(((size - w) / 2, 22), "S", font=font, fill=(255, 255, 255, 255))
    img.save(target, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return target


# --------------------------------------------------------------------------- the pieces it starts


def _url() -> str:
    """The dashboard address."""
    s = get_settings()
    return f"http://{s.api_host}:{s.api_port}"


def _api_running() -> bool:
    """Is a SamClips API already answering on the configured port?"""
    try:
        return httpx.get(_url() + "/api/overview", timeout=1.5).status_code == 200
    except httpx.HTTPError:
        return False


def _start_api() -> threading.Thread:
    """Run the API (uvicorn) in a background thread of this process."""
    import uvicorn

    s = get_settings()
    config = uvicorn.Config(
        "samclips.api.app:create_app", factory=True, host=s.api_host, port=s.api_port, log_level="warning"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="samclips-api")
    thread.start()
    # Wait until it answers (the first start downloads nothing, but creates folders + tables)
    for _ in range(60):
        if _api_running():
            break
        time.sleep(0.5)
    return thread


def _no_window() -> int:
    """Windows: start child processes without a console window."""
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _start_worker() -> subprocess.Popen | None:
    """Start the background worker as a hidden process (None = one is already running)."""
    from samclips.core import control
    from samclips.services.reset import _worker_process

    # A heartbeat stays "fresh" for minutes after a worker died → also look for a real worker process
    if control.alive("worker") and _worker_process():
        return None
    log_file = (paths.logs_dir() / "desktop-worker.log").open("a", encoding="utf-8")
    return subprocess.Popen(
        [sys.executable, "-m", "samclips", "worker"],
        stdout=log_file, stderr=subprocess.STDOUT, creationflags=_no_window(),
    )  # fmt: skip


# --------------------------------------------------------------------------- one copy only


def _show_request() -> Path:
    """File a second launch touches to ask the open copy to show its window."""
    return paths.data_dir() / "desktop" / "show.request"


def _already_open() -> bool:
    """True when another SamClips window is open (else this process becomes "the" open one)."""
    global _mutex_handle
    if sys.platform != "win32":
        return False
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return True
    _mutex_handle = handle
    return False


def _ask_open_copy_to_show() -> None:
    """Second launch: leave a note the open copy picks up within a second (it then shows its window)."""
    note = _show_request()
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(str(time.time()), encoding="utf-8")


# --------------------------------------------------------------------------- size (zoom)


def zoom_for(setting: float, device_ratio: float) -> float:
    """The zoom to use: the setting, or (0 = auto) 1 / Windows scaling, so 125 % scaling → 0.8."""
    if setting and setting > 0:
        return max(_ZOOM_MIN, min(_ZOOM_MAX, float(setting)))
    ratio = device_ratio if device_ratio and device_ratio > 0 else 1.0
    return round(max(_ZOOM_MIN, min(1.0, 1.0 / ratio)), 2)


def _set_zoom(window, factor: float) -> bool:  # noqa: ANN001
    """Set the WebView2 zoom factor on the window's UI thread (False when the window isn't ready)."""
    form = getattr(window, "native", None)
    view = getattr(form, "webview", None)
    if form is None or view is None:
        return False
    from System import Func, Type  # pythonnet — present whenever the WinForms window is

    def apply() -> None:
        view.ZoomFactor = factor

    form.Invoke(Func[Type](apply))
    return True


def _device_ratio(window) -> float:  # noqa: ANN001
    """Windows display scaling as the page sees it (1.25 at 125 %), read before any zoom is applied."""
    try:
        return float(window.evaluate_js("window.devicePixelRatio") or 1.0)
    except Exception:  # noqa: BLE001 — page not ready / closed: assume no scaling
        return 1.0


def _watch(window, quitting: threading.Event) -> None:  # noqa: ANN001
    """Background loop: keep the zoom in step with the setting and answer "show" requests."""
    ratio = _device_ratio(window)
    applied = None
    note = _show_request()
    while not quitting.is_set():
        want = zoom_for(get_settings().app_zoom, ratio)
        if want != applied:
            try:
                if _set_zoom(window, want):
                    applied = want
            except Exception:  # noqa: BLE001 — never let the size crash the app
                log.exception("could not set the window zoom")
                applied = want
        if note.exists():
            note.unlink(missing_ok=True)
            window.show()
            window.restore()
        quitting.wait(1.0)


# --------------------------------------------------------------------------- start with Windows


def _startup_dir() -> Path:
    """The user's Startup folder (things in it run when they log in to Windows)."""
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _startup_entries() -> list[Path]:
    """Every Startup entry SamClips makes (.cmd now; .lnk from older installs)."""
    return [_startup_dir() / f"{APP_NAME}.cmd", _startup_dir() / f"{APP_NAME}.lnk"]


def autostart_enabled() -> bool:
    """Does SamClips start when Windows starts?"""
    return any(p.exists() for p in _startup_entries())


def set_autostart(on: bool) -> Path:
    """Turn "start with Windows" on (opens in the tray, no window) or off; returns the entry path."""
    entry = _startup_entries()[0]
    for old in _startup_entries():
        old.unlink(missing_ok=True)
    if on:
        from samclips.config import PROJECT_ROOT

        exe = Path(sys.executable)
        # pythonw = no console window; the app starts the worker lanes itself
        windowless = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(
            f'@echo off\r\ncd /d "{PROJECT_ROOT}"\r\nstart "" "{windowless}" -m samclips desktop --tray\r\n',
            encoding="utf-8",
        )
    return entry


# --------------------------------------------------------------------------- the window + tray


def run(start_worker: bool = True, tray_only: bool = False) -> None:
    """Open SamClips as a desktop app (blocks until "Quit").

    start_worker=False = window + API only; tray_only=True = start hidden in the tray (used when
    Windows starts it). A second launch only brings the open window to the front.
    """
    import webview

    paths.ensure_dirs()
    if _already_open():
        if not tray_only:
            _ask_open_copy_to_show()
        return
    _show_request().unlink(missing_ok=True)  # an old note must not pop the window up
    if not _api_running():
        _start_api()
    worker = _start_worker() if start_worker else None

    # Maximized: fits any screen (the old fixed 1500×920 was taller than a 125 %-scaled laptop screen)
    window = webview.create_window(
        APP_NAME, _url() + "/", width=1280, height=780, min_size=(900, 600), background_color="#0B0B10",
        maximized=True, hidden=tray_only,
    )  # fmt: skip
    quitting = threading.Event()

    def on_closing() -> bool:
        """Closing hides the window to the tray (work goes on) unless quitting or close_to_tray is off."""
        if quitting.is_set() or not get_settings().close_to_tray:
            quitting.set()
            return True
        window.hide()
        return False

    def on_loaded() -> None:
        """Page ready: start the size + "show" watcher (once)."""
        if not watcher_started.is_set():
            watcher_started.set()
            threading.Thread(target=_watch, args=(window, quitting), daemon=True, name="samclips-watch").start()

    watcher_started = threading.Event()
    window.events.closing += on_closing
    window.events.loaded += on_loaded
    tray = _tray(window, quitting, worker)
    if tray is not None:
        tray.run_detached()
    # webview.start() must run on the main thread; it returns when the window is really closed
    webview.start(private_mode=False, storage_path=str(paths.data_dir() / "desktop"))
    quitting.set()
    if tray is not None:
        tray.stop()
    if worker is not None and worker.poll() is None:
        worker.terminate()


def _tray(window, quitting: threading.Event, worker: subprocess.Popen | None):  # noqa: ANN001, ANN202
    """Tray icon with Open / Pause–Resume / Quit (None when the tray isn't available)."""
    try:
        import pystray
        from PIL import Image
    except ImportError:
        return None
    from samclips.core import control

    def open_window(_icon=None, _item=None) -> None:  # noqa: ANN001
        window.show()
        window.restore()

    def toggle_pause(_icon=None, _item=None) -> None:  # noqa: ANN001
        if control.is_paused():
            control.resume()
        else:
            control.pause("desktop tray")

    def quit_app(icon, _item=None) -> None:  # noqa: ANN001
        quitting.set()
        icon.stop()
        window.destroy()

    def toggle_autostart(_icon=None, _item=None) -> None:  # noqa: ANN001
        set_autostart(not autostart_enabled())

    menu = pystray.Menu(
        pystray.MenuItem("Open SamClips", open_window, default=True),
        pystray.MenuItem(lambda _i: "Resume work" if control.is_paused() else "Pause work", toggle_pause),
        pystray.MenuItem("Start with Windows", toggle_autostart, checked=lambda _i: autostart_enabled()),
        pystray.MenuItem("Quit", quit_app),
    )
    return pystray.Icon(APP_NAME, Image.open(icon_path()), APP_NAME, menu)


# --------------------------------------------------------------------------- shortcuts (install)


def _shortcut(target: Path, link: Path, args: str, workdir: Path, icon: Path) -> None:
    """Create a Windows .lnk shortcut (via PowerShell's WScript.Shell — no extra package)."""
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:SC_LINK);"
        "$s.TargetPath = $env:SC_TARGET; $s.Arguments = $env:SC_ARGS;"
        "$s.WorkingDirectory = $env:SC_WORKDIR; $s.IconLocation = $env:SC_ICON;"
        "$s.Description = 'SamClips — clipping studio'; $s.Save()"
    )
    env = {**os.environ, "SC_LINK": str(link), "SC_TARGET": str(target), "SC_ARGS": args,
           "SC_WORKDIR": str(workdir), "SC_ICON": str(icon)}  # fmt: skip
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, check=True, creationflags=_no_window()
    )


def _desktop_dir() -> Path:
    """The real Desktop folder (it is often inside OneDrive), asked from Windows itself."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Environment]::GetFolderPath('Desktop')"],
            capture_output=True, text=True, check=True, creationflags=_no_window(),
        ).stdout.strip()  # fmt: skip
        if out:
            return Path(out)
    except (OSError, subprocess.CalledProcessError):
        pass
    return Path.home() / "Desktop"


def install(startup: bool = False) -> list[Path]:
    """Start Menu + Desktop shortcuts that open the desktop app (+ Startup = start with Windows)."""
    if sys.platform != "win32":
        raise RuntimeError("Shortcuts are only made on Windows")
    exe = Path(sys.executable)
    # pythonw.exe = Python without a console window
    pythonw = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").is_file() else exe
    from samclips.config import PROJECT_ROOT

    icon = icon_path()
    appdata = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows"
    places = [appdata / "Start Menu" / "Programs" / f"{APP_NAME}.lnk", _desktop_dir() / f"{APP_NAME}.lnk"]
    made = []
    for link in places:
        link.parent.mkdir(parents=True, exist_ok=True)
        _shortcut(pythonw, link, "-m samclips desktop", PROJECT_ROOT, icon)
        made.append(link)
    if startup:
        made.append(set_autostart(True))
    return made


def uninstall() -> list[Path]:
    """Remove the shortcuts `install` made."""
    appdata = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    removed = []
    for link in (appdata / f"{APP_NAME}.lnk", _desktop_dir() / f"{APP_NAME}.lnk", *_startup_entries()):
        if link.is_file():
            link.unlink()
            removed.append(link)
    return removed
