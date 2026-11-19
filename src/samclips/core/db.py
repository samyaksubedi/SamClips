"""
core/db.py — SQLite database connection + session helpers.

We use SQLite (a single file, no server) in WAL mode, which lets the API and the
background worker read/write at the same time without "database is locked" errors.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from samclips import paths


class Base(DeclarativeBase):
    """Parent class for every database table (see core/models.py)."""


# Lazily-created engine + session factory (created on first use, after .env is loaded)
_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    """Create (once) and return the SQLAlchemy engine for the SQLite file."""
    global _engine, _SessionLocal
    if _engine is None:
        # Make sure the db folder exists before SQLite tries to create the file
        paths.ensure_dirs()

        # check_same_thread=False → FastAPI may use the connection from different threads
        _engine = create_engine(
            f"sqlite:///{paths.db_path()}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )

        # Every new connection: turn on WAL mode + foreign keys + a sane sync level
        @event.listens_for(_engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _record) -> None:  # noqa: ANN001
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

        # Session factory bound to this engine
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def init_db() -> None:
    """Create missing tables and add missing columns (simple auto-migration; Alembic later)."""
    # Import models so their tables are registered on Base.metadata before create_all
    from samclips.core import models  # noqa: F401

    engine = get_engine()
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)


def _add_missing_columns(engine: Engine) -> None:
    """
    When a model gains a new column, add it to the existing SQLite table.

    Only ADDING nullable columns is handled (that's all we need so far); existing data is untouched.
    """
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            # Columns that already exist in the database file
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table.name})")}
            for column in table.columns:
                if column.name not in existing:
                    col_type = column.type.compile(dialect=engine.dialect)
                    conn.exec_driver_sql(f"ALTER TABLE {table.name} ADD COLUMN {column.name} {col_type}")


@contextmanager
def session_scope() -> Iterator[Session]:
    """
    Open a DB session, commit if the block succeeds, roll back if it raises.

    Usage:
        with session_scope() as s:
            s.add(obj)
    """
    # Ensure the engine/session factory exist
    get_engine()
    assert _SessionLocal is not None
    session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        # Undo partial changes so the DB stays consistent
        session.rollback()
        raise
    finally:
        session.close()
