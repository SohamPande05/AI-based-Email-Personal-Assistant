from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import (
    AnalysisRecord,
    EmailRecord,
    ProcessingAttemptRecord,
    ProcessingRunRecord,
    TaskRecord,
)
from app.db.repository import EmailAlreadyProcessing, EmailRepository
from app.models.analysis import ActionItem, EmailAnalysis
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
        action_items=[ActionItem(task="Review the request", deadline="Friday")],
        deadlines=["Friday"],
        events=["Team meeting"],
    )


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
    saved = repo.get_analysis(second_record.id)
    assert saved == make_analysis(email.id)
    repo.record_cached_success(second_run_id)
    repo.finish_run(second_run_id)

    with factory() as session:
        assert len(session.scalars(select(AnalysisRecord)).all()) == 1
        tasks = session.scalars(select(TaskRecord)).all()
        assert len(tasks) == 1
        assert tasks[0].description == "Review the request"
        assert tasks[0].status == "open"
        assert session.get(ProcessingRunRecord, second_run_id).emails_succeeded == 1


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
