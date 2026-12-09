from datetime import date, datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import (
    AnalysisRecord,
    DailyReportHistoryRecord,
    EmailRecord,
    ProcessingAttemptRecord,
    ProcessingRunRecord,
    TaskRecord,
)
from app.db.repository import (
    EmailAlreadyProcessing,
    EmailRepository,
    RepositoryConfigurationError,
    mailbox_key_from_env,
)
from app.models.analysis import ActionItem, DateReference, EmailAnalysis
from app.models.email import Email


@pytest.fixture
def repository():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield EmailRepository(factory), factory
    engine.dispose()


def make_email(message_id: str = "gmail-message-1") -> Email:
    return Email(
        id=message_id,
        sender="sender@example.com",
        subject="A private subject",
        received_at=datetime(2026, 10, 20, 12, tzinfo=timezone.utc),
        body="This body must not be stored in the database.",
    )


def make_analysis(message_id: str) -> EmailAnalysis:
    return EmailAnalysis(
        email_id=message_id,
        summary="A saved summary.",
        category="work",
        is_important=True,
        priority="high",
        action_items=[
            ActionItem(
                task="Review the request",
                deadline="Friday",
                structured_deadline=DateReference(
                    original_phrase="Friday",
                    normalized_date=date(2026, 10, 23),
                    evidence="Please review by Friday.",
                    resolution_status="resolved",
                ),
            )
        ],
        deadlines=["Friday"],
        events=["Team meeting"],
        structured_deadlines=[
            DateReference(
                original_phrase="Friday",
                normalized_date=date(2026, 10, 23),
                evidence="Please review by Friday.",
                resolution_status="resolved",
            )
        ],
        structured_events=[
            DateReference(
                original_phrase="Thursday at 3 PM",
                normalized_datetime=datetime.fromisoformat(
                    "2026-10-22T15:00:00+05:30"
                ),
                evidence="Team meeting on Thursday at 3 PM.",
                resolution_status="resolved",
            )
        ],
    )


def test_postgresql_upserts_compile_for_mailboxes_and_emails():
    engine = create_engine("postgresql+psycopg://assistant:secret@localhost/app")
    factory = sessionmaker(bind=engine)
    repository = EmailRepository(factory)

    with factory() as session:
        mailbox_insert = repository._mailbox_insert(session, "mailbox-a")
        email_insert = repository._insert_for_dialect(
            session,
            EmailRecord,
        ).values(
            mailbox_id=uuid.uuid4(),
            source_message_id="gmail-message-1",
            sender="sender@example.com",
            subject="Subject",
            received_at=datetime.now(timezone.utc),
            status="pending",
            attempt_count=0,
        )
        mailbox_statement = mailbox_insert.on_conflict_do_nothing(
            index_elements=["account_key"]
        )
        email_statement = email_insert.on_conflict_do_update(
            index_elements=["mailbox_id", "source_message_id"],
            set_={"subject": "Updated subject"},
        )

    assert "ON CONFLICT" in str(
        mailbox_statement.compile(dialect=postgresql.dialect())
    )
    assert "ON CONFLICT" in str(
        email_statement.compile(dialect=postgresql.dialect())
    )
    engine.dispose()


def test_start_run_deduplicates_message_ids(repository):
    repo, factory = repository

    run_id, records = repo.start_run("mailbox-a", [make_email(), make_email()])

    assert run_id is not None
    assert list(records) == ["gmail-message-1"]
    with factory() as session:
        rows = session.scalars(select(EmailRecord)).all()
        assert len(rows) == 1
        assert rows[0].status == "pending"
        assert not hasattr(rows[0], "body")


def test_message_id_is_unique_per_mailbox(repository):
    repo, _ = repository

    _, mailbox_a_records = repo.start_run("mailbox-a", [make_email()])
    _, mailbox_b_records = repo.start_run("mailbox-b", [make_email()])

    assert mailbox_a_records["gmail-message-1"].id != (
        mailbox_b_records["gmail-message-1"].id
    )


