from pathlib import Path

from sqlalchemy.engine import make_url

from app.db.session import get_database_url


def test_database_url_uses_configured_sqlite_file(monkeypatch, tmp_path):
    database_path = tmp_path / "nested" / "assistant.db"
    monkeypatch.setenv("SQLITE_DATABASE_PATH", str(database_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    database_url = get_database_url()

    parsed_url = make_url(database_url)
    assert parsed_url.drivername == "sqlite"
    assert Path(parsed_url.database) == database_path
    assert database_path.parent.is_dir()


def test_database_url_uses_postgresql_url(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://assistant:secret@db.example.test/email_assistant?sslmode=require",
    )
    monkeypatch.setenv("APP_ENV", "production")

    parsed_url = make_url(get_database_url())

    assert parsed_url.drivername == "postgresql+psycopg"
    assert parsed_url.username == "assistant"
    assert parsed_url.password == "secret"
    assert parsed_url.query["sslmode"] == "require"


def test_production_requires_postgresql_database_url(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)

    try:
        get_database_url()
    except ValueError as exc:
        assert str(exc) == "Production requires a PostgreSQL DATABASE_URL."
    else:
        raise AssertionError("Production must not silently use local SQLite.")


def test_production_rejects_sqlite_database_url(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'assistant.db'}")

    try:
        get_database_url()
    except ValueError as exc:
        assert str(exc) == "Production requires a PostgreSQL DATABASE_URL."
    else:
        raise AssertionError("Production must not use ephemeral SQLite.")
