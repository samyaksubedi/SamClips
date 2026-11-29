"""
services/viral.py — why a creator's clips go viral, from clips YOU hand in (PLAN "Scaling safely" H).

On a creator's page → Playbook → "Viral examples" you add clips (a link or a file). Each one is
measured second by second for the MOMENT signals (the Viral Indexer only measures STYLE):

    voice     loudness jump at the peak, screaming (high-pitched loud sound), silence just before it
    body      movement energy (vision/motion.py) — jumping, running, falling, throwing hands up
    face      how big / close the face is at the peak
    words     what is said right before / at the peak, a question before it
    timing    where the peak sits (seconds + share of the clip) = how long the build-up is

All examples together → the creator's VIRAL SIGNATURE (e.g. "peak at ~3 s, loud jump + big movement,
face close to the camera"). It goes into the Creator Playbook text Claude reads when picking moments,
and when movement is part of the signature, new footage of that creator gets "BIG MOVEMENT" tags in
the transcript (pipeline._hype_for), so Claude sees "jump + scream at 12:03", not only words.

Not measured (no model on this laptop yet): facial expression (shocked / laughing / crying).

    add_link(slug, url) / add_file(slug, path)   save the example + queue its analysis (worker, GPU)
    analyse(slug, name)                          measure one example → <name>.json
    signature(slug)                              rebuild the signature → Creator.viral_signature
    examples(slug) / remove(slug, name)          the list on the creator page
"""

import json
import logging
import re
import shutil
import statistics
import uuid
from collections import Counter
from pathlib import Path

import numpy as np
from sqlalchemy import select

from samclips import paths
from samclips.core.db import session_scope
from samclips.core.jobs import PermanentError, enqueue, job_handler
from samclips.core.models import Creator

log = logging.getLogger(__name__)

LOUD_JUMP_DB = 6.0  # the peak is this much louder than the clip's median → "loud jump"
MOTION_RATIO = 2.0  # movement at the peak vs the clip's median → "big movement"
CLOSE_FACE = 0.18  # face at least this wide (share of the frame) at the peak → "close to the camera"
SIGNAL_SHARE = 0.5  # a signal is part of the signature when at least half the examples have it
_STOP = set("the a an and or to of in is it i you he she we they that this was be on for at with so but my me "
            "oh uh um like just what no yeah".split())  # fmt: skip


def examples_dir(slug: str) -> Path:
    """Where a creator's viral examples live (videos + one .json of signals each)."""
    if not re.fullmatch(r"[a-z0-9-]{1,80}", slug or ""):
        raise ValueError("Bad creator")
    return paths.data_dir() / "viral" / slug


def _check_creator(slug: str) -> None:
    """The creator must exist (examples belong to a real Creator record)."""
    with session_scope() as s:
        if s.scalars(select(Creator.id).where(Creator.slug == slug)).first() is None:
            raise ValueError(f"No creator {slug!r}")


def add_link(slug: str, url: str) -> dict:
    """Queue a link (TikTok / Reels / Shorts / YouTube …) to download + analyse."""
    _check_creator(slug)
    if not re.match(r"https?://", url or ""):
        raise ValueError("Paste a full link (https://…)")
    name = uuid.uuid4().hex[:10]
    folder = examples_dir(slug)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps({"name": name, "url": url, "status": "queued"}), encoding="utf-8")
    enqueue("viral_example", {"slug": slug, "name": name}, priority=2, max_attempts=2)
    return {"name": name, "status": "queued"}


def add_file(slug: str, file: Path, original_name: str = "") -> dict:
    """Save an uploaded clip and queue its analysis."""
    _check_creator(slug)
    name = uuid.uuid4().hex[:10]
    folder = examples_dir(slug)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(file, folder / f"{name}.mp4")
    meta = {"name": name, "file": original_name or file.name, "status": "queued"}
    (folder / f"{name}.json").write_text(json.dumps(meta), encoding="utf-8")
    enqueue("viral_example", {"slug": slug, "name": name}, priority=2, max_attempts=2)
    return {"name": name, "status": "queued"}


def examples(slug: str) -> list[dict]:
    """Every example of a creator with its measured signals (newest first)."""
    folder = examples_dir(slug)
    if not folder.is_dir():
        return []
    out = []
    for f in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def remove(slug: str, name: str) -> None:
    """Delete one example (video + signals) and rebuild the signature."""
    if not re.fullmatch(r"[a-f0-9]{10}", name or ""):
        raise ValueError("Bad example")
    folder = examples_dir(slug)
    for f in folder.glob(f"{name}.*"):
        f.unlink(missing_ok=True)
    signature(slug)