def test_saved_analysis_is_reused_in_later_run(repository):
    repo, factory = repository
    email = make_email()
    first_run_id, first_records = repo.start_run("mailbox-a", [email])
    record = first_records[email.id]
    attempt_id = repo.mark_processing(first_run_id, record.id)
    assert attempt_id is not None
    repo.mark_processed(first_run_id, record.id, attempt_id, make_analysis(email.id))
    repo.finish_run(first_run_id)

    second_run_id, second_records = repo.start_run("mailbox-a", [email])
    second_record = second_records[email.id]

    assert second_record.status == "processed"
    saved = repo.get_analysis(second_record.id, "mailbox-a")
    assert saved == make_analysis(email.id)
    repo.record_cached_success(second_run_id)
    repo.finish_run(second_run_id)

    with factory() as session:
        assert len(session.scalars(select(AnalysisRecord)).all()) == 1
        tasks = session.scalars(select(TaskRecord)).all()
        assert len(tasks) == 1
        assert tasks[0].description == "Review the request"
        assert tasks[0].status == "open"
        assert saved.structured_deadlines[0].normalized_date == date(2026, 10, 23)
        assert saved.structured_events[0].normalized_datetime.isoformat() == (
            "2026-10-22T15:00:00+05:30"
        )
        assert tasks[0].structured_deadline["normalized_date"] == "2026-10-23"
        assert session.get(ProcessingRunRecord, second_run_id).emails_succeeded == 1


def test_list_saved_analyses_filters_by_mailbox_and_received_day(repository):
    repo, _ = repository
    email = make_email()

    for mailbox_key in ("mailbox-a", "mailbox-b"):
        run_id, records = repo.start_run(mailbox_key, [email])
        record = records[email.id]
        attempt_id = repo.mark_processing(run_id, record.id)
        assert attempt_id is not None
        repo.mark_processed(run_id, record.id, attempt_id, make_analysis(email.id))
        repo.finish_run(run_id)

    saved = repo.list_saved_analyses("mailbox-a", date(2026, 10, 20))
    wrong_day = repo.list_saved_analyses("mailbox-a", date(2026, 10, 21))
    other_mailbox = repo.list_saved_analyses("mailbox-c", date(2026, 10, 20))

    assert len(saved) == 1
    assert saved[0]["email"] == {
        "email_id": email.id,
        "sender": email.sender,
        "subject": email.subject,
        "received_at": email.received_at.isoformat(),
    }
    assert saved[0]["analysis"]["summary"] == "A saved summary."
    assert saved[0]["analysis"]["action_items"][0]["task"] == "Review the request"
    assert wrong_day == []
    assert other_mailbox == []


def test_legacy_rows_without_structured_dates_load_as_unresolved(repository):
    repo, factory = repository
    email = make_email()
    run_id, records = repo.start_run("mailbox-a", [email])
    record = records[email.id]
    attempt_id = repo.mark_processing(run_id, record.id)
    assert attempt_id is not None
    repo.mark_processed(run_id, record.id, attempt_id, make_analysis(email.id))

    with factory.begin() as session:
        analysis = session.scalar(
            select(AnalysisRecord).where(AnalysisRecord.email_id == record.id)
        )
        analysis.structured_deadlines = None
        analysis.structured_events = None
        analysis.tasks[0].structured_deadline = None

    saved = repo.get_analysis(record.id, "mailbox-a")

    assert saved is not None
    assert saved.deadlines == ["Friday"]
    assert saved.events == ["Team meeting"]
    assert saved.structured_deadlines[0].original_phrase == "Friday"
    assert saved.structured_deadlines[0].resolution_status == "unresolved"
    assert saved.structured_events[0].resolution_status == "unresolved"
    assert saved.action_items[0].structured_deadline.resolution_status == "unresolved"


def test_failed_processing_records_status_and_error_type(repository):
    repo, factory = repository
    email = make_email()
    run_id, records = repo.start_run("mailbox-a", [email])
    record = records[email.id]
    attempt_id = repo.mark_processing(run_id, record.id)
    assert attempt_id is not None

    repo.mark_failed(run_id, record.id, attempt_id, ValueError("do not persist details"))
    repo.finish_run(run_id)

    with factory() as session:
        saved_email = session.get(EmailRecord, record.id)
        saved_attempt = session.get(ProcessingAttemptRecord, attempt_id)
        saved_run = session.get(ProcessingRunRecord, run_id)
        assert saved_email.status == "failed"
        assert saved_attempt.status == "failed"
        assert saved_attempt.error_type == "ValueError"
        assert saved_run.status == "partial"
        assert saved_run.emails_failed == 1
        assert "do not persist details" not in str(saved_attempt.error_type)


def test_stale_processing_checkpoint_is_recovered(repository):
    repo, factory = repository
    email = make_email()
    run_id, records = repo.start_run("mailbox-a", [email])
    record = records[email.id]
    attempt_id = repo.mark_processing(run_id, record.id)
    assert attempt_id is not None
    with factory.begin() as session:
        saved_email = session.get(EmailRecord, record.id)
        saved_email.processing_started_at = datetime.now(timezone.utc) - timedelta(minutes=20)

    _, recovered_records = repo.start_run("mailbox-a", [email])

    with factory() as session:
        saved_email = session.get(EmailRecord, record.id)
        saved_attempt = session.get(ProcessingAttemptRecord, attempt_id)
        saved_run = session.get(ProcessingRunRecord, run_id)
        assert recovered_records[email.id].status == "pending"
        assert saved_email.status == "pending"
        assert saved_attempt.status == "interrupted"
        assert saved_run.status == "interrupted"


