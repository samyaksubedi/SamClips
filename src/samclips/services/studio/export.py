"""
studio/export.py — turn a Studio project into the finished video with ONE ffmpeg command.

Picture, in drawing order (bottom → top):
    1. background     card picture / still backdrop / moving blurred copy of the video / black
    2. tiles          each crop of the source or B-roll file, scaled into its rectangle
                      (rounded corners = mask, picture-in-picture ring = a picture under it)
    3. card overlay   card parts on top of the video (notification, hook, sticker — timed)
    4. headline + text track blocks, each shown from its start to its end
    5. watermark      still picture
    6. captions       .ass subtitles (animations, stroke, glow, banner) + 3D emoji pictures
    then the outro (own video / image, or the animated template) is joined at the end.
Sound: the used part(s) of the video's sound (sped up with the picture) + silence under the
outro, background music (looped, auto-level, ducked while people talk, faded out at the end)
and the sound-effects track.

Pieces: "join" plays all pieces one after another in one clip; "separate" exports every piece
as its own file (same look). Exports run in a background thread of the API (progress + cancel).
"""

import hashlib
import logging
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw

from samclips.core import ffmpeg
from samclips.services.render import assets
from samclips.services.studio import captions, emoji, outro, overlays, sfx
from samclips.services.studio.geometry import Plan, plan
from samclips.services.studio.schemas import Project, Trim, output_length, ranges

log = logging.getLogger(__name__)

_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


# --------------------------------------------------------------------------- overlay pictures


def render_layers(project: Project, project_dir: Path, out_dir: Path) -> dict[str, str | None]:
    """
    Draw every still picture for this project into `out_dir` and return {layer: file name}.
    File names contain a hash of the picture, so the editor never shows a stale cached one.
    Layers: background, card_back, card_over, headline, text0…, watermark, mask0…, ring0….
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
        digest = hashlib.sha1(img.tobytes() + str(img.size).encode()).hexdigest()[:12]
        fname = f"{name}_{digest}.png"
        if not (out_dir / fname).exists():
            img.save(out_dir / fname)
        result[name] = fname

    save("background", overlays.background_image(project, p, media))
    back, over = overlays.card_layers(project, p, media)
    save("card_back", back)
    save("card_over", over)
    head, box = overlays.headline_image(project, p)
    save("headline", head)
    for i, block in enumerate(project.texts):
        save(f"text{i}", overlays.text_image(block, p)[0])
    save("watermark", overlays.watermark_image(project, p, media))
    for i, t in enumerate(p.tiles):
        # Rounded-corner mask for the tile, and a coloured ring under picture-in-picture windows
        save(f"mask{i}", overlays.round_mask(t.rect.w, t.rect.h, t.radius) if t.radius > 0 else None)
        save(f"ring{i}", _ring(p, t) if t.border > 0 else None)
    result["headline_box"] = None if box is None else f"{box.x},{box.y},{box.w},{box.h}"
    return result


def _ring(p: Plan, t) -> Image.Image:  # noqa: ANN001 - geometry.Tile
    """Full-canvas picture with a coloured shape `border` px bigger than the tile (drawn under it)."""
    img = Image.new("RGBA", (p.width, p.height), (0, 0, 0, 0))
    b, r = t.border, t.rect
    ImageDraw.Draw(img).rounded_rectangle(
        (r.x - b, r.y - b, r.x + r.w + b, r.y + r.h + b), radius=t.radius + b, fill=overlays.rgba(t.border_color)
    )
    return img


# --------------------------------------------------------------------------- export jobs


@dataclass
class ExportJob:
    """State of one running / finished export (read by the editor's progress bar)."""

    project_id: str
    status: str = "starting"  # starting | captions | outro | rendering | done | failed | cancelled
    progress: float = 0.0  # 0–1
    message: str = "Preparing…"
    output: str = ""
    outputs: list[str] = field(default_factory=list)  # every file (several with separate pieces)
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
            job.outputs = [str(p) for p in export_all(project, project_dir, job)]
            job.output = job.outputs[0] if job.outputs else ""
            job.status, job.progress, job.message = "done", 1.0, "Export complete"
        except Exception as exc:  # noqa: BLE001 - every failure must reach the editor
            if job._cancel:
                job.status, job.message = "cancelled", "Export cancelled"
            else:
                log.exception("Studio export failed for %s", project.id)
                job.status, job.error, job.message = "failed", str(exc)[-1500:], "Export failed"


def export_all(project: Project, project_dir: Path, job: ExportJob | None = None) -> list[Path]:
    """Export the project: one file, or one file per piece when pieces are exported separately."""
    if project.pieces and project.pieces_mode == "separate" and len(project.pieces) > 1:
        out = []
        base = project.export.name or project.name
        for n, piece in enumerate(project.pieces, 1):
            single = project.model_copy(deep=True)
            single.pieces, single.trim = [], Trim(start=piece.start, end=piece.end)
            single.export.name = f"{base} - part {n}"
            out.append(export(single, project_dir, job, label=f"{n}/{len(project.pieces)}"))
        return out
    return [export(project, project_dir, job)]


# --------------------------------------------------------------------------- encoders


@lru_cache
def encoder_works(codec: str) -> bool:
    """Does this hardware encoder work on this PC? (encodes 0.1 s of a test picture once)"""
    try:
        ffmpeg.run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1", "-c:v", codec, "-f", "null", "-"])
        return True
    except ffmpeg.FFmpegError:
        return False


def encoder_args(choice: str) -> list[str]:
    """
    Video encoder for the chosen setting. auto = the first graphics-card encoder that works
    (NVIDIA NVENC → AMD AMF → Intel QuickSync), else the CPU.
    """
    nvenc = ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "19", "-b:v", "0"]
    amf = ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "19", "-qp_p", "21"]
    qsv = ["-c:v", "h264_qsv", "-preset", "slow", "-global_quality", "20"]
    cpu = ["-c:v", "libx264", "-preset", "medium", "-crf", "19"]
    if choice == "nvenc" or (choice == "auto" and ffmpeg.nvenc_available()):
        return nvenc
    if choice == "amf" or (choice == "auto" and encoder_works("h264_amf")):
        return amf
    if choice == "qsv" or (choice == "auto" and encoder_works("h264_qsv")):
        return qsv
    return cpu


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