@job_handler("viral_example")
def example_job(payload: dict) -> None:
    """Job: download (links) + analyse one example, then rebuild the creator's signature."""
    analyse(payload["slug"], payload["name"])
    signature(payload["slug"])


def _download(url: str, folder: Path, name: str) -> Path:
    """yt-dlp download of one short clip (≤ 1080p)."""
    from yt_dlp import YoutubeDL

    from samclips.services.indexer.collect import base_opts

    opts = {**base_opts(), "format": "bv*[height<=1080]+ba/b[height<=1080]/b", "merge_output_format": "mp4",
            "outtmpl": str(folder / f"{name}.%(ext)s"), "socket_timeout": 60, "retries": 5}  # fmt: skip
    with YoutubeDL(opts) as ydl:
        ydl.download([url])
    found = sorted(folder.glob(f"{name}.mp4"))
    if not found:
        raise PermanentError("The link didn't give a video")
    return found[0]


def _save(folder: Path, name: str, meta: dict) -> None:
    """Write an example's signals."""
    (folder / f"{name}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def analyse(slug: str, name: str) -> dict:
    """Measure one example (see the module docstring) and save the signals in <name>.json."""
    folder = examples_dir(slug)
    meta_path = folder / f"{name}.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {"name": name}
    try:
        video = folder / f"{name}.mp4"
        if not video.is_file():
            if not meta.get("url"):
                raise PermanentError("The example's video is missing")
            video = _download(meta["url"], folder, name)
        meta.update(measure_signals(video, folder / f"{name}.transcript.json"))
        meta["status"] = "done"
    except Exception as exc:
        meta.update(status="failed", error=str(exc)[:300])
        _save(folder, name, meta)
        raise
    _save(folder, name, meta)
    return meta


def measure_signals(video: Path, transcript_out: Path) -> dict:
    """The second-by-second signals of one clip → the summary numbers kept for the signature."""
    from samclips.core import ffmpeg
    from samclips.services.audio.energy import measure as measure_energy
    from samclips.services.transcribe import service as whisper
    from samclips.services.vision import motion as motion_mod

    info = ffmpeg.probe(video)
    energy = measure_energy(video)
    mot = motion_mod.measure(video)
    words = whisper.transcribe(video, transcript_out).words if info.has_audio else []
    faces = _face_sizes(video, info)
    return signals_from(info.duration, energy.db, energy.centroid, mot.values, words, faces, hop=energy.hop)


def _face_sizes(video: Path, info) -> list[tuple[float, float]]:  # noqa: ANN001 - VideoInfo
    """(time, width of the biggest face) twice a second."""
    from samclips.services.vision.faces import FaceDetector
    from samclips.services.vision.frames import read_frames

    det = FaceDetector()
    out = []
    for t, frame in read_frames(video, info, 0, info.duration, fps=2):
        found = det.detect(frame)
        out.append((t, found[0].w if found else 0.0))
    return out


def signals_from(
    duration: float,
    db: list[float],
    centroid: list[float],
    motion: list[float],
    words: list,  # transcribe.schemas.Word
    faces: list[tuple[float, float]],
    hop: float = 0.5,
) -> dict:
    """Pure maths (tested on its own): find the peak and describe it."""
    n = min(len(db), len(motion)) if motion else len(db)
    if n == 0:
        return {"duration": round(duration, 1), "peak_sec": None}
    d = np.array(db[:n], dtype=float)
    m = np.array(motion[:n], dtype=float) if motion else np.zeros(n)

    def z(v: np.ndarray) -> np.ndarray:
        sd = float(v.std())
        return (v - float(v.mean())) / sd if sd > 1e-9 else np.zeros_like(v)

    combined = np.convolve(z(d) + z(m), np.ones(2) / 2, mode="same")  # loud AND moving, over ~1 s
    i = int(np.argmax(combined))
    peak = i * hop
    lo, hi = max(0, i - 2), min(n, i + 3)
    loud_jump = float(d[lo:hi].max() - np.median(d))
    med_m = float(np.median(m))
    motion_ratio = float(m[lo:hi].max() / med_m) if med_m > 1e-6 else (10.0 if m[lo:hi].max() > 1 else 1.0)
    screaming = bool(centroid and np.mean(centroid[lo:hi]) >= 1500 and loud_jump >= LOUD_JUMP_DB)
    before = d[max(0, i - 3) : max(0, i - 1)]
    silence_before = bool(before.size and float(before.mean()) <= float(np.median(d)) - 6)
    near = [w for w in words if peak - 2.0 <= w.start <= peak + 1.0]
    before_words = " ".join(w.text for w in words if peak - 4.0 <= w.start < peak)
    face_at = [w for t, w in faces if abs(t - peak) <= 1.0]
    return {
        "duration": round(duration, 1),
        "peak_sec": round(peak, 1),
        "peak_share": round(peak / duration, 2) if duration else None,
        "loud_jump_db": round(loud_jump, 1),
        "screaming": screaming,
        "silence_before": silence_before,
        "motion_ratio": round(motion_ratio, 1),
        "face_size": round(max(face_at), 2) if face_at else 0.0,
        "words_at_peak": " ".join(w.text for w in near)[:200],
        "question_before": "?" in before_words,
    }


def signature(slug: str) -> dict | None:
    """Rebuild the creator's viral signature from all analysed examples (None = no examples yet)."""
    done = [e for e in examples(slug) if e.get("status") == "done" and e.get("peak_sec") is not None]
    if not done:
        sig = None
    else:
        k = len(done)

        def share(cond) -> float:  # noqa: ANN001 - predicate
            return round(sum(1 for e in done if cond(e)) / k, 2)

        words = Counter(
            w for e in done for w in re.findall(r"[a-z']{3,}", (e.get("words_at_peak") or "").lower()) if w not in _STOP
        )
        sig = {
            "examples": k,
            "peak_sec": round(statistics.median(e["peak_sec"] for e in done), 1),
            "peak_share": round(statistics.median(e.get("peak_share") or 0 for e in done), 2),
            "loud_jump": share(lambda e: (e.get("loud_jump_db") or 0) >= LOUD_JUMP_DB),
            "screaming": share(lambda e: e.get("screaming")),
            "big_movement": share(lambda e: (e.get("motion_ratio") or 0) >= MOTION_RATIO),
            "close_face": share(lambda e: (e.get("face_size") or 0) >= CLOSE_FACE),
            "silence_before": share(lambda e: e.get("silence_before")),
            "question_before": share(lambda e: e.get("question_before")),
            "peak_words": [w for w, c in words.most_common(8) if c >= 2 or k == 1],
        }
    with session_scope() as s:
        c = s.scalars(select(Creator).where(Creator.slug == slug)).first()
        if c is not None:
            c.viral_signature = sig
    return sig


def saved_signature(slug: str | None) -> dict | None:
    """The stored signature of a creator (None = none yet)."""
    if not slug:
        return None
    with session_scope() as s:
        c = s.scalars(select(Creator).where(Creator.slug == slug)).first()
        return dict(c.viral_signature) if c and c.viral_signature else None


def wants_motion(slug: str | None) -> bool:
    """Is big movement part of this creator's signature (→ measure movement in new footage)?"""
    sig = saved_signature(slug)
    return bool(sig and sig.get("big_movement", 0) >= SIGNAL_SHARE)


def signature_text(slug: str | None) -> str | None:
    """The signature as plain sentences for Claude (None = no examples yet)."""
    sig = saved_signature(slug)
    if not sig:
        return None
    k = sig["examples"]
    parts = [f"From {k} viral clip(s) you handed in: the peak comes at ~{sig['peak_sec']:.0f} s "
             f"(~{sig['peak_share']:.0%} into the clip) — build-up that short"]  # fmt: skip
    named = [("a sudden loudness jump", "loud_jump"), ("screaming / yelling", "screaming"),
             ("big body movement (jumping, running, falling)", "big_movement"),
             ("the face close to the camera", "close_face"), ("a beat of silence right before", "silence_before"),
             ("a question right before the peak", "question_before")]  # fmt: skip
    for label, key in named:
        if sig.get(key, 0) >= SIGNAL_SHARE:
            parts.append(f"{label} ({sig[key]:.0%} of them)")
    if sig.get("peak_words"):
        parts.append("words at the peak: " + ", ".join(f'"{w}"' for w in sig["peak_words"]))
    return "## Viral signature\n- " + "\n- ".join(parts) + "\n- Prefer moments with the same pattern."
