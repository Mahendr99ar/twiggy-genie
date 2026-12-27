"""Database connection. SQLite locally, Postgres (Neon) in production."""
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from . import config


class Base(DeclarativeBase):
    pass


if config.DATABASE_URL.startswith("sqlite"):
    engine = create_engine(config.DATABASE_URL, connect_args={"check_same_thread": False, "timeout": 15})

    @event.listens_for(engine, "connect")
    def _sqlite_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
else:
    # pool_pre_ping: Neon closes idle connections, so test one before using it.
    engine = create_engine(config.DATABASE_URL, pool_pre_ping=True, pool_size=5, pool_recycle=280,
                           connect_args={"prepare_threshold": None})  # safe with Neon's connection pooler

# expire_on_commit=False keeps loaded objects readable after the session closes.
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db():
    """FastAPI dependency: one session per request."""
    with SessionLocal() as db:
        yield db