# --------------------------------------------------------------------------- the export itself


def export(project: Project, project_dir: Path, job: ExportJob | None = None, label: str = "") -> Path:
    """Render the project (all pieces joined) and return the finished .mp4 path."""
    job = job or ExportJob(project_id=project.id)
    src = project.source
    if not src.path or not Path(src.path).is_file():
        raise FileNotFoundError(f"Source video not found: {src.path}")
    p: Plan = plan(project)
    W, H, fps = p.width, p.height, p.fps
    media = project_dir / "media"
    work = project_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    speed = project.speed or 1.0
    parts = ranges(project)
    main_len = max(0.1, output_length(project))

    # --- Still pictures + captions file + emoji ---
    job.status, job.message = "captions", f"Preparing captions… {label}".strip()
    layers = render_layers(project, project_dir, work)
    words = captions.caption_words(project, project_dir)
    (work / "captions.ass").write_text(captions.build_ass(words, project, p, main_len), encoding="utf-8")
    emoji_events = captions.emoji_events(words, project, main_len)
    if job._cancel:
        raise RuntimeError("cancelled")

    # --- Outro (template outro is rendered to its own small video first) ---
    outro_input: list[str] = []
    outro_len = 0.0
    o = project.outro
    if o.on:
        job.status, job.message = "outro", "Rendering outro…"
        if o.kind == "template":
            path = outro.render_template_outro(project, p, media, work / "outro.mp4")
            outro_input, outro_len = ["-i", str(path)], o.duration
        elif o.file and (media / o.file).is_file():
            path = media / o.file
            if path.suffix.lower() in _IMAGE_EXT:
                outro_input = ["-loop", "1", "-framerate", str(fps), "-t", f"{o.duration:.3f}", "-i", str(path)]
            else:
                outro_input = ["-t", f"{o.duration:.3f}", "-i", str(path)]
            outro_len = o.duration
    total = main_len + outro_len

    # --- Inputs: one per used part of the source, then pictures, B-roll, outro, music, sounds ---
    args: list[str] = []
    for a, b in parts:
        args += ["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", src.path]
    n_in = len(parts)

    def add_input(*inp: str) -> int:
        """Add an input and return its index."""
        nonlocal n_in
        args.extend(inp)
        n_in += 1
        return n_in - 1

    def add_still(fname: str) -> int:
        """A PNG as a looping input lasting the whole main part."""
        return add_input("-loop", "1", "-framerate", str(fps), "-t", f"{main_len:.3f}", "-i", str(work / fname))

    g: list[str] = []
    # Join the parts (pieces) of the source; then speed change + constant frame rate
    if len(parts) > 1:
        streams = "".join(f"[{i}:v]" + (f"[{i}:a]" if src.has_audio else "") for i in range(len(parts)))
        a_out = "[cata]" if src.has_audio else ""
        g.append(f"{streams}concat=n={len(parts)}:v=1:a={1 if src.has_audio else 0}[catv]{a_out}")
        v_in, a_in = "[catv]", "[cata]"
    else:
        v_in, a_in = "[0:v]", "[0:a]"
    cam_tiles = [t for t in p.tiles if not t.media]
    uses = max(1, len(cam_tiles) + (1 if _moving_blur(project, p) else 0))
    outs = "".join(f"[src{i}]" for i in range(uses))
    g.append(f"{v_in}setpts=(PTS-STARTPTS)/{speed},fps={fps},format=yuv420p,split={uses}{outs}")
    # An unused copy (every tile is B-roll, no blur) must still be consumed
    if not cam_tiles and not _moving_blur(project, p):
        g.append("[src0]nullsink")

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
            f"[src{len(cam_tiles)}]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
            f"boxblur={radius}:2,eq=brightness={-b.dim:.2f},scale={W}:{H},format=rgba[bg]"
        )
    else:
        g.append(f"color=c=black:s={W}x{H}:r={fps}:d={main_len:.3f},format=rgba[bg]")

    # --- 2. Tiles (crop of the source, or B-roll covering the tile; rounded corners; PiP ring) ---
    last = "bg"
    cam_i = 0
    broll_inputs: dict[str, int] = {}
    broll_uses: dict[str, int] = {}
    for t in p.tiles:
        if t.media:
            broll_uses[t.media] = broll_uses.get(t.media, 0) + 1
    for i, t in enumerate(p.tiles):
        r = t.rect
        if t.media:
            path = media / t.media
            if not path.is_file():
                continue  # a deleted B-roll file leaves the slot empty instead of failing
            if t.media not in broll_inputs:
                if path.suffix.lower() in _IMAGE_EXT:
                    idx = add_input("-loop", "1", "-framerate", str(fps), "-t", f"{main_len:.3f}", "-i", str(path))
                else:
                    idx = add_input("-stream_loop", "-1", "-t", f"{main_len:.3f}", "-i", str(path))
                broll_inputs[t.media] = idx
                # The same B-roll in several slots → one input, split into copies
                n_use = broll_uses[t.media]
                copies = "".join(f"[br{idx}_{k}]" for k in range(n_use))
                g.append(f"[{idx}:v]fps={fps},setpts=PTS-STARTPTS,split={n_use}{copies}")
                broll_uses[t.media] = 0
            idx = broll_inputs[t.media]
            k = broll_uses[t.media]
            broll_uses[t.media] += 1
            g.append(
                f"[br{idx}_{k}]scale={r.w}:{r.h}:force_original_aspect_ratio=increase,"
                f"crop={r.w}:{r.h},setsar=1,format=rgba,trim=0:{main_len:.3f}[t{i}]"
            )
        else:
            sx, sy, sw, sh = t.crop
            g.append(f"[src{cam_i}]crop={sw}:{sh}:{sx}:{sy},scale={r.w}:{r.h}:flags=lanczos,setsar=1,format=rgba[t{i}]")
            cam_i += 1
        tile = f"t{i}"
        if layers.get(f"ring{i}"):
            g.append(f"[{last}][{add_still(layers[f'ring{i}'])}:v]overlay=0:0:shortest=1[r{i}]")
            last = f"r{i}"
        if layers.get(f"mask{i}"):
            g.append(f"[{add_still(layers[f'mask{i}'])}:v]format=gray,scale={r.w}:{r.h}[m{i}]")
            g.append(f"[t{i}][m{i}]alphamerge[tm{i}]")
            tile = f"tm{i}"
        g.append(f"[{last}][{tile}]overlay=x={r.x}:y={r.y}:shortest=1[c{i}]")
        last = f"c{i}"

    def timed_overlay(fname: str, start: float, end: float | None, label_: str) -> None:
        """Overlay a full-canvas picture from `start` to `end` seconds (None = to the end)."""
        nonlocal last
        stop = main_len if end is None else min(end, main_len)
        g.append(
            f"[{last}][{add_still(fname)}:v]overlay=0:0:shortest=1:enable='between(t,{start:.3f},{stop:.3f})'[{label_}]"
        )
        last = label_

    # --- 3–5. Card parts on top, headline, text track, watermark ---
    if layers.get("card_over"):
        end = project.card.sticker_end if project.card.mode == "sticker" else None
        timed_overlay(layers["card_over"], 0.0, end, "cov")
    if layers.get("headline"):
        timed_overlay(layers["headline"], project.headline.start, project.headline.end, "hl")
    for i, block in enumerate(project.texts):
        if layers.get(f"text{i}"):
            timed_overlay(layers[f"text{i}"], block.start, block.end, f"tx{i}")
    if layers.get("watermark"):
        g.append(f"[{last}][{add_still(layers['watermark'])}:v]overlay=0:0:shortest=1[wm]")
        last = "wm"

    # --- 6. Captions (fonts from SamClips' fonts folder; ffmpeg runs inside `work`) + emoji pictures ---
    fonts_rel = os.path.relpath(assets.ensure_fonts(), work).replace("\\", "/")
    g.append(f"[{last}]subtitles=captions.ass:fontsdir='{fonts_rel}'[subs]")
    last = "subs"
    esize = int(project.captions.emoji_size * p.scale)
    ey = max(0, int(H * project.captions.y_pct / 100 - project.captions.size * p.scale * 0.75 - esize))
    for n, (a, b, ch) in enumerate(emoji_events):
        pic = emoji.image(ch, esize)
        if pic is None:
            continue
        fname = f"emoji_{n}.png"
        pic.save(work / fname)
        idx = add_input("-loop", "1", "-framerate", str(fps), "-t", f"{main_len:.3f}", "-i", str(work / fname))
        g.append(
            f"[{last}][{idx}:v]overlay=x={(W - esize) // 2}:y={ey}:shortest=1:"
            f"enable='between(t,{a:.3f},{b:.3f})'[em{n}]"
        )
        last = f"em{n}"
    g.append(f"[{last}]format=yuv420p,setsar=1[main]")

    # --- Sound of the main part (silence when the video has none) ---
    if src.has_audio:
        g.append(f"{a_in}asetpts=PTS-STARTPTS,{_atempo(speed)}aresample=48000,aformat=channel_layouts=stereo[speech]")
    else:
        g.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{main_len:.3f}[speech]")

    # --- Outro joined at the end (+ silence under it) ---
    if outro_input:
        oi = add_input(*outro_input)
        g.append(
            f"[{oi}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"fps={fps},setsar=1,format=yuv420p,trim=0:{outro_len:.3f},setpts=PTS-STARTPTS[ov]"
        )
        g.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{outro_len:.3f}[osil]")
        g.append("[main][speech][ov][osil]concat=n=2:v=1:a=1[vout][voice]")
    else:
        g.append("[main]null[vout]")
        g.append("[speech]anull[voice]")

    # --- Sound-effects track: each sound delayed to its time ---
    fx_labels = []
    for n, ev in enumerate(project.sfx):
        path = sfx.resolve(ev.sound, media)
        if path is None or ev.t >= total:
            continue
        idx = add_input("-i", str(path))
        g.append(
            f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"adelay={int(ev.t * 1000)}:all=1,volume={ev.volume}[fx{n}]"
        )
        fx_labels.append(f"[fx{n}]")
    if fx_labels:
        g.append(f"[voice]{''.join(fx_labels)}amix=inputs={len(fx_labels) + 1}:normalize=0:duration=first[voicefx]")
        voice = "voicefx"
    else:
        voice = "voice"

    # --- Background music: looped, level, ducked under speech, faded out at the end ---
    m = project.music
    music_path = media / m.file if m.file else None
    if music_path is not None and music_path.is_file():
        mi = add_input("-stream_loop", "-1", "-ss", f"{m.offset:.3f}", "-i", str(music_path))
        # Auto level: loudness-normalise the song to a quiet bed under speech; volume then fine-tunes it
        level = "loudnorm=I=-27:TP=-4:LRA=11," if m.auto_level else ""
        if m.rise_into_outro and outro_len:
            # Volume climbs from `volume` to `peak_volume` in the last `rise_sec` before the outro
            t1, t0 = main_len, max(0.0, main_len - m.rise_sec)
            vol = (
                f"volume='if(lt(t,{t0:.3f}),{m.volume},if(lt(t,{t1:.3f}),{m.volume}+({m.peak_volume}-{m.volume})"
                f"*(t-{t0:.3f})/{max(0.01, t1 - t0):.3f},{m.peak_volume}))':eval=frame"
            )
        else:
            vol = f"volume={m.volume}"
        fade_st = max(0.0, total - 0.8)
        g.append(
            f"[{mi}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
            f"{level}{vol},afade=t=out:st={fade_st:.3f}:d=0.8[music]"
        )
        if m.duck and src.has_audio:
            # Speech is the "key": while people talk the music is pushed down
            g.append(f"[{voice}]asplit=2[vmix][vkey]")
            g.append("[music][vkey]sidechaincompress=threshold=0.04:ratio=6:attack=15:release=350[mduck]")
            g.append("[vmix][mduck]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95[aout]")
        else:
            g.append(f"[{voice}][music]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95[aout]")
    else:
        g.append(f"[{voice}]anull[aout]")

    (work / "filter.txt").write_text(";\n".join(g), encoding="utf-8")

    # --- Run ffmpeg, reading its progress lines to move the progress bar ---
    target = output_path(project, project_dir)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args,
        "-/filter_complex", "filter.txt", "-map", "[vout]", "-map", "[aout]",
        *encoder_args(project.export.encoder), "-pix_fmt", "yuv420p", "-r", str(fps),
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        "-progress", "pipe:1", "-nostats", str(target),
    ]  # fmt: skip
    job.status, job.message = "rendering", f"Rendering… {label}".strip()
    log.info("Studio export %s → %s (%.1fs, %d part(s))", project.id, target, total, len(parts))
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
                job.message = " ".join(filter(None, ["Rendering", label, f"{int(job.progress * 100)}%"]))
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
    framed_card = project.card.kind != "none" and project.card.mode == "frame"
    return p.needs_background and not framed_card and project.backdrop.kind == "blur"


def _atempo(speed: float) -> str:
    """Audio speed filter (empty at normal speed). atempo keeps the pitch natural."""
    if abs(speed - 1.0) < 1e-3:
        return ""
    return f"atempo={speed:.3f},"
