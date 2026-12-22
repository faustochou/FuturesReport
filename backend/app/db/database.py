"""
SQLAlchemy database engine + session factory.

URL priority:
  1. DATABASE_URL env var (PostgreSQL in production)
  2. SQLite under USER_DATA_DIR or uploads/ (source-code / dev fallback)
"""

import os
from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from ..config import Config


class Base(DeclarativeBase):
    pass


_engine = None
_SessionLocal = None


def _resolve_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        # Heroku / some providers emit postgres:// which SQLAlchemy 2 rejects
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        return url

    # Default: SQLite file alongside users.json.
    # Config.DATA_FOLDER already resolves USER_DATA_DIR -> UPLOAD_FOLDER, so this
    # stays in sync with the single UPLOAD_FOLDER-derived path logic instead of
    # duplicating it here.
    data_dir = Config.DATA_FOLDER
    os.makedirs(data_dir, exist_ok=True)
    return f"sqlite:///{os.path.join(data_dir, 'futuresreport.db')}"


def init_engine():
    global _engine, _SessionLocal

    url = _resolve_database_url()
    connect_args = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    _engine = create_engine(
        url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )

    # Enable WAL mode for SQLite to reduce lock contention under Flask threads
    if url.startswith("sqlite"):
        @event.listens_for(_engine, "connect")
        def set_wal(dbapi_conn, _):
            dbapi_conn.execute("PRAGMA journal_mode=WAL")
            dbapi_conn.execute("PRAGMA synchronous=NORMAL")

    _SessionLocal = sessionmaker(bind=_engine, autocommit=False, autoflush=False)
    return _engine


def get_engine():
    global _engine
    if _engine is None:
        init_engine()
    return _engine


def _get_session_factory():
    global _SessionLocal
    if _SessionLocal is None:
        init_engine()
    return _SessionLocal


@contextmanager
def get_db() -> Generator[Session, None, None]:
    """Context manager that provides a transactional database session."""
    session: Session = _get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def create_tables() -> None:
    """Create all tables that don't yet exist (idempotent)."""
    from . import models  # noqa: F401 – ensure models are registered
    Base.metadata.create_all(bind=get_engine())


def seed_subscription_tiers() -> None:
    """Insert any missing default subscription tier (idempotent, per row).

    `desktop` is the only plan open for purchase. lite / premium / pro are kept
    so existing subscriptions keep their FK target, but are closed to new
    purchases (see alembic 008). Rows that already exist are never modified,
    so admin edits survive restarts.
    """
    from .models import SubscriptionTier
    from datetime import datetime
    from sqlalchemy import select

    defaults = [
        ("desktop", "Desktop", True, {"desktop_license": True, "report_export": True}),
        ("lite", "Lite", False, {"report_export": True}),
        ("premium", "Premium", False, {"report_export": True, "platform_models": True}),
        ("pro", "Pro", False, {}),
    ]
    with get_db() as db:
        existing = set(db.execute(select(SubscriptionTier.tier_code)).scalars().all())
        now = datetime.utcnow()
        for code, name, available, flags in defaults:
            if code in existing:
                continue
            db.add(SubscriptionTier(
                tier_code=code,
                display_name=name,
                is_available=available,
                feature_flags=flags,
                updated_at=now,
            ))


def ping() -> bool:
    """Return True if the database is reachable."""
    try:
        with get_db() as db:
            db.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
