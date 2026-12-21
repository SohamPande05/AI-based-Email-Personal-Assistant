import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import sessionmaker

from app import run_pipeline
from app.db.base import Base
from app.db.models import ProcessingRunRecord
from app.db.repository import (
    EmailRepository,
    RepositoryConfigurationError,
    mailbox_key_from_env,
)
from app.models.analysis import EmailAnalysis
from app.models.email import Email
from app.services.ai_agent import EmailAnalysisError
from app.services.email_processor import EmailLoadError
from app.workflows import email_report


@pytest.fixture(autouse=True)
def isolated_sqlite_repository(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    repository = EmailRepository(
        sessionmaker(bind=engine, expire_on_commit=False)
    )
    monkeypatch.setattr(email_report, "create_repository_from_env", lambda: repository)
    monkeypatch.setattr(email_report, "mailbox_key_from_env", lambda: "test-mailbox")
    yield
    engine.dispose()


def make_email(email_id: str = "email-1") -> Email:
    return Email(
        id=email_id,
        sender="sender@example.com",
        subject="Subject",
        received_at=datetime.now(timezone.utc),
        body="Test body",
    )


async def _return_value(value):
    return value


async def _record_load_call(calls, kwargs):
    calls.append(kwargs)
    return []


def test_email_analyses_run_with_bounded_concurrency(monkeypatch):
    emails = [make_email(f"email-{index}") for index in range(7)]
    active = 0
    maximum_active = 0
    reported_ids = []
    generate_daily_report = email_report.generate_daily_report
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _return_value(emails),
    )

    def generate_report(analyses):
        reported_ids.extend(analysis.email_id for analysis in analyses)
        return generate_daily_report(analyses)

    async def analyze(email):
        nonlocal active, maximum_active
        active += 1
        maximum_active = max(maximum_active, active)
        try:
            await asyncio.sleep(0.01)
            return EmailAnalysis(
                email_id=email.id,
                summary="A test analysis.",
                category="work",
                is_important=False,
                priority="low",
            )
        finally:
            active -= 1

    monkeypatch.setattr(email_report, "analyze_email", analyze)
    monkeypatch.setattr(email_report, "generate_daily_report", generate_report)

    report = asyncio.run(email_report.generate_report())

    assert maximum_active == email_report.MAX_CONCURRENT_EMAIL_ANALYSES
    assert report.total_emails == len(emails)
    assert reported_ids == [email.id for email in emails]
    saved_history = email_report.create_repository_from_env().get_daily_history(
        "test-mailbox",
        datetime.now(timezone.utc).date(),
    )
    assert saved_history is not None
    assert saved_history["status"] == "completed"
    assert saved_history["total_emails"] == len(emails)
    assert set(saved_history["report"]) == {
        "important_updates",
        "priority_emails",
        "action_items",
        "deadlines",
        "events",
    }


def test_stream_saves_partial_daily_history(monkeypatch):
    emails = [make_email("email-success"), make_email("email-failure")]

    async def analyze(email):
        if email.id == "email-failure":
            raise EmailAnalysisError("model unavailable")
        return EmailAnalysis(
            email_id=email.id,
            summary="A successful analysis.",
            category="work",
            is_important=True,
            priority="high",
        )

    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _return_value(emails),
    )
    monkeypatch.setattr(email_report, "analyze_email", analyze)

    async def collect_events():
        return [
            event
            async for event in email_report.stream_report_events()
        ]

    events = asyncio.run(collect_events())

    completed = next(
        event
        for event in events
        if isinstance(event, email_report.WorkflowCompleted)
    )
    saved_history = email_report.create_repository_from_env().get_daily_history(
        "test-mailbox",
        datetime.now(timezone.utc).date(),
    )
    assert completed.successful == 1
    assert completed.failed == 1
    assert saved_history is not None
    assert saved_history["status"] == "partial"
    assert len(saved_history["report"]["important_updates"]) == 1


def test_process_all_emails_reports_load_failure(monkeypatch):
    failure = EmailLoadError("Gmail retrieval failed.")

    async def fail_to_load(selected_date=None, **kwargs):
        raise failure

    monkeypatch.setattr(email_report, "load_emails", fail_to_load)

    with pytest.raises(run_pipeline.PipelineError, match="Failed during loading emails") as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.__cause__ is failure


def test_report_without_verified_owner_fails_before_loading_in_clerk_mode(
    monkeypatch,
):
    load_calls = []
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "clerk")
    monkeypatch.setattr(email_report, "mailbox_key_from_env", mailbox_key_from_env)
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda **kwargs: _record_load_call(load_calls, kwargs),
    )

    with pytest.raises(email_report.ReportWorkflowError) as exc_info:
        asyncio.run(email_report.generate_report())

    assert isinstance(exc_info.value.__cause__, RepositoryConfigurationError)
    assert load_calls == []


def test_process_all_emails_reports_analysis_failure(monkeypatch):
    email = make_email()
    failure = EmailAnalysisError("model unavailable")
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _return_value([email]),
    )

    async def fail_to_analyze(email):
        assert email.id == "email-1"
        raise failure

    monkeypatch.setattr(email_report, "analyze_email", fail_to_analyze)

    with pytest.raises(
        run_pipeline.PipelineError,
        match="Failed during analyzing emails",
    ) as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.__cause__ is failure


