"""Database engine and session handling."""
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """Parent class for all tables. Alembic reads `Base.metadata`."""


def get_db() -> Iterator[Session]:
    """FastAPI dependency: open one database session per request.

    The session is always closed when the request ends, even on errors.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
