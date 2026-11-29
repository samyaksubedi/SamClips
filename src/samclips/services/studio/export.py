"""
studio/export.py — turn a Studio project into the finished video with ONE ffmpeg command.

Picture, in drawing order (bottom → top):
    1. background     card picture / still backdrop / moving blurred copy of the video / black
    2. tiles          each crop of the source, scaled into its rectangle (rounded corners = mask)
    3. card overlay   card parts that sit on top of the video (phone notification)
    4. headline       still picture, shown from `start` to `end`
    5. watermark      still picture
    6. captions       .ass subtitles (animations, stroke, glow, banner)
    then the outro (own video / image, or the animated template) is joined at the end.
Sound: the video's sound (sped up with the picture) + silence under the outro, and background
music mixed under it (looped, ducked while people talk, faded out at the end).

Exports run in a background thread of the API (the editor shows a progress bar and can cancel).
"""

import hashlib
import logging
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from samclips.core import ffmpeg
from samclips.services.render import assets
from samclips.services.studio import captions, outro, overlays
from samclips.services.studio.geometry import Plan, plan
from samclips.services.studio.schemas import Project

log = logging.getLogger(__name__)
FPS = 30


# --------------------------------------------------------------------------- overlay pictures


def render_layers(project: Project, project_dir: Path, out_dir: Path) -> dict[str, str | None]:
    """
    Draw every still picture for this project into `out_dir` and return {layer: file name}.
    File names contain a hash of the picture, so the editor never shows a stale cached one.
    Layers: background, card_back, card_over, headline, watermark, mask0..mask2.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    media = project_dir / "media"
    p = plan(project)
    result: dict[str, str | None] = {}

    def save(name: str, img: Image.Image | None) -> None:
        """Save one layer as PNG under a content-hash name (None = layer not used)."""
        if img is None:
            result[name] = None
            return
        data = img.tobytes()
        digest = hashlib.sha1(data + str(img.size).encode()).hexdigest()[:12]
        fname = f"{name}_{digest}.png"
        target = out_dir / fname
        if not target.exists():
            img.save(target)
        result[name] = fname

    save("background", overlays.background_image(project, p, media))
    back, over = overlays.card_layers(project, p, media)
    save("card_back", back)
    save("card_over", over)
    head, box = overlays.headline_image(project, p)
    save("headline", head)
    save("watermark", overlays.watermark_image(project, p, media))
    # One rounded-corner mask per tile (only when corners are rounded)
    for i, t in enumerate(p.tiles):
        save(f"mask{i}", overlays.round_mask(t.rect.w, t.rect.h, t.radius) if t.radius > 0 else None)
    result["headline_box"] = None if box is None else f"{box.x},{box.y},{box.w},{box.h}"
    return result


# --------------------------------------------------------------------------- export jobs


@dataclass
class ExportJob:
    """State of one running / finished export (read by the editor's progress bar)."""

    project_id: str
    status: str = "starting"  # starting | captions | outro | rendering | done | failed | cancelled
    progress: float = 0.0  # 0–1
    message: str = "Preparing…"
    output: str = ""
    error: str = ""
    _proc: subprocess.Popen | None = field(default=None, repr=False)
    _cancel: bool = field(default=False, repr=False)

    def public(self) -> dict:
        """What the API returns."""
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}


_JOBS: dict[str, ExportJob] = {}
_LOCK = threading.Lock()  # one export at a time (the GPU encoder is shared with the clipper)


def job_status(project_id: str) -> dict | None:
    """Latest export state for a project (None = never exported in this API run)."""
    job = _JOBS.get(project_id)
    return job.public() if job else None


def cancel(project_id: str) -> bool:
    """Stop a running export (the half-written file is deleted)."""
    job = _JOBS.get(project_id)
    if job is None or job.status in ("done", "failed", "cancelled"):
        return False
    job._cancel = True
    if job._proc and job._proc.poll() is None:
        job._proc.kill()
    return True


