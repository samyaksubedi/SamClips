"""
render/sync_check.py — measure how well a rendered clip's captions match the voice (PLAN 2e, step 8).

    report = check_clip(clip_dir)      # → {"groups": 23, "median": 0.04, "p95": 0.11, "worst": [...]}

How: take the caption words exactly as burned in (captions.ass), force-align them on the FINISHED
clip's own audio (voice isolated), and compare each caption group's show time with when its first
word is actually spoken. Positive = the voice comes after the caption.
Target: |offset| ≤ 0.1 s for 95 % of caption groups.
"""

import re
from pathlib import Path

import numpy as np

from samclips.services.transcribe import align


def _ass_time(t: str) -> float:
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


# The pop/karaoke styles highlight the word being spoken: {...\t(...)}WORD{...reset...}
_HIGHLIGHT = re.compile(r"\\t\([^)]*\)\}([^{]+)\{")


def caption_groups(ass_file: Path) -> list[tuple[float, list[str]]]:
    """
    (show time, [word]) for every spoken word as the captions show it.
    Pop/karaoke lines: the HIGHLIGHTED word, at the line's start (that's when it lights up).
    Plain lines: the line's first word at the line's start. Hook lines are skipped (not speech).
    """
    out: list[tuple[float, list[str]]] = []
    for line in ass_file.read_text(encoding="utf-8").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if parts[3].strip() == "Hook":
            continue
        hit = _HIGHLIGHT.search(parts[9])
        if hit:
            word = hit.group(1).strip()
        else:
            text = re.sub(r"\{[^}]*\}", "", parts[9]).replace("\\N", " ").split()
            word = text[0] if text else ""
        if align._normalise(word):
            out.append((_ass_time(parts[1]), [word]))
    return out


def check_clip(clip_dir: Path) -> dict:
    """Measure caption ↔ voice offsets for one rendered clip."""
    groups = caption_groups(clip_dir / "captions.ass")
    if len(groups) < 2:
        return {"groups": len(groups), "error": "too few caption groups"}
    clip = clip_dir / "clip.mp4"
    texts = [w for _, ws in groups for w in ws]
    duration = float(groups[-1][0]) + 10
    audio = align._load_audio(clip, 0.0, duration, isolate_voice=True)
    with align._lock:
        times = align._align(texts, audio)
    offsets = []
    k = 0
    for show, ws in groups:
        first = times[k]
        k += len(ws)
        if first is not None:
            offsets.append((show, first[0] - show))
    values = np.array([abs(o) for _, o in offsets])
    return {
        "groups": len(offsets),
        "median": round(float(np.median(values)), 3),
        "p95": round(float(np.percentile(values, 95)), 3),
        "within_0_1s": round(float((values <= 0.1).mean() * 100), 1),
        "worst": sorted(((round(t, 1), round(o, 2)) for t, o in offsets), key=lambda x: -abs(x[1]))[:5],
    }
