from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from pdv.config import settings


def make_engine(database_url: str | None = None) -> Engine:
    url = database_url or settings.database_url
    sqlite = url.startswith("sqlite")
    connect_args = (
        {"check_same_thread": False, "timeout": 5}
        if sqlite
        else {"connect_timeout": settings.database_connect_timeout_seconds}
    )
    engine = create_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=True,
        pool_size=5 if sqlite else settings.database_pool_size,
        max_overflow=0 if sqlite else settings.database_max_overflow,
    )

    if sqlite:

        @event.listens_for(engine, "connect")
        def configure_sqlite(dbapi_connection: object, _connection_record: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=FULL")
            cursor.close()

    return engine


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
