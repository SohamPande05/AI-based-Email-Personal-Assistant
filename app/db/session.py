"""SQLite engine and session configuration."""

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.orm import Session, sessionmaker

load_dotenv()

# converts the configured path in a SQLite connection URL.
def get_database_url() -> str:
    """Return the configured database URL or the local SQLite URL."""
    configured_url = os.getenv("DATABASE_URL")
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    if configured_url:
        database_url = make_url(configured_url)
        if database_url.get_backend_name() == "postgresql":
            database_url = database_url.set(drivername="postgresql+psycopg")
        if app_env == "production" and database_url.get_backend_name() != "postgresql":
            raise ValueError("Production requires a PostgreSQL DATABASE_URL.")
        return database_url.render_as_string(hide_password=False)

    if app_env == "production":
        raise ValueError("Production requires a PostgreSQL DATABASE_URL.")

    # Relative overrides are resolved from the project root, not the caller's directory.
    database_path = Path(
        os.getenv(
            "SQLITE_DATABASE_PATH",
            str(Path(__file__).resolve().parents[2] / "data" / "email_assistant.db"),
        )
    ).expanduser()
    if not database_path.is_absolute():
        database_path = Path(__file__).resolve().parents[2] / database_path
    database_path.parent.mkdir(parents=True, exist_ok=True)
    return URL.create("sqlite", database=str(database_path)).render_as_string(
        hide_password=False
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    # Reuse one engine so SQLAlchemy can manage the application's connections.
    return create_engine(get_database_url(), pool_pre_ping=True)


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    # Bind sessions to the shared engine and keep committed objects readable.
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def clear_database_caches() -> None:
    """Clear cached engine/session configuration, primarily for tests."""
    # Clear the factory before the engine it depends on.
    get_session_factory.cache_clear()
    get_engine.cache_clear()