def test_process_all_emails_reuses_persisted_analysis(monkeypatch):
    email = make_email()
    calls = []
    analysis = EmailAnalysis(
        email_id=email.id,
        summary="A test analysis.",
        category="work",
        is_important=False,
        priority="low",
    )
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _return_value([email]),
    )

    async def analyze(source_email):
        calls.append(source_email.id)
        return analysis

    monkeypatch.setattr(email_report, "analyze_email", analyze)

    first_report = asyncio.run(run_pipeline.process_all_emails())
    second_report = asyncio.run(run_pipeline.process_all_emails())

    assert first_report == second_report
    assert calls == ["email-1"]


def test_process_all_emails_reports_report_generation_failure(monkeypatch):
    email = make_email()
    analysis = EmailAnalysis(
        email_id=email.id,
        summary="A test analysis.",
        category="work",
        is_important=False,
        priority="low",
    )
    failure = ValueError("invalid report data")
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _return_value([email]),
    )

    async def analyze(email):
        assert email.id == "email-1"
        return analysis

    def fail_to_generate(analyses):
        assert analyses == [analysis]
        raise failure

    monkeypatch.setattr(email_report, "analyze_email", analyze)
    monkeypatch.setattr(email_report, "generate_daily_report", fail_to_generate)

    with pytest.raises(ValueError, match="invalid report data") as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value is failure


def test_process_all_emails_preserves_original_if_failure_recording_fails(
    monkeypatch,
):
    email = make_email()
    analysis_failure = EmailAnalysisError("model unavailable")
    recording_failure = OSError("database unavailable")
    repository = email_report.create_repository_from_env()
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _return_value([email]),
    )
    monkeypatch.setattr(
        email_report,
        "analyze_email",
        lambda source_email: _raise_async(analysis_failure),
    )

    def fail_to_mark_failed(*args, **kwargs):
        raise recording_failure

    monkeypatch.setattr(repository, "mark_failed", fail_to_mark_failed)

    with pytest.raises(email_report.FailureRecordingError) as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.primary_error is analysis_failure
    assert exc_info.value.recording_errors == (recording_failure,)
    assert exc_info.value.__cause__ is analysis_failure
    assert email_report.error_type_summary(exc_info.value) == (
        "primary=EmailAnalysisError,failure_recording=OSError"
    )
    with repository.session_factory() as session:
        run = session.scalar(
            select(ProcessingRunRecord).order_by(ProcessingRunRecord.started_at.desc())
        )
        assert run.status == "interrupted"
        assert run.emails_failed == 1


def test_run_finalization_failure_does_not_replace_analysis_failure(monkeypatch):
    email = make_email()
    analysis_failure = EmailAnalysisError("model unavailable")
    finalization_failure = OSError("database unavailable")
    repository = email_report.create_repository_from_env()
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _return_value([email]),
    )
    monkeypatch.setattr(
        email_report,
        "analyze_email",
        lambda source_email: _raise_async(analysis_failure),
    )

    def fail_to_finish(run_id):
        raise finalization_failure

    monkeypatch.setattr(repository, "finish_run", fail_to_finish)

    with pytest.raises(email_report.ReportWorkflowError) as exc_info:
        asyncio.run(email_report.generate_report())

    assert exc_info.value.__cause__ is analysis_failure


async def _raise_async(error: Exception):
    raise error


def test_run_cli_returns_nonzero_and_reports_pipeline_failure(monkeypatch, caplog):
    failure = run_pipeline.PipelineError("Failed to load emails: file missing")

    def fail_to_run(coroutine):
        coroutine.close()
        raise failure

    monkeypatch.setattr(run_pipeline.asyncio, "run", fail_to_run)

    assert run_pipeline.run_cli() == 1
    assert "Pipeline failed; error_type=PipelineError" in caplog.text
    assert "file missing" not in caplog.text


def test_cli_lifecycle_passes_one_runtime_to_pipeline(monkeypatch):
    lifecycle = []
    runtime = object()
    observed_runtimes = []

    @asynccontextmanager
    async def fake_open_runtime():
        lifecycle.append("created")
        try:
            yield runtime
        finally:
            lifecycle.append("closed")

    async def fake_main(analysis_runtime=None):
        observed_runtimes.append(analysis_runtime)

    monkeypatch.setattr(run_pipeline, "open_email_analysis_runtime", fake_open_runtime)
    monkeypatch.setattr(run_pipeline, "main", fake_main)

    asyncio.run(run_pipeline.run_pipeline())

    assert observed_runtimes == [runtime]
    assert lifecycle == ["created", "closed"]


def test_run_cli_handles_unexpected_error_without_logging_details(monkeypatch, caplog):
    failure = RuntimeError("sensitive internal details")

    def fail_to_run(coroutine):
        coroutine.close()
        raise failure

    monkeypatch.setattr(run_pipeline.asyncio, "run", fail_to_run)

    assert run_pipeline.run_cli() == 1
    assert "Unexpected pipeline failure; error_type=RuntimeError" in caplog.text
    assert "sensitive internal details" not in caplog.text