def start_export(project: Project, project_dir: Path) -> ExportJob:
    """Start exporting in a background thread and return the job (poll `job_status`)."""
    current = _JOBS.get(project.id)
    if current and current.status in ("starting", "captions", "outro", "rendering"):
        return current
    job = ExportJob(project_id=project.id)
    _JOBS[project.id] = job
    threading.Thread(
        target=_run, args=(project, project_dir, job), daemon=True, name=f"studio-export-{project.id}"
    ).start()
    return job


def _run(project: Project, project_dir: Path, job: ExportJob) -> None:
    """Thread body: wait for the export lock, then export (errors end up in the job)."""
    with _LOCK:
        try:
            job.output = str(export(project, project_dir, job))
            job.status, job.progress, job.message = "done", 1.0, "Export complete"
        except Exception as exc:  # noqa: BLE001 - every failure must reach the editor
            if job._cancel:
                job.status, job.message = "cancelled", "Export cancelled"
            else:
                log.exception("Studio export failed for %s", project.id)
                job.status, job.error, job.message = "failed", str(exc)[-1500:], "Export failed"


# --------------------------------------------------------------------------- the export itself


def encoder_args(choice: str) -> list[str]:
    """Video encoder for the chosen setting (auto = NVIDIA GPU when it works, else CPU)."""
    if choice == "nvenc" or (choice == "auto" and ffmpeg.nvenc_available()):
        # A little higher quality than the auto clipper: a manual edit is worth it
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "19", "-b:v", "0"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "19"]


def output_path(project: Project, project_dir: Path) -> Path:
    """Where the export goes: chosen folder (or the project's exports folder) + a free file name."""
    folder = Path(project.export.folder) if project.export.folder else project_dir / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    base = re.sub(r'[<>:"/\\|?*]+', "_", (project.export.name or project.name or "clip")).strip() or "clip"
    target = folder / f"{base}.mp4"
    n = 1
    while target.exists():
        target = folder / f"{base} ({n}).mp4"
        n += 1
    return target


