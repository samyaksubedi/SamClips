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
    4. puts an icon in the tray: Open SamClips / Pause–Resume / Quit. Closing the window only hides
       it (the worker keeps going); "Quit" stops what this app started.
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

    if control.alive("worker"):
        return None
    log_file = (paths.logs_dir() / "desktop-worker.log").open("a", encoding="utf-8")
    return subprocess.Popen(
        [sys.executable, "-m", "samclips", "worker"],
        stdout=log_file, stderr=subprocess.STDOUT, creationflags=_no_window(),
    )  # fmt: skip


# --------------------------------------------------------------------------- the window + tray


def run(start_worker: bool = True) -> None:
    """Open SamClips as a desktop app (blocks until "Quit"). start_worker=False = window + API only."""
    import webview

    paths.ensure_dirs()
    if not _api_running():
        _start_api()
    worker = _start_worker() if start_worker else None

    window = webview.create_window(
        APP_NAME, _url() + "/", width=1500, height=920, min_size=(1100, 700), background_color="#0B0B10"
    )
    quitting = threading.Event()

    def on_closing() -> bool:
        """Closing the window hides it to the tray (the worker keeps working) unless we're quitting."""
        if quitting.is_set():
            return True
        window.hide()
        return False

    window.events.closing += on_closing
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

    menu = pystray.Menu(
        pystray.MenuItem("Open SamClips", open_window, default=True),
        pystray.MenuItem(lambda _i: "Resume work" if control.is_paused() else "Pause work", toggle_pause),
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
    if startup:
        places.append(appdata / "Start Menu" / "Programs" / "Startup" / f"{APP_NAME}.lnk")
    made = []
    for link in places:
        link.parent.mkdir(parents=True, exist_ok=True)
        _shortcut(pythonw, link, "-m samclips desktop", PROJECT_ROOT, icon)
        made.append(link)
    return made


def uninstall() -> list[Path]:
    """Remove the shortcuts `install` made."""
    appdata = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    removed = []
    for link in (
        appdata / f"{APP_NAME}.lnk",
        _desktop_dir() / f"{APP_NAME}.lnk",
        appdata / "Startup" / f"{APP_NAME}.lnk",
    ):
        if link.is_file():
            link.unlink()
            removed.append(link)
    return removed
