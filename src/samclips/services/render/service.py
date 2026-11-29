"""
render/service.py — render one finished clip with a single ffmpeg command.

What happens, in order:
    1. decide which parts to keep (silences removed)
    2. analyse the picture: camera cuts, faces, facecam → a layout per segment
       (face tracking / two people stacked / facecam + gameplay / full frame on blur)
    3. cold open (optional): the payoff segments play FIRST, then a white flash, then the
       whole moment from the start — viewers stay to see how it happened
    3b. zoom punches on the loudest words + sound effects (boom on punches, rewind on the jump)
    4. build an ffmpeg filter graph: every segment is trimmed and framed on its own,
       then all segments are joined, captions burned in, loudness normalised
    5. encode with NVENC on the GPU (or x264 fallback) → clip.mp4
A layout.json is written next to the clip so you can see what was decided and why.
"""

import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from samclips.config import get_settings
from samclips.core import ffmpeg
from samclips.services.render import assets, captions, cutter, emphasis, layouts
from samclips.services.styles.schemas import StyleTemplate
from samclips.services.transcribe.schemas import Word
from samclips.services.vision.analyzer import Segment, plan_segments
from samclips.services.vision.facecam import Facecam

log = logging.getLogger(__name__)

# Final output format for TikTok / Shorts / Reels
OUT_W, OUT_H, OUT_FPS = 1080, 1920, 30


class ClipTooShort(ValueError):
    """The moment is shorter than the minimum clip length — skipped instead of rendered."""


@dataclass
class RenderResult:
    """The finished clip."""

    path: Path
    duration: float
    layouts: dict[str, float]  # layout name → seconds used
    cold_open: bool = False
    look: str = ""  # the Studio look it got (empty = the clipper's own look), PLAN scaling E/F


@dataclass
class _Piece:
    """One segment placed on the output timeline, read from a given ffmpeg input."""

    seg: Segment
    input_index: int  # 0 = the moment, 1 = the teaser
    input_start: float  # source time where that input was seeked to


