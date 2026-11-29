"""
tests/test_footage_links.py — more footage links: Drive folders, Kick VODs, X / TikTok / Instagram posts.
"""

from types import SimpleNamespace

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Job, Source
from samclips.services import pipeline
from samclips.services.ingest import service as ingest
from samclips.services.scout import campaign_clips

FOLDER = "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOp?usp=sharing"


@pytest.fixture
def temp(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Throw-away data folder + DB; the Drive folder 'lists' 2 videos and a PDF."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    files = [SimpleNamespace(id="vid111111111", path="pack/stream1.mp4"),
             SimpleNamespace(id="doc222222222", path="pack/rules.pdf"),
             SimpleNamespace(id="vid333333333", path="pack/stream2.MOV")]  # fmt: skip
    monkeypatch.setattr("gdown.download_folder", lambda **kw: files if kw.get("skip_download") else None)
    yield
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_drive_folder_lists_only_its_videos(temp) -> None:  # noqa: ANN001
    """Folder → one file link per video (the PDF is left out); single links stay as they are."""
    assert ingest.is_drive_folder(FOLDER) and not ingest.is_drive_folder("https://drive.google.com/file/d/x/view")
    assert ingest.expand(FOLDER) == ["https://drive.google.com/file/d/vid111111111/view",
                                     "https://drive.google.com/file/d/vid333333333/view"]  # fmt: skip
    assert ingest.expand("https://youtu.be/abc") == ["https://youtu.be/abc"]


def test_pasting_a_folder_queues_every_video(temp) -> None:  # noqa: ANN001
    """Make clips with a Drive folder → one video + one job per file, same options."""
    pipeline.queue_source(FOLDER, None, {"niche": "gta"})
    with db.session_scope() as s:
        urls = sorted(src.url for src in s.query(Source).all())
        assert len(urls) == 2 and all("/file/d/vid" in u for u in urls)
        assert s.query(Job).filter(Job.type == "process_source").count() == 2
        ids = [src.id for src in s.query(Source).all()]
    assert all(pipeline.load_options(i)["niche"] == "gta" for i in ids)


def test_campaign_footage_uses_folder_videos_and_new_link_types(temp) -> None:  # noqa: ANN001
    """A campaign's footage folder counts as single videos; Kick / X / TikTok / IG posts are single videos."""
    files = ["https://drive.google.com/file/d/vid111111111/view", "https://drive.google.com/file/d/vid333333333/view"]
    assert campaign_clips.footage_urls([FOLDER], 5) == files
    singles = (
        "https://kick.com/video/0f1e2d3c-aaaa-bbbb-cccc-1234567890ab",
        "https://kick.com/xqc/videos/0f1e2d3c",
        "https://x.com/someone/status/1234567890",
        "https://www.tiktok.com/@a/video/7400000000000000000",
        "https://www.instagram.com/reel/C0abcDEF/",
    )
    for url in singles:
        assert campaign_clips._is_single_video(url), url
    assert not campaign_clips._is_single_video("https://kick.com/xqc")
