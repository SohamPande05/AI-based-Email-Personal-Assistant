import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import sessionmaker

from app import run_pipeline
from app.db.base import Base
from app.db.repository import EmailRepository
from app.models.analysis import EmailAnalysis
from app.models.email import Email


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
    monkeypatch.setattr(run_pipeline, "create_repository_from_env", lambda: repository)
    monkeypatch.setattr(run_pipeline, "mailbox_key_from_env", lambda: "test-mailbox")
    yield
    engine.dispose()


def make_email() -> Email:
    return Email(
        id="email-1",
        sender="sender@example.com",
        subject="Subject",
        received_at=datetime.now(timezone.utc),
        body="Test body",
    )


def test_process_all_emails_reports_load_failure(monkeypatch):
    failure = OSError("data file missing")

    def fail_to_load():
        raise failure

    monkeypatch.setattr(run_pipeline, "load_emails", fail_to_load)

    with pytest.raises(run_pipeline.PipelineError, match="Failed to load emails") as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.__cause__ is failure


def test_process_all_emails_reports_analysis_failure(monkeypatch):
    email = make_email()
    failure = RuntimeError("model unavailable")
    monkeypatch.setattr(run_pipeline, "load_emails", lambda: [email])

    async def fail_to_analyze(email):
        assert email.id == "email-1"
        raise failure

    monkeypatch.setattr(run_pipeline, "analyze_email", fail_to_analyze)

    with pytest.raises(
        run_pipeline.PipelineError,
        match="Failed to analyze email 'email-1'",
    ) as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.__cause__ is failure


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
    monkeypatch.setattr(run_pipeline, "load_emails", lambda: [email])

    async def analyze(email):
        assert email.id == "email-1"
        return analysis

    def fail_to_generate(analyses):
        assert analyses == [analysis]
        raise failure

    monkeypatch.setattr(run_pipeline, "analyze_email", analyze)
    monkeypatch.setattr(run_pipeline, "generate_daily_report", fail_to_generate)

    with pytest.raises(
        run_pipeline.PipelineError,
        match="Failed to generate the daily report",
    ) as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.__cause__ is failure


def test_run_cli_returns_nonzero_and_reports_pipeline_failure(monkeypatch, caplog):
    failure = run_pipeline.PipelineError("Failed to load emails: file missing")

    def fail_to_run(coroutine):
        coroutine.close()
        raise failure

    monkeypatch.setattr(run_pipeline.asyncio, "run", fail_to_run)

    assert run_pipeline.run_cli() == 1
    assert "Pipeline failed; error_type=PipelineError" in caplog.text
    assert "file missing" not in caplog.text
