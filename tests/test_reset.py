"""tests/test_reset.py — `samclips reset`: clipping data goes, logins / accounts / settings stay."""

from samclips import config, paths
from samclips.core import db
from samclips.core.models import Account, Campaign, Channel
from samclips.services import reset


def test_reset_deletes_data_and_keeps_accounts(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    # A fresh database in the temp folder (never the real one)
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    paths.ensure_dirs()
    db.init_db()
    with db.session_scope() as s:
        ch = Channel(slug="c", name="C")
        s.add(ch)
        s.flush()
        s.add(Account(channel_id=ch.id, platform="tiktok", handle="@c"))
        s.add(Campaign(site="vyro", key="k", title="T", kind="logo", pay_model="cpm", gambling=False, status="open"))
    (tmp_path / "sources" / "1").mkdir(parents=True)
    (tmp_path / "sources" / "1" / "source.mp4").write_bytes(b"x" * 1000)
    (tmp_path / "browser" / "hub").mkdir(parents=True)
    monkeypatch.setattr(reset, "running", lambda: [])

    done = reset.reset()
    with db.session_scope() as s:
        assert s.query(Campaign).count() == 0 and s.query(Account).count() == 1
    assert not any((tmp_path / "sources").iterdir()) and (tmp_path / "browser" / "hub").is_dir()
    assert done["rows"]["campaigns"] == 1 and (tmp_path / "db" / "backups").is_dir()
    db.get_engine().dispose()
    config.get_settings.cache_clear()
