"""
tests/test_live.py — channel parsing and the recorder's timeline (no network, fake segment files).
"""

import json
import os
import time
from pathlib import Path

import pytest

from samclips.services.live.chat import ChatMessage
from samclips.services.live.platforms import parse_channel
from samclips.services.live.recorder import Recorder


@pytest.mark.parametrize(
    ("text", "platform", "handle", "live_url"),
    [
        ("https://www.twitch.tv/KaiCenat", "twitch", "kaicenat", "https://www.twitch.tv/kaicenat"),
        ("twitch:jynxzi", "twitch", "jynxzi", "https://www.twitch.tv/jynxzi"),
        (
            "https://www.youtube.com/@IShowSpeed/live",
            "youtube",
            "@IShowSpeed",
            "https://www.youtube.com/@IShowSpeed/live",
        ),
        ("youtube:LofiGirl", "youtube", "@LofiGirl", "https://www.youtube.com/@LofiGirl/live"),
        ("https://kick.com/adinross", "kick", "adinross", "https://kick.com/adinross"),
    ],
)
def test_parse_channel(text: str, platform: str, handle: str, live_url: str) -> None:
    """Many URL forms normalise to platform + handle + the URL of the current live stream."""
    ch = parse_channel(text)
    assert (ch.platform, ch.handle, ch.live_url) == (platform, handle, live_url)


def test_parse_channel_rejects_unknown() -> None:
    """Unsupported sites raise a clear error."""
    with pytest.raises(ValueError):
        parse_channel("https://example.com/someone")


def _fake_recording(folder: Path, durations: list[float], end_times: list[float]) -> Recorder:
    """Build a Recorder over fake segment files with given durations and last-write times."""
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    t = 0.0
    for i, (dur, end) in enumerate(zip(durations, end_times, strict=True)):
        f = folder / f"seg_p00_{i:04d}.ts"
        f.write_bytes(b"x")
        os.utime(f, (end, end))  # file "last write" = when its last frame aired
        rows.append(f"{f.name},{t:.3f},{t + dur:.3f}")
        t += dur
    (folder / "segments_p00.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    rec = Recorder.__new__(Recorder)
    rec.folder, rec.segment_sec, rec._threads = folder, 600, []
    rec.parts = [{"part": 0, "wall_start": end_times[0] - durations[0]}]
    return rec


def test_timeline_survives_skipped_ad_gap(tmp_path: Path) -> None:
    """
    Two 60 s pieces, but 30 s of ads were skipped between them: the second piece's wall times
    must come from its own write time (not from 'first end + duration').
    """
    now = time.time()
    rec = _fake_recording(tmp_path, [60, 60], [now - 90, now])  # gap of 30 s between them
    (f1, a1, b1), (f2, a2, b2) = rec.segments()
    assert round(b1 - a1) == 60 and round(b2 - a2) == 60
    assert round(a2 - b1) == 30  # the ad gap is visible in wall-clock time


def test_chat_between_converts_to_clip_time(tmp_path: Path) -> None:
    """Chat for a cut window gets times relative to the window start."""
    rec = _fake_recording(tmp_path, [60], [time.time()])
    t0 = 1_800_000_000.0
    lines = [ChatMessage(t=t0 + s, author="a", text=f"m{s}").to_json() for s in (5, 20, 90)]
    (tmp_path / "chat.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    msgs = rec.chat_between(t0 + 10, t0 + 60)
    assert [(m.text, m.t) for m in msgs] == [("m20", 10.0)]
    assert json.loads(lines[0])["m"] == "m5"


def test_video_links_are_recognised_as_videos_not_channels() -> None:
    """watch?v= / youtu.be / live/ID links go through the channel lookup, channel links don't."""
    from samclips.services.live.platforms import _YT_VIDEO

    for url in (
        "https://www.youtube.com/watch?v=hwSg39yIBGU",
        "https://youtu.be/hwSg39yIBGU",
        "https://www.youtube.com/live/hwSg39yIBGU",
    ):
        assert _YT_VIDEO.search(url)
    for url in ("https://www.youtube.com/@IShowSpeed", "https://www.youtube.com/@IShowSpeed/live"):
        assert not _YT_VIDEO.search(url)