def export(project: Project, project_dir: Path, job: ExportJob | None = None) -> Path:
    """Render the project and return the finished .mp4 path."""
    job = job or ExportJob(project_id=project.id)
    src = project.source
    if not src.path or not Path(src.path).is_file():
        raise FileNotFoundError(f"Source video not found: {src.path}")
    p: Plan = plan(project)
    W, H = p.width, p.height
    work = project_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    start = project.trim.start
    end = project.trim.end or src.duration
    speed = project.speed or 1.0
    main_len = max(0.1, (end - start) / speed)

    # --- Still pictures + captions file ---
    job.status, job.message = "captions", "Preparing captions…"
    layers = render_layers(project, project_dir, work)
    words = captions.caption_words(project, project_dir)
    (work / "captions.ass").write_text(captions.build_ass(words, project, p, main_len), encoding="utf-8")
    if job._cancel:
        raise RuntimeError("cancelled")

    # --- Outro (template outro is rendered to its own small video first) ---
    outro_input: list[str] = []
    outro_len = 0.0
    o = project.outro
    if o.on:
        job.status, job.message = "outro", "Rendering outro…"
        if o.kind == "template":
            path = outro.render_template_outro(project, p, project_dir / "media", work / "outro.mp4")
            outro_input, outro_len = ["-i", str(path)], o.duration
        elif o.file and (project_dir / "media" / o.file).is_file():
            path = project_dir / "media" / o.file
            if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                outro_input = ["-loop", "1", "-framerate", str(FPS), "-t", f"{o.duration:.3f}", "-i", str(path)]
            else:
                outro_input = ["-t", f"{o.duration:.3f}", "-i", str(path)]
            outro_len = o.duration
    total = main_len + outro_len

    # --- Inputs: 0 = source (seeked to the trim), then pictures, outro, music ---
    args: list[str] = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", src.path]
    n_in = 1

    def add_still(fname: str) -> int:
        """Add a PNG as a looping input that lasts the whole main part; returns its input index."""
        nonlocal n_in
        args.extend(["-loop", "1", "-framerate", str(FPS), "-t", f"{main_len:.3f}", "-i", str(work / fname)])
        n_in += 1
        return n_in - 1

    g: list[str] = []
    # Source picture: speed change + constant 30 fps, then one copy per use
    uses = len(p.tiles) + (1 if _moving_blur(project, p) else 0)
    g.append(
        f"[0:v]setpts=(PTS-STARTPTS)/{speed},fps={FPS},format=yuv420p,split={uses}"
        + "".join(f"[src{i}]" for i in range(uses))
    )

    # --- 1. Background ---
    if layers.get("card_back"):
        g.append(f"[{add_still(layers['card_back'])}:v]format=rgba,scale={W}:{H}[bg]")
    elif layers.get("background"):
        g.append(f"[{add_still(layers['background'])}:v]format=rgba,scale={W}:{H}[bg]")
    elif _moving_blur(project, p):
        b = project.backdrop
        # Blur a small copy and scale it up: same look, far cheaper than blurring at full size
        sw, sh = max(2, W // 4 // 2 * 2), max(2, H // 4 // 2 * 2)
        radius = max(1, int(b.blur * p.scale / 4))
        g.append(
            f"[src{len(p.tiles)}]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
            f"boxblur={radius}:2,eq=brightness={-b.dim:.2f},scale={W}:{H},format=rgba[bg]"
        )
    else:
        g.append(f"color=c=black:s={W}x{H}:r={FPS}:d={main_len:.3f},format=rgba[bg]")

    # --- 2. Tiles (each crop scaled into its rectangle, corners rounded with a mask) ---
    last = "bg"
    for i, t in enumerate(p.tiles):
        sx, sy, sw, sh = t.crop
        g.append(
            f"[src{i}]crop={sw}:{sh}:{sx}:{sy},scale={t.rect.w}:{t.rect.h}:flags=lanczos,setsar=1,format=rgba[t{i}]"
        )
        tile = f"t{i}"
        if layers.get(f"mask{i}"):
            g.append(f"[{add_still(layers[f'mask{i}'])}:v]format=gray,scale={t.rect.w}:{t.rect.h}[m{i}]")
            g.append(f"[t{i}][m{i}]alphamerge[tm{i}]")
            tile = f"tm{i}"
        g.append(f"[{last}][{tile}]overlay=x={t.rect.x}:y={t.rect.y}:shortest=1[c{i}]")
        last = f"c{i}"

    # --- 3–5. Card parts on top, headline (timed), watermark ---
    if layers.get("card_over"):
        g.append(f"[{last}][{add_still(layers['card_over'])}:v]overlay=0:0:shortest=1[cov]")
        last = "cov"
    if layers.get("headline"):
        h = project.headline
        h_end = main_len if h.end is None else min(h.end, main_len)
        g.append(
            f"[{last}][{add_still(layers['headline'])}:v]overlay=0:0:shortest=1:enable='between(t,{h.start:.3f},{h_end:.3f})'[hl]"
        )
        last = "hl"
    if layers.get("watermark"):
        g.append(f"[{last}][{add_still(layers['watermark'])}:v]overlay=0:0:shortest=1[wm]")
        last = "wm"

    # --- 6. Captions (fonts come from SamClips' fonts folder; ffmpeg runs inside `work`) ---
    fonts_rel = os.path.relpath(assets.ensure_fonts(), work).replace("\\", "/")
    g.append(f"[{last}]subtitles=captions.ass:fontsdir='{fonts_rel}',format=yuv420p[main]")

    # --- Sound of the main part (silence when the video has none) ---
    if src.has_audio:
        g.append(f"[0:a]asetpts=PTS-STARTPTS,{_atempo(speed)}aresample=48000,aformat=channel_layouts=stereo[speech]")
    else:
        g.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{main_len:.3f}[speech]")

    # --- Outro joined at the end (+ silence under it) ---
    if outro_input:
        oi = n_in
        args.extend(outro_input)
        n_in += 1
        g.append(
            f"[{oi}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"fps={FPS},setsar=1,format=yuv420p,trim=0:{outro_len:.3f},setpts=PTS-STARTPTS[ov]"
        )
        g.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{outro_len:.3f}[osil]")
        g.append("[main][speech][ov][osil]concat=n=2:v=1:a=1[vout][voice]")
    else:
        g.append("[main]null[vout]")
        g.append("[speech]anull[voice]")

    # --- Background music: looped, volume, ducked under speech, faded out at the end ---
    m = project.music
    music_path = project_dir / "media" / m.file if m.file else None
    if music_path is not None and music_path.is_file():
        mi = n_in
        args.extend(["-stream_loop", "-1", "-ss", f"{m.offset:.3f}", "-i", str(music_path)])
        n_in += 1
        if m.rise_into_outro and outro_len:
            # Volume climbs from `volume` to `peak_volume` in the last `rise_sec` before the outro
            t1, t0 = main_len, max(0.0, main_len - m.rise_sec)
            vol = f"volume='if(lt(t,{t0:.3f}),{m.volume},if(lt(t,{t1:.3f}),{m.volume}+({m.peak_volume}-{m.volume})*(t-{t0:.3f})/{max(0.01, t1 - t0):.3f},{m.peak_volume}))':eval=frame"  # noqa: E501
        else:
            vol = f"volume={m.volume}"
        fade_st = max(0.0, total - 0.8)
        g.append(
            f"[{mi}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,{vol},"
            f"afade=t=out:st={fade_st:.3f}:d=0.8[music]"
        )
        if m.duck and src.has_audio:
            # Speech is used as the "key": while people talk the music is pushed down
            g.append("[voice]asplit=2[vmix][vkey]")
            g.append("[music][vkey]sidechaincompress=threshold=0.04:ratio=6:attack=15:release=350[mduck]")
            g.append("[vmix][mduck]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95[aout]")
        else:
            g.append("[voice][music]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95[aout]")
    else:
        g.append("[voice]anull[aout]")

    (work / "filter.txt").write_text(";\n".join(g), encoding="utf-8")

    # --- Run ffmpeg, reading its progress lines to move the progress bar ---
    target = output_path(project, project_dir)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args,
        "-/filter_complex", "filter.txt", "-map", "[vout]", "-map", "[aout]",
        *encoder_args(project.export.encoder), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        "-progress", "pipe:1", "-nostats", str(target),
    ]  # fmt: skip
    job.status, job.message = "rendering", "Rendering…"
    log.info("Studio export %s → %s (%.1fs)", project.id, target, total)
    proc = subprocess.Popen(
        cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace"
    )
    job._proc = proc
    # stderr is read in its own thread so a chatty ffmpeg can't block on a full pipe
    err_lines: list[str] = []
    reader = threading.Thread(target=lambda: err_lines.extend(proc.stderr), daemon=True)
    reader.start()
    for line in proc.stdout:
        if line.startswith("out_time_us="):
            try:
                done = int(line.split("=", 1)[1]) / 1_000_000
                job.progress = max(0.0, min(0.99, done / total))
                job.message = f"Rendering… {int(job.progress * 100)}%"
            except ValueError:
                pass
    code = proc.wait()
    reader.join(timeout=2)
    if job._cancel or code != 0:
        target.unlink(missing_ok=True)
        if job._cancel:
            raise RuntimeError("cancelled")
        raise ffmpeg.FFmpegError("ffmpeg failed:\n" + "".join(err_lines[-15:]))
    return target


def _moving_blur(project: Project, p: Plan) -> bool:
    """True when the background is a blurred copy of the video itself."""
    return p.needs_background and project.card.kind == "none" and project.backdrop.kind == "blur"


def _atempo(speed: float) -> str:
    """Audio speed filter (empty at normal speed). atempo keeps the pitch natural."""
    if abs(speed - 1.0) < 1e-3:
        return ""
    return f"atempo={speed:.3f},"
