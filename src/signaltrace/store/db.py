"""Database engine and session helpers."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from signaltrace.store.models import Base


def create_db_engine(db_url: str) -> Engine:
    """Create a SQLAlchemy engine for SQLite or PostgreSQL."""
    connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
    return create_engine(db_url, future=True, connect_args=connect_args)


def get_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a configured sessionmaker."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db(engine: Engine) -> None:
    """Create all tables in the target database (for tests and local bootstrap)."""
    Base.metadata.create_all(engine)