def test_processing_checkpoint_from_terminal_run_is_recovered_immediately(repository):
    repo, factory = repository
    email = make_email()
    run_id, records = repo.start_run("mailbox-a", [email])
    record = records[email.id]
    attempt_id = repo.mark_processing(run_id, record.id)
    assert attempt_id is not None
    with factory.begin() as session:
        saved_run = session.get(ProcessingRunRecord, run_id)
        saved_run.status = "partial"
        saved_run.finished_at = datetime.now(timezone.utc)

    _, recovered_records = repo.start_run("mailbox-a", [email])

    with factory() as session:
        saved_email = session.get(EmailRecord, record.id)
        saved_attempt = session.get(ProcessingAttemptRecord, attempt_id)
        saved_run = session.get(ProcessingRunRecord, run_id)
        assert recovered_records[email.id].status == "pending"
        assert saved_email.status == "pending"
        assert saved_attempt.status == "interrupted"
        assert saved_run.status == "partial"


def test_finish_run_releases_unfinished_processing_attempt(repository):
    repo, factory = repository
    email = make_email()
    run_id, records = repo.start_run("mailbox-a", [email])
    record = records[email.id]
    attempt_id = repo.mark_processing(run_id, record.id)
    assert attempt_id is not None

    repo.finish_run(run_id)

    with factory() as session:
        saved_email = session.get(EmailRecord, record.id)
        saved_attempt = session.get(ProcessingAttemptRecord, attempt_id)
        saved_run = session.get(ProcessingRunRecord, run_id)
        assert saved_email.status == "pending"
        assert saved_email.processing_started_at is None
        assert saved_attempt.status == "interrupted"
        assert saved_attempt.error_type == "InterruptedProcessing"
        assert saved_run.status == "interrupted"


def test_active_email_cannot_be_claimed_by_another_run(repository):
    repo, factory = repository
    email = make_email()
    first_run_id, records = repo.start_run("mailbox-a", [email])
    record = records[email.id]
    first_attempt_id = repo.mark_processing(first_run_id, record.id)
    assert first_attempt_id is not None
    second_run_id, _ = repo.start_run("mailbox-a", [email])

    with pytest.raises(EmailAlreadyProcessing):
        repo.mark_processing(second_run_id, record.id)

    with factory() as session:
        attempts = session.scalars(select(ProcessingAttemptRecord)).all()
        assert len(attempts) == 1


def test_saved_analyses_are_isolated_by_mailbox_owner(repository):
    repo, _ = repository
    email = make_email()
    first_run_id, first_records = repo.start_run("clerk:user-one", [email])
    second_run_id, second_records = repo.start_run("clerk:user-two", [email])

    for run_id, record_map, summary in (
        (first_run_id, first_records, "User one's private analysis."),
        (second_run_id, second_records, "User two's private analysis."),
    ):
        record = record_map[email.id]
        attempt_id = repo.mark_processing(run_id, record.id)
        assert attempt_id is not None
        analysis = make_analysis(email.id).model_copy(
            update={"summary": summary}
        )
        repo.mark_processed(run_id, record.id, attempt_id, analysis)
        repo.finish_run(run_id)

    first_record = first_records[email.id]
    second_record = second_records[email.id]
    assert repo.get_analysis(first_record.id, "clerk:user-one").summary == (
        "User one's private analysis."
    )
    assert repo.get_analysis(first_record.id, "clerk:user-two") is None
    assert repo.get_analysis(second_record.id, "clerk:user-two").summary == (
        "User two's private analysis."
    )
    assert repo.get_analysis(second_record.id, "clerk:user-one") is None


def test_daily_history_is_mailbox_scoped_and_stores_only_actionable_sections(
    repository,
):
    repo, _ = repository
    today = date(2026, 10, 20)
    repo.start_run("clerk:user-one", [])
    repo.start_run("clerk:user-two", [])
    actionable_data = {
        "important_updates": [{"email_id": "mail-1", "summary": "Update"}],
        "priority_emails": [],
        "action_items": [{"email_id": "mail-1", "task": "Review"}],
        "deadlines": [],
        "events": [],
        "email_summaries": [{"email_id": "mail-1", "summary": "Private detail"}],
    }

    repo.save_daily_history(
        "clerk:user-one",
        today,
        "completed",
        1,
        actionable_data,
    )
    repo.save_daily_history(
        "clerk:user-two",
        today,
        "partial",
        0,
        actionable_data,
    )

    assert repo.list_daily_history("clerk:user-one") == [
        {"date": today.isoformat(), "status": "completed", "total_emails": 1}
    ]
    assert repo.get_daily_history("clerk:user-two", today) == {
        "date": today.isoformat(),
        "status": "partial",
        "total_emails": 0,
        "report": {
            "important_updates": actionable_data["important_updates"],
            "priority_emails": [],
            "action_items": actionable_data["action_items"],
            "deadlines": [],
            "events": [],
        },
    }
    assert repo.get_daily_history("clerk:user-one", date(2026, 10, 19)) is None


def test_retention_purges_history_and_analyses_outside_seven_days(repository):
    repo, factory = repository
    today = date(2026, 10, 20)
    oldest_retained = today - timedelta(days=6)
    report_data = {
        "important_updates": [],
        "priority_emails": [],
        "action_items": [],
        "deadlines": [],
        "events": [],
    }
    record_ids = {}

    for email_id, created_at in (
        (
            "oldest-retained",
            datetime(2026, 10, 14, 23, 59, tzinfo=timezone.utc),
        ),
        (
            "expired",
            datetime(2026, 10, 13, 23, 59, tzinfo=timezone.utc),
        ),
        (
            "actively-processing",
            datetime(2026, 10, 13, 23, 59, tzinfo=timezone.utc),
        ),
    ):
        email = make_email(email_id)
        run_id, records = repo.start_run("mailbox-a", [email])
        record = records[email_id]
        attempt_id = repo.mark_processing(run_id, record.id)
        assert attempt_id is not None
        repo.mark_processed(run_id, record.id, attempt_id, make_analysis(email_id))
        repo.finish_run(run_id)
        with factory.begin() as session:
            analysis = session.scalar(
                select(AnalysisRecord).where(AnalysisRecord.email_id == record.id)
            )
            analysis.created_at = created_at
            saved_email = session.get(EmailRecord, record.id)
            if email_id == "actively-processing":
                saved_email.status = "processing"
        record_ids[email_id] = record.id

    for history_date in (today, oldest_retained, today - timedelta(days=7)):
        repo.save_daily_history(
            "mailbox-a",
            history_date,
            "completed",
            1,
            report_data,
        )

    result = repo.purge_expired_data(today)

    assert result == {"history": 1, "analyses": 1}
    with factory() as session:
        retained = session.get(EmailRecord, record_ids["oldest-retained"])
        expired = session.get(EmailRecord, record_ids["expired"])
        active = session.get(EmailRecord, record_ids["actively-processing"])
        assert retained.status == "processed"
        assert expired.status == "pending"
        assert expired.processed_at is None
        assert active.status == "processing"
        assert session.scalar(
            select(AnalysisRecord).where(
                AnalysisRecord.email_id == record_ids["oldest-retained"]
            )
        ) is not None
        assert session.scalar(
            select(AnalysisRecord).where(
                AnalysisRecord.email_id == record_ids["expired"]
            )
        ) is None
        assert session.scalar(
            select(AnalysisRecord).where(
                AnalysisRecord.email_id == record_ids["actively-processing"]
            )
        ) is not None
        assert len(session.scalars(select(TaskRecord)).all()) == 2
        history_dates = set(
            session.scalars(
                select(DailyReportHistoryRecord.report_date)
            ).all()
        )
        assert history_dates == {today, oldest_retained}


def test_run_cannot_claim_email_record_from_another_mailbox(repository):
    repo, factory = repository
    email = make_email()
    first_run_id, _ = repo.start_run("clerk:user-one", [])
    _, second_records = repo.start_run("clerk:user-two", [email])
    second_record = second_records[email.id]

    with pytest.raises(RuntimeError, match="another mailbox"):
        repo.mark_processing(first_run_id, second_record.id)

    with factory() as session:
        assert session.get(EmailRecord, second_record.id).status == "pending"
        assert session.scalars(select(ProcessingAttemptRecord)).all() == []


@pytest.mark.parametrize(
    ("app_env", "auth_mode"),
    [
        ("production", "development"),
        ("development", "clerk"),
    ],
)
def test_environment_mailbox_key_requires_verified_owner_in_web_mode(
    monkeypatch,
    app_env,
    auth_mode,
):
    monkeypatch.delenv("MAILBOX_KEY", raising=False)
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("AUTH_MODE", auth_mode)

    with pytest.raises(RepositoryConfigurationError, match="verified user identity"):
        mailbox_key_from_env()


def test_environment_mailbox_key_defaults_only_in_local_development(monkeypatch):
    monkeypatch.delenv("MAILBOX_KEY", raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "development")

    assert mailbox_key_from_env() == "default"
