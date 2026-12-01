"""Database access with SQLAlchemy Core and plain SQL.

The schema lives in SQL migrations (alembic/versions), so queries are written as SQL
too: one place to read, and full use of Postgres features (tsvector, pgvector, SKIP LOCKED).
"""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Connection

from app.config import settings

engine = create_engine(settings.database_url, pool_size=5, max_overflow=5, pool_pre_ping=True)


def get_db() -> Iterator[Connection]:
    """FastAPI dependency: one transaction per request, committed on success."""
    with engine.begin() as conn:
        yield conn
