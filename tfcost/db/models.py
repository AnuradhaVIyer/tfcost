"""SQLAlchemy ORM models for tfcost SQLite database."""

from datetime import datetime

from sqlalchemy import DateTime, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session

from tfcost.config import DB_PATH


class Base(DeclarativeBase):
    pass


class PriceCache(Base):
    """Cached MCP pricing API responses."""
    __tablename__ = "price_cache"

    cache_key: Mapped[str] = mapped_column(String(256), primary_key=True)
    service: Mapped[str] = mapped_column(String(64))
    region: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(Text)          # JSON string
    fetched_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Run(Base):
    """Historical analysis runs (paid tier)."""
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_at: Mapped[datetime] = mapped_column(DateTime)
    path: Mapped[str] = mapped_column(String(512))
    cloud: Mapped[str] = mapped_column(String(16))
    region: Mapped[str] = mapped_column(String(32))
    total_monthly_usd: Mapped[float] = mapped_column()
    result_json: Mapped[str] = mapped_column(Text)


# ── Engine singleton ───────────────────────────────────────────────────────

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(f"sqlite:///{DB_PATH}", echo=False)
        Base.metadata.create_all(_engine)
    return _engine


def get_session() -> Session:
    return Session(get_engine())