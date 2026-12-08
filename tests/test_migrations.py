import uuid
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.db.repository import EmailRepository


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASE_REVISION = "ebe2cd325bb9"


def test_structured_date_migration_backfills_legacy_phrases_as_unresolved(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "legacy.db"
    monkeypatch.setenv("SQLITE_DATABASE_PATH", str(database_path))
    monkeypatch.setenv("DATABASE_URL", "")
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.config_file_name = None
    command.upgrade(config, BASE_REVISION)

    mailbox_id = uuid.uuid4()
    email_record_id = uuid.uuid4()
    analysis_id = uuid.uuid4()
    task_id = uuid.uuid4()
    now = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
    engine = create_engine(f"sqlite:///{database_path}")
    metadata = MetaData()
    metadata.reflect(engine)
    with engine.begin() as connection:
        connection.execute(
            metadata.tables["mailboxes"].insert().values(
                id=mailbox_id.hex,
                account_key="default",
                created_at=now,
            )
        )
        connection.execute(
            metadata.tables["emails"].insert().values(
                id=email_record_id.hex,
                mailbox_id=mailbox_id.hex,
                source_message_id="legacy-message",
                sender="sender@example.com",
                subject="Legacy message",
                received_at=now,
                status="processed",
                attempt_count=1,
                processing_started_at=None,
                processed_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        connection.execute(
            metadata.tables["analyses"].insert().values(
                id=analysis_id.hex,
                email_id=email_record_id.hex,
                summary="Legacy analysis",
                category="work",
                is_important=True,
                priority="high",
                deadlines=["Friday"],
                events=["Team meeting"],
                created_at=now,
            )
        )
        connection.execute(
            metadata.tables["tasks"].insert().values(
                id=task_id.hex,
                position=0,
                analysis_id=analysis_id.hex,
                description="Review the request",
                deadline="Friday",
                status="open",
                created_at=now,
                completed_at=None,
            )
        )
    engine.dispose()

    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{database_path}")
    repository = EmailRepository(sessionmaker(bind=engine, expire_on_commit=False))
    saved = repository.get_analysis(email_record_id, "default")

    assert saved is not None
    assert saved.deadlines == ["Friday"]
    assert saved.events == ["Team meeting"]
    assert saved.structured_deadlines[0].original_phrase == "Friday"
    assert saved.structured_deadlines[0].resolution_status == "unresolved"
    assert saved.structured_events[0].resolution_status == "unresolved"
    structured_deadline = saved.action_items[0].structured_deadline
    assert structured_deadline is not None
    assert structured_deadline.resolution_status == "unresolved"
    assert repository.get_analysis(
        email_record_id,
        "clerk:user_test_123",
    ) is None
    table_names = set(inspect(engine).get_table_names())
    assert "daily_report_history" in table_names
    assert "google_credentials" not in table_names
    engine.dispose()

    command.downgrade(config, BASE_REVISION)

    engine = create_engine(f"sqlite:///{database_path}")
    metadata = MetaData()
    metadata.reflect(engine)
    with engine.connect() as connection:
        legacy_mailbox = connection.execute(
            metadata.tables["mailboxes"].select().where(
                metadata.tables["mailboxes"].c.account_key == "default"
            )
        ).one()
        legacy_analysis = connection.execute(
            metadata.tables["analyses"].select().where(
                metadata.tables["analyses"].c.email_id == email_record_id.hex
            )
        ).one()
    assert legacy_mailbox.account_key == "default"
    assert legacy_analysis.summary == "Legacy analysis"
    assert "daily_report_history" not in metadata.tables
    assert "google_credentials" not in metadata.tables
    engine.dispose()

    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{database_path}")
    repository = EmailRepository(sessionmaker(bind=engine, expire_on_commit=False))
    assert repository.get_analysis(email_record_id, "default") is not None
    assert repository.get_analysis(email_record_id, "clerk:user_test_123") is None
    engine.dispose()
