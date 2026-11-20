"""
indexer/service.py — run a full Viral Index for one creator or niche.

    run_index("creator", "ishowspeed", channel="@IShowSpeed", query="ishowspeed gta 6")

Steps: collect + score → download the selected Shorts → measure each → contact sheets →
Claude judges visuals → compare groups → Claude writes layer + playbook → save → clean up.
Downloaded Shorts are deleted at the end (we keep the style data, never the videos).
"""

import json
import logging
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

from samclips import paths
from samclips.services.indexer import analyze, collect, learn
from samclips.services.styles import store

log = logging.getLogger(__name__)

# Minimum analysed Shorts per group before anything is learned/saved
MIN_PER_GROUP = 6


def playbook_path(kind: str, name: str) -> Path:
    """Where the playbook for a creator/niche is stored."""
    return paths.data_dir() / "playbooks" / kind / f"{store._slug(name)}.md"


def load_playbook(kind: str, name: str | None) -> str | None:
    """The saved playbook text, or None."""
    if not name:
        return None
    path = playbook_path(kind, name)
    return path.read_text(encoding="utf-8") if path.exists() else None


def run_index(
    kind: str,
    name: str,
    *,
    channel: str | None = None,
    query: str | None = None,
    days: int = 60,
    viral_n: int = 15,
    normal_n: int = 15,
    max_details: int = 45,
    keep_videos: bool = False,
) -> dict:
    """
    Run the Viral Index and return a summary dict (also saved as summary.json).

    Stays inside YouTube's rate limits (see RATE BUDGET in indexer/collect.py): at most
    `max_details` video lookups, one at a time, and a clean stop if YouTube blocks us.
    """
    if kind not in store.KINDS:
        raise ValueError(f"kind must be one of {store.KINDS}")
    if not channel and not query:
        raise ValueError("Give a channel (e.g. @IShowSpeed) and/or a search query")

    # Folder for this run's raw data
    run_dir = paths.data_dir() / "index" / f"{kind}_{store._slug(name)}" / datetime.now(UTC).strftime("%Y%m%d_%H%M")
    video_dir = run_dir / "videos"
    video_dir.mkdir(parents=True, exist_ok=True)

    try:
        return _run(kind, name, channel, query, days, viral_n, normal_n, max_details, keep_videos, run_dir, video_dir)
    except collect.YouTubeBlocked as exc:
        # Clean, explained stop — retrying right away would only extend the block
        shutil.rmtree(video_dir, ignore_errors=True)
        raise RuntimeError(
            "YouTube is rate-limiting this PC ('Sign in to confirm you're not a bot'). Nothing was saved. "
            "Wait ~1 hour and run again, or set SAMCLIPS_YTDLP_COOKIES_BROWSER to use a logged-in "
            "browser profile (≈2000 videos/hour instead of ≈300)."
        ) from exc