def render_clip(
    *,
    video_path: Path,
    video_info: ffmpeg.VideoInfo,
    words: list[Word],
    start: float,
    end: float,
    hook_text: str,
    template: StyleTemplate,
    out_dir: Path,
    facecam: Facecam | None = None,
    teaser: tuple[float, float] | None = None,
    look_weights: dict[str, float] | None = None,
) -> RenderResult:
    """
    Render the moment [start, end] of `video_path` into `out_dir/clip.mp4`.

    Args:
        words:     all transcript words of the source (source timeline)
        hook_text: text for the hook box
        template:  Style Template controlling the look
        facecam:   webcam box for gaming videos (None = no facecam)
        teaser:    (start, end) of the payoff to show first as a cold open (None = no cold open)
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    # The dashboard's poster image belongs to the old render → remove it (it's recreated on demand)
    (out_dir / "thumb.jpg").unlink(missing_ok=True)

    # --- 0. Precise word timing for this moment (voice isolated + forced alignment, PLAN 2e) ---
    # Whisper's word times can be 0.2–1.5 s off (loud game audio); captions AND silence cuts use them
    if settings.precise_word_timing:
        from samclips.services.transcribe import align

        refined = align.refine_words(video_path, words, start, end)
        # The clip's and the teaser's edges were snapped to Whisper's OLD times → re-snap them to the
        # precise ones, so no word is cut off at an edge (measured: a cold open ended 1 s before its
        # last word was actually spoken → captions showed words you couldn't hear)
        start, end = _resnap(words, refined, start, end, video_info.duration)
        if teaser:
            teaser = _resnap(words, refined, teaser[0], teaser[1], video_info.duration)
        words = refined

    # --- 1. Which parts to keep (speaking parts only, if silence cutting is on) ---
    min_len = template.clip_min_sec or settings.clip_min_sec
    if template.editing.cut_silence:
        gap = template.editing.max_gap_sec or settings.silence_max_gap
        keep = cutter.build_keep_ranges(words, start, end, max_gap=gap)
        # Silence cutting would make it too short (gameplay with few words) → keep the pauses;
        # the action in the quiet parts is often the point of the clip
        if cutter.total_duration(keep) < min_len:
            keep = [(start, end)]
    else:
        keep = [(start, end)]
    # Still shorter than the minimum → don't render a tiny clip campaigns would reject
    if cutter.total_duration(keep) < min_len * 0.8:
        raise ClipTooShort(f"Only {cutter.total_duration(keep):.1f}s of usable video (minimum {min_len:.0f}s)")

    # --- 2. Layout per segment (segments = kept ranges split at camera cuts) ---
    # Spoken words' times → with 3+ people on screen the window follows whoever is talking (PLAN G)
    speech = [(w.start, w.end) for w in words if start <= w.start < end]
    segments = plan_segments(video_path, video_info, keep, layout=template.layout, facecam=facecam, speech=speech)
    # Camera-cut splits can leave slivers (0.06 s) → join them to the touching neighbour
    segments = merge_slivers(segments)

    # --- 3. Timeline: [teaser segments] + [all moment segments] ---
    pieces = [_Piece(seg, 0, start) for seg in segments]
    teaser_pieces = _teaser_pieces(segments, teaser) if (teaser and template.cold_open.enabled) else []
    # Cold open only when the clip is long enough and the teaser stays a small part of it
    main_len = sum(p.seg.duration for p in pieces)
    teaser_len = sum(p.seg.duration for p in teaser_pieces)
    if teaser_pieces and (
        main_len < template.cold_open.min_clip_sec or teaser_len > template.cold_open.max_share * main_len
    ):
        log.info("Cold open skipped: %.1fs teaser on a %.1fs clip is too much repetition", teaser_len, main_len)
        teaser_pieces = []
    timeline = teaser_pieces + pieces
    clip_duration = sum(p.seg.duration for p in timeline)

    # --- Captions on the output timeline (payoff words appear twice: in the teaser and in context) ---
    moment_words = [w for w in words if start <= w.start < end]
    # "Who is speaking" (PLAN 2e Part B): with caption_speakers=streamer_only, lines said by game
    # characters / other people are left out of the captions (no-op unless a HF token is set)
    from samclips.services.transcribe import speakers

    moment_words = speakers.caption_words(video_path, moment_words, start, end)
    clip_words = cutter.remap_words_ordered(moment_words, [(p.seg.a, p.seg.b) for p in timeline])
    ass_text = captions.build_ass(
        clip_words,
        template.captions,
        template.hook,
        hook_text,
        clip_duration,
        caption_y=layouts.caption_y_for(segments),
    )
    # Studio look (Settings → Captions: auto-clip caption style / Studio preset): Studio draws the
    # captions (and maybe the hook), so the clipper's own file keeps only what Studio doesn't draw
    from samclips.services.studio import bridge

    studio_look = (
        bridge.clip_layers(clip_words, hook_text, template.hook.seconds, clip_duration, out_dir, look_weights)
        if bridge.active()
        else None
    )
    if studio_look is not None and studio_look.captions_ass:
        ass_text = captions.build_ass(
            clip_words,
            template.captions.model_copy(update={"mode": "off"}),
            template.hook.model_copy(update={"show": False}) if studio_look.hook_png else template.hook,
            hook_text,
            clip_duration,
        )
    (out_dir / "captions.ass").write_text(ass_text, encoding="utf-8")

    # --- 4. Filter graph ---
    lines: list[str] = []
    concat_inputs = ""
    first_main = len(teaser_pieces)  # index of the first moment segment (where the "rewind" happens)
    for i, piece in enumerate(timeline):
        seg, inp = piece.seg, piece.input_index
        # Times relative to where this input was seeked — on the 30 fps frame grid, and the SAME
        # times for picture and sound, so cuts never pull them apart (it added up over many cuts)
        a, b = _on_grid(seg.a - piece.input_start), _on_grid(seg.b - piece.input_start)
        lines.append(f"[{inp}:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[s{i}]")
        # The layout recipe turns [s{i}] into a 1080x1920 frame
        lines += layouts.build(seg, video_info, f"s{i}", f"f{i}")
        # Rewind point after a teaser: short white flash; everything else passes through unchanged
        if teaser_pieces and i == first_main and template.cold_open.flash:
            lines.append(f"[f{i}]fade=t=in:st=0:d=0.3:color=white[v{i}]")
        else:
            lines.append(f"[f{i}]null[v{i}]")
        if video_info.has_audio:
            # 15 ms fade in/out at every cut: a hard audio cut clicks / sounds choppy on fast edits
            fade = AUDIO_FADE_SEC if (b - a) > 4 * AUDIO_FADE_SEC else 0
            fades = (
                f",afade=t=in:d={fade}:curve=tri,afade=t=out:st={b - a - fade:.3f}:d={fade}:curve=tri" if fade else ""
            )
            lines.append(f"[{inp}:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS{fades}[a{i}]")
            concat_inputs += f"[v{i}][a{i}]"
        else:
            concat_inputs += f"[v{i}]"
    audio_flag = 1 if video_info.has_audio else 0
    lines.append(f"{concat_inputs}concat=n={len(timeline)}:v=1:a={audio_flag}[vcat]" + ("[acat]" if audio_flag else ""))

    # --- Zoom punches on the loudest words (output timeline) ---
    play_order = [(p.seg.a, p.seg.b) for p in timeline]
    punch_times = _punch_times(video_path, moment_words, start, end, play_order, template) if audio_flag else []

    # Constant 30 fps → zoom punches (zoompan keeps the 1080x1920 size; `it` = time in seconds)
    video_chain = f"[vcat]fps={OUT_FPS}"
    if punch_times:
        z = emphasis.zoom_expression(punch_times, template.punch.zoom, var="it")
        video_chain += f",zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={OUT_W}x{OUT_H}:fps={OUT_FPS}"
    # Burn subtitles; fonts come from our assets folder (relative path, because ffmpeg runs inside out_dir)
    fonts_rel = os.path.relpath(assets.ensure_fonts(), out_dir).replace("\\", "/")
    # (the video's last step — subtitles + Studio overlays — is added below, after the sound inputs)

    # --- Audio: normalise speech loudness, then mix in sound effects at their times ---
    sfx_events = _sfx_events(punch_times, teaser_pieces, template)
    extra_inputs: list[str] = []
    if audio_flag:
        lines.append(f"[acat]loudnorm=I={template.audio.loudness_lufs}:TP=-1.5:LRA=11,aresample=48000[anorm]")
        if sfx_events:
            sfx_files = assets.ensure_sfx()
            first_sfx_input = 2 if teaser_pieces else 1  # inputs 0 (+1) are the video; SFX come after
            mix_labels = "[anorm]"
            for n, (t, name, volume) in enumerate(sfx_events):
                extra_inputs += ["-i", str(sfx_files[name])]
                delay_ms = int(t * 1000)
                # Delay each effect to its moment, set its volume
                lines.append(f"[{first_sfx_input + n}:a]aresample=48000,adelay={delay_ms}:all=1,volume={volume}[x{n}]")
                mix_labels += f"[x{n}]"
            # Sum speech + effects (normalize=0 keeps speech volume), limiter prevents clipping
            lines.append(
                f"{mix_labels}amix=inputs={len(sfx_events) + 1}:normalize=0:duration=first,alimiter=limit=0.95[aout]"
            )
        else:
            lines.append("[anorm]anull[aout]")

    # --- Picture finish: subtitles, then the Studio look's captions and pictures (if switched on) ---
    subs = f"subtitles=captions.ass:fontsdir='{fonts_rel}'"
    if studio_look is None:
        lines.append(f"{video_chain},{subs}[vout]")
    else:
        if studio_look.captions_ass:
            subs += f",subtitles={studio_look.captions_ass}:fontsdir='{fonts_rel}'"
        lines.append(f"{video_chain},{subs}[vs0]")
        # Picture inputs come after the video input(s) and the sound effects
        next_input = (2 if teaser_pieces else 1) + len(extra_inputs) // 2
        last = "vs0"
        pics = []
        if studio_look.hook_png:
            pics.append((studio_look.hook_png, 0, 0, 0.0, studio_look.hook_until))
        if studio_look.watermark_png:
            pics.append((studio_look.watermark_png, 0, 0, 0.0, clip_duration))
        pics += [(name, x, y, a, b) for a, b, name, x, y in studio_look.emoji]
        for k, (name, x, y, a, b) in enumerate(pics):
            extra_inputs += ["-loop", "1", "-framerate", str(OUT_FPS), "-t", f"{clip_duration:.3f}", "-i", name]
            lines.append(
                f"[{last}][{next_input + k}:v]overlay={x}:{y}:shortest=1:enable='between(t,{a:.3f},{b:.3f})'[vs{k + 1}]"
            )
            last = f"vs{k + 1}"
        lines.append(f"[{last}]null[vout]")

    # The graph can be long → write it to a file and pass it with -/filter_complex
    (out_dir / "filter.txt").write_text(";\n".join(lines), encoding="utf-8")

    # --- Save the decisions for debugging / the UI ---
    used: dict[str, float] = {}
    for seg in segments:
        used[seg.layout] = round(used.get(seg.layout, 0.0) + seg.duration, 2)
    (out_dir / "layout.json").write_text(
        json.dumps(
            {
                "layouts": used,
                "facecam": facecam.to_dict() if facecam else None,
                "cold_open": list(teaser) if teaser_pieces else None,
                "punches": punch_times,
                "sfx": [{"t": t, "sfx": name} for t, name, _v in sfx_events],
                "segments": [asdict(s) for s in segments],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # --- 5. Run ffmpeg ---
    # Both inputs read a clean working copy of the moment (even 30 fps, PCM sound, made below):
    # seeking in the original stream recording (uneven frame times) put the cold open ~1 frame /
    # ~50 ms off → it felt laggy. In the copy every seek lands exactly. Input 0 = the moment,
    # input 1 (only with a cold open) = the same copy seeked to the teaser (no huge frame buffer).
    out_path = out_dir / "clip.mp4"
    work = _working_copy(video_path, start, end, out_dir)
    args = ["-i", str(work)]
    if teaser_pieces:
        t_a, t_b = teaser_pieces[0].input_start, teaser_pieces[-1].seg.b
        args += ["-ss", f"{_on_grid(t_a - start):.6f}", "-t", f"{t_b - t_a + 0.1:.3f}", "-i", str(work)]
    # Sound-effect files come after the video inputs (their indexes were used in the filter graph)
    args += extra_inputs
    args += ["-/filter_complex", "filter.txt", "-map", "[vout]"]
    if audio_flag:
        args += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
    args += [*ffmpeg.video_encoder_args(), "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path.name]
    try:
        ffmpeg.run_ffmpeg(args, cwd=out_dir)
    finally:
        work.unlink(missing_ok=True)  # the working copy is only needed during this render

    log.info(
        "Rendered %s (%.1fs, %d segments%s, layouts %s)",
        out_path,
        clip_duration,
        len(timeline),
        f", cold open {teaser[1] - teaser[0]:.1f}s" if teaser_pieces else "",
        used,
    )
    return RenderResult(
        path=out_path, duration=round(clip_duration, 2), layouts=used, cold_open=bool(teaser_pieces),
        look=studio_look.look if studio_look else "",
    )


def _punch_times(
    video: Path,
    moment_words: list[Word],
    start: float,
    end: float,
    play_order: list[tuple[float, float]],
    template: StyleTemplate,
) -> list[float]:
    """Output-timeline times (seconds) where a zoom punch should hit."""
    if not template.punch.enabled or not moment_words:
        return []
    # Measure each word's loudness in the source audio, pick the stand-out ones
    audio = emphasis.load_audio(video, start, end)
    levels = emphasis.word_loudness(audio, moment_words, start)
    loud = emphasis.pick_loud_words(moment_words, levels, template.punch)
    # Map to the clip's timeline (a word inside the cold-open teaser gets punched both times)
    return emphasis.to_output_times([w.start for w in loud], play_order)


def _sfx_events(
    punch_times: list[float], teaser_pieces: list[_Piece], template: StyleTemplate
) -> list[tuple[float, str, float]]:
    """All sound effects to mix in: (output_time, sfx_name, volume)."""
    events: list[tuple[float, str, float]] = []
    # One effect on every punch
    if template.punch.sfx:
        events += [(t, template.punch.sfx, template.punch.sfx_volume) for t in punch_times]
    # Rewind sound right before the jump back of a cold open
    if teaser_pieces and template.cold_open.sfx:
        jump = sum(p.seg.duration for p in teaser_pieces)
        events.append((max(0.0, jump - 0.35), template.cold_open.sfx, template.cold_open.sfx_volume))
    return sorted(events)


def _resnap(old: list[Word], new: list[Word], a: float, b: float, video_duration: float) -> tuple[float, float]:
    """
    Widen [a, b] so the words that belonged to it (by their OLD times) fit completely with their
    NEW precise times: a bit before the first word starts, a bit after the last word ends.
    Never shrinks the range (the pauses Claude chose stay).
    """
    idx = [i for i, w in enumerate(old) if a <= w.start < b]
    if not idx:
        return a, b
    first, last = new[idx[0]], new[idx[-1]]
    return max(0.0, min(a, first.start - 0.05)), min(video_duration, max(b, last.end + 0.15))


def _on_grid(t: float) -> float:
    """A time rounded to the output frame grid (1/30 s) — cuts land between two whole frames."""
    return round(max(0.0, t) * OUT_FPS) / OUT_FPS


def _working_copy(video: Path, start: float, end: float, out_dir: Path) -> Path:
    """
    The moment [start, end] as an evenly timed working file: exactly 30 fps, PCM 48 kHz sound,
    near-lossless picture (GPU encode, a few seconds). Its time 0 = `start` in the original.
    Stream recordings have uneven frame times; seeking in them twice (moment + cold open) didn't
    land on the same frame / sample → a laggy-feeling join. In this copy every seek is exact.
    """
    work = out_dir / "work.mkv"
    if ffmpeg.nvenc_available():
        enc = ["-c:v", "h264_nvenc", "-preset", "p2", "-rc", "constqp", "-qp", "14", "-g", "15"]
    else:
        enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-g", "15"]
    ffmpeg.run_ffmpeg(
        [
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{end - start:.3f}",
            "-i",
            str(video),
            "-vf",
            f"fps={OUT_FPS}",
            *enc,
            "-c:a",
            "pcm_s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(work),
        ]  # fmt: skip
    )
    return work


MIN_PIECE_SEC = 0.35  # shorter bits of video/audio sound and look like glitches
AUDIO_FADE_SEC = 0.015  # tiny fade at each cut so it doesn't click


def merge_slivers(segments: list[Segment], min_sec: float = MIN_PIECE_SEC) -> list[Segment]:
    """
    Segments shorter than `min_sec` are joined to a neighbour they TOUCH (same time line, a camera-cut
    split): the longer neighbour's layout is kept. A sliver that touches nothing stays (it's speech
    between pauses, already padded by the silence cutter).
    """
    out: list[Segment] = []
    for seg in segments:
        if out and abs(out[-1].b - seg.a) < 1e-3 and (seg.b - seg.a < min_sec or out[-1].b - out[-1].a < min_sec):
            prev = out[-1]
            keep = prev if (prev.b - prev.a) >= (seg.b - seg.a) else seg  # the longer one decides the framing
            out[-1] = Segment(prev.a, seg.b, keep.layout, keep.params)
        else:
            out.append(seg)
    return out


def _teaser_pieces(segments: list[Segment], teaser: tuple[float, float]) -> list[_Piece]:
    """
    The parts of the moment's segments that fall inside the teaser window, with the same
    layouts (so the teaser is framed exactly like that part of the clip). Read from input 1.
    """
    t_a, t_b = teaser
    parts = []
    for seg in segments:
        a, b = max(seg.a, t_a), min(seg.b, t_b)
        # Slivers (a 0.06 s piece made clip #1's opening sound garbled) are left out
        if b - a >= MIN_PIECE_SEC:
            parts.append(Segment(a, b, seg.layout, seg.params))
    # A cold open must be ONE smooth bit of the payoff: chopped into many pieces it sounds broken
    # → no cold open then (the clip simply starts at the moment)
    if not parts or len(parts) > 2 or sum(p.b - p.a for p in parts) < 1.5:
        return []
    # Input 1 is seeked to the first teaser part's start
    return [_Piece(p, 1, parts[0].a) for p in parts]
