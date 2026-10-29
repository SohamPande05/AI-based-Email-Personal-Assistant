from pathlib import Path

from sqlalchemy.engine import make_url

from app.db.session import get_database_url


def test_database_url_uses_configured_sqlite_file(monkeypatch, tmp_path):
    database_path = tmp_path / "nested" / "assistant.db"
    monkeypatch.setenv("SQLITE_DATABASE_PATH", str(database_path))
    monkeypatch.setenv("DATABASE_URL", "postgresql://not-used")

    database_url = get_database_url()

    parsed_url = make_url(database_url)
    assert parsed_url.drivername == "sqlite"
    assert Path(parsed_url.database) == database_path
    assert database_path.parent.is_dir()