def _run(
    kind: str,
    name: str,
    channel: str | None,
    query: str | None,
    days: int,
    viral_n: int,
    normal_n: int,
    max_details: int,
    keep_videos: bool,
    run_dir: Path,
    video_dir: Path,
) -> dict:
    """The actual index run (wrapped by run_index for clean rate-limit handling)."""
    # --- 1+2. Cheap listing → choose ≤ max_details videos → details → score → groups ---
    entries = collect.list_entries(channel, query)
    candidates, infos = collect.fetch_details(collect.pick_for_details(entries, max_details))
    scored = collect.score(candidates, days)
    viral, normal = collect.select_groups(scored, viral_n, normal_n)
    _dump(run_dir / "candidates.json", [c.to_dict() for c in scored])
    log.info(
        "Index %s:%s — %d viral, %d normal selected from %d recent Shorts",
        kind,
        name,
        len(viral),
        len(normal),
        len(scored),
    )
    # Stop BEFORE downloading if the groups can't reach the minimum (otherwise every download is
    # wasted and nothing gets saved). Found in a real run: 5 viral / 9 normal from 19 recent Shorts.
    if len(viral) < MIN_PER_GROUP or len(normal) < MIN_PER_GROUP:
        raise RuntimeError(
            f"Not enough data (viral={len(viral)}, normal={len(normal)}, need {MIN_PER_GROUP} each) — "
            "nothing downloaded. Try more --days or a broader --query."
        )

    # --- 3. Download + measure each selected Short ---
    fingerprints: list[analyze.Fingerprint] = []
    videos: dict[str, Path] = {}
    failed: list[collect.Candidate] = []
    # Pass 1 = everything; pass 2 = one retry of downloads that failed (network timeouts),
    # after a short pause. Same videos and saved details → no extra YouTube lookups.
    for attempt, todo in enumerate([viral + normal, failed]):
        if attempt == 1 and todo:
            log.info("Retrying %d failed download(s) in 30 s", len(todo))
            time.sleep(30)
        for c in list(todo):
            # Re-use the fetched details → no second lookup of this video
            video = analyze.download_short(c, video_dir, infos.get(c.id))
            if video is None:
                if attempt == 0:
                    failed.append(c)
                continue
            try:
                fingerprints.append(analyze.measure(c, video, video_dir))
                videos[c.id] = video
            except Exception:
                log.exception("Could not measure %s — skipped", c.id)

    # Safety: never write a style from too little data (it would override good built-in layers)
    got_viral = sum(f.group == "viral" for f in fingerprints)
    got_normal = sum(f.group == "normal" for f in fingerprints)
    if got_viral < MIN_PER_GROUP or got_normal < MIN_PER_GROUP:
        raise RuntimeError(
            f"Only {got_viral} viral / {got_normal} normal Shorts could be downloaded (need {MIN_PER_GROUP} each). "
            "Usually a slow/unstable connection (see 'Download failed' lines) — try again later. "
            "Nothing was saved."
        )

    # --- 4. Contact sheets → Claude describes captions/layout (8 Shorts per call) ---
    numbered = list(enumerate(fingerprints, start=1))
    for start in range(0, len(numbered), analyze.CLIPS_PER_SHEET):
        batch = numbered[start : start + analyze.CLIPS_PER_SHEET]
        sheet = analyze.build_sheet([(n, videos[fp.id]) for n, fp in batch], run_dir / f"sheet_{start // 8 + 1}.jpg")
        visuals = analyze.judge_visuals(sheet, [n for n, _ in batch])
        for n, fp in batch:
            fp.visual = visuals.get(n, {})
    _dump(run_dir / "fingerprints.json", [fp.to_dict() for fp in fingerprints])

    # --- 5. Compare groups, Claude writes the layer + playbook ---
    stats = learn.aggregate(fingerprints)
    _dump(run_dir / "stats.json", stats)
    out = learn.write_outputs(kind, name, stats, fingerprints)

    # Clip length range goes into the layer too (the pipeline uses it when picking moments)
    layer = out["layer"]
    # Guard: a learned layer may restyle captions/hook, but never switch them OFF. Clip accounts
    # need captions + a hook text (campaigns expect them), even when the creator's own edited
    # uploads use neither. Real run: Speed's own Shorts (no captions) taught "captions off".
    layer.setdefault("captions", {})["mode"] = "word_by_word"
    layer.setdefault("hook", {})["show"] = True
    lengths = sorted(out.get("target_clip_seconds") or [])
    if len(lengths) == 2 and 5 <= lengths[0] < lengths[1] <= 90:
        layer["clip_min_sec"], layer["clip_max_sec"] = lengths
    layer_file = store.save_layer(kind, name, layer)

    pb_file = playbook_path(kind, name)
    pb_file.parent.mkdir(parents=True, exist_ok=True)
    pb_file.write_text(out["playbook"].strip() + "\n", encoding="utf-8")

    # --- 6. Clean up downloaded videos (style data stays) ---
    if not keep_videos:
        shutil.rmtree(video_dir, ignore_errors=True)

    summary = {
        "kind": kind,
        "name": name,
        "analysed": len(fingerprints),
        "viral": len([f for f in fingerprints if f.group == "viral"]),
        "normal": len([f for f in fingerprints if f.group == "normal"]),
        "layer_file": str(layer_file),
        "playbook_file": str(pb_file),
        "run_dir": str(run_dir),
        "layer": layer,
        "playbook": out["playbook"],
    }
    _dump(run_dir / "summary.json", summary)
    return summary


def _dump(path: Path, data: object) -> None:
    """Write pretty JSON."""
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- background job


def _register_job() -> None:
    """Register the `index_run` job (imported lazily so the indexer stays optional for the worker)."""
    from samclips.core.jobs import job_handler

    @job_handler("index_run")
    def index_job(payload: dict) -> None:
        """Run a Viral Index in the background (e.g. scheduled at night: light on YouTube)."""
        from samclips.services.notify import messages
        from samclips.services.notify.telegram import notify

        summary = run_index(
            payload["kind"], payload["name"], channel=payload.get("channel"), query=payload.get("query"),
            days=int(payload.get("days", 60)), viral_n=int(payload.get("viral", 12)),
            normal_n=int(payload.get("normal", 12)),
        )  # fmt: skip
        notify(messages.build("📚", f"Style learned: {payload['kind']} {payload['name']}",
                              facts=[("🎬", f"{summary['analysed']} Shorts analysed "
                                            f"({summary['viral']} viral / {summary['normal']} normal)")],
                              note="New clips of this niche use the learned style + playbook."))  # fmt: skip


_register_job()
