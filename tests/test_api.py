'''Tests Pydantic email and analysis models for correct validation.'''
import json
from contextlib import asynccontextmanager
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app.db.base import Base
from app.db.models import ProcessingAttemptRecord
from app.db.repository import EmailRepository
from app.main import app
from app.models.analysis import ActionItem, DateReference, EmailAnalysis
from app.models.email import Email
from app.services.ai_agent import EmailAnalysisError
from app.services.sse_protocol import validate_sse_event
from app.workflows import email_report


client = TestClient(app)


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


def test_root():
    response = client.get("/")

    assert response.status_code == 200

    assert response.json() == {
        "message": "AI Email Personal Assistant API is running"
    }


def test_app_lifespan_creates_and_closes_model_runtime(monkeypatch):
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

    async def fake_generate_report(selected_date=None, *, analysis_runtime=None):
        observed_runtimes.append(analysis_runtime)
        return {"ready": True}

    monkeypatch.setattr(main_module, "open_email_analysis_runtime", fake_open_runtime)
    monkeypatch.setattr(email_report, "generate_report", fake_generate_report)

    with TestClient(app) as lifespan_client:
        assert app.state.email_analysis_runtime is runtime
        response = lifespan_client.get("/daily-report")
        assert response.status_code == 200
        assert response.json() == {"ready": True}
        assert observed_runtimes == [runtime]
        assert lifecycle == ["created"]

    assert lifecycle == ["created", "closed"]
    assert not hasattr(app.state, "email_analysis_runtime")


def make_email(email_id: str) -> Email:
    return Email(
        id=email_id,
        sender="sender@example.com",
        subject=f"Subject {email_id}",
        received_at=datetime(2026, 10, 15, 7, 30),
        body="Test email body.",
    )


def make_analysis(email_id: str) -> EmailAnalysis:
    return EmailAnalysis(
        email_id=email_id,
        summary="A test email.",
        category="work",
        is_important=False,
        priority="low",
    )


def parse_sse_events(response_text: str) -> list[dict]:
    return [
        json.loads(line.removeprefix("data: "))
        for line in response_text.splitlines()
        if line.startswith("data: ")
    ]


def test_daily_report_hides_internal_error_details(monkeypatch):
    def fail_to_load(selected_date=None):
        raise OSError("sensitive local path")

    monkeypatch.setattr(email_report, "load_emails", fail_to_load)

    response = client.get("/daily-report")

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Daily report could not be generated. Check the server logs."
    )
    assert "sensitive local path" not in response.text


def test_daily_report_sanitizes_and_logs_unexpected_failure_once(
    monkeypatch,
    caplog,
):
    failure = RuntimeError("sensitive internal details")
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None: [],
    )

    def fail_to_generate(analyses):
        raise failure

    monkeypatch.setattr(email_report, "generate_daily_report", fail_to_generate)

    response = client.get("/daily-report")

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Daily report could not be generated. Check the server logs."
    )
    assert caplog.text.count("Unexpected daily report failure;") == 1
    assert "error_type=RuntimeError" in caplog.text
    assert "sensitive internal details" not in caplog.text


def test_daily_report_returns_generated_report(monkeypatch):
    emails = [make_email("email-1"), make_email("email-2")]
    monkeypatch.setattr(email_report, "load_emails", lambda selected_date=None: emails)

    async def analyze(email):
        return EmailAnalysis(
            email_id=email.id,
            summary="A test email.",
            category="work",
            is_important=True,
            priority="high",
            action_items=[
                ActionItem(
                    task="Send the report",
                    deadline="tomorrow",
                    structured_deadline=DateReference(
                        original_phrase="tomorrow",
                        normalized_date=date(2026, 10, 16),
                        evidence="Please send the report tomorrow.",
                        resolution_status="resolved",
                    ),
                )
            ],
            deadlines=["tomorrow"],
            structured_deadlines=[
                DateReference(
                    original_phrase="tomorrow",
                    normalized_date=date(2026, 10, 16),
                    evidence="Please send the report tomorrow.",
                    resolution_status="resolved",
                )
            ],
        )

    monkeypatch.setattr(email_report, "analyze_email", analyze)

    response = client.get("/daily-report")

    assert response.status_code == 200
    assert response.json()["total_emails"] == 2
    report = response.json()
    assert len(report["action_items"]) == 2
    assert report["action_items"][0]["deadline"] == "tomorrow"
    assert report["action_items"][0]["structured_deadline"]["normalized_date"] == (
        "2026-10-16"
    )
    assert report["deadlines"][0]["deadline"] == "tomorrow"
    assert report["deadlines"][0]["date_details"]["evidence"] == (
        "Please send the report tomorrow."
    )


def test_daily_report_returns_empty_report_for_empty_inbox(monkeypatch):
    monkeypatch.setattr(email_report, "load_emails", lambda selected_date=None: [])

    response = client.get("/daily-report")

    assert response.status_code == 200
    assert response.json() == {
        "total_emails": 0,
        "important_updates": [],
        "action_items": [],
        "deadlines": [],
        "events": [],
        "priority_emails": [],
    }


def test_daily_report_fails_fast_when_an_email_analysis_fails(monkeypatch, caplog):
    emails = [
        make_email("email-1"),
        make_email("email-2"),
        make_email("email-3"),
    ]
    analyzed = []
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None: emails,
    )

    async def analyze(email):
        analyzed.append(email.id)
        if email.id == "email-2":
            raise EmailAnalysisError("model unavailable")
        return make_analysis(email.id)

    monkeypatch.setattr(email_report, "analyze_email", analyze)

    response = client.get("/daily-report")

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Daily report could not be generated. Check the server logs."
    )
    assert analyzed == ["email-1", "email-2"]
    assert caplog.text.count("Failed while analyzing emails.") == 1
    assert "model unavailable" not in caplog.text


def test_daily_report_passes_selected_date_to_loader(monkeypatch):
    selected_dates = []

    def load_for_date(*, selected_date):
        selected_dates.append(selected_date)
        return []

    monkeypatch.setattr(email_report, "load_emails", load_for_date)

    response = client.get("/daily-report?date=2026-10-29")

    assert response.status_code == 200
    assert selected_dates == [date(2026, 10, 29)]


def test_daily_report_rejects_invalid_date():
    response = client.get("/daily-report?date=not-a-date")

    assert response.status_code == 422


def test_daily_report_reuses_saved_analysis_on_next_request(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    repository = EmailRepository(
        sessionmaker(bind=engine, expire_on_commit=False)
    )
    emails = [make_email("persisted-email")]
    calls = []

    async def analyze(email):
        calls.append(email.id)
        return make_analysis(email.id)

    monkeypatch.setattr(email_report, "load_emails", lambda selected_date=None: emails)
    monkeypatch.setattr(email_report, "analyze_email", analyze)
    monkeypatch.setattr(email_report, "create_repository_from_env", lambda: repository)
    monkeypatch.setattr(email_report, "mailbox_key_from_env", lambda: "test-mailbox")

    first_response = client.get("/daily-report")
    second_response = client.get("/daily-report")

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert first_response.json() == second_response.json()
    assert calls == ["persisted-email"]
    with sessionmaker(bind=engine)() as session:
        attempts = session.scalars(select(ProcessingAttemptRecord)).all()
        assert len(attempts) == 1
        assert attempts[0].status == "succeeded"
    engine.dispose()


def test_stream_hides_report_setup_error(monkeypatch):
    def fail_to_load(selected_date=None):
        raise OSError("sensitive local path")

    monkeypatch.setattr(email_report, "load_emails", fail_to_load)

    response = client.get("/daily-report/stream")
    events = parse_sse_events(response.text)

    assert events[-1] == {
        "type": "error",
        "message": "Daily report could not be generated. Check the server logs.",
    }
    assert "sensitive local path" not in response.text


def test_stream_reports_partial_completion(monkeypatch, caplog):
    emails = [
        make_email("email-1"),
        make_email("email-2"),
        make_email("email-3"),
    ]
    analyzed = []

    async def analyze(email):
        analyzed.append(email.id)
        if email.id == "email-2":
            raise EmailAnalysisError("sensitive model error")
        return make_analysis(email.id)

    monkeypatch.setattr(email_report, "load_emails", lambda selected_date=None: emails)
    monkeypatch.setattr(email_report, "analyze_email", analyze)

    with caplog.at_level("INFO"):
        response = client.get("/daily-report/stream")
    events = parse_sse_events(response.text)

    assert all(validate_sse_event(event) for event in events)

    email_error = next(event for event in events if event["type"] == "email_error")
    completed = next(event for event in events if event["type"] == "completed")

    assert email_error["message"] == (
        "Email analysis failed. Check the server logs."
    )
    assert "sensitive model error" not in response.text
    assert completed["status"] == "partial"
    assert completed["successful"] == 2
    assert completed["failed"] == 1
    assert completed["report"]["total_emails"] == 2
    assert analyzed == ["email-1", "email-2", "email-3"]
    successful_email_ids = [
        event["analysis"]["email_id"]
        for event in events
        if event["type"] == "email_completed"
    ]
    assert successful_email_ids == ["email-1", "email-3"]

    logged_messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "Email source loaded count=3" in logged_messages
    assert "Email processing completed index=1 total=3" in logged_messages
    assert "Email processing failed index=2 total=3" in logged_messages
    assert "Email processing completed index=3 total=3" in logged_messages
    assert "Subject email-1" not in logged_messages
    assert "Subject email-2" not in logged_messages
    assert "sensitive model error" not in logged_messages
    assert logged_messages.count("Email processing failed index=2 total=3") == 1
    assert "Report generated duration_seconds=" in logged_messages


def test_stream_does_not_convert_unexpected_exception_to_partial_result(
    monkeypatch,
    caplog,
):
    emails = [make_email("email-1"), make_email("email-2")]
    analyzed = []
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None: emails,
    )

    async def analyze(email):
        analyzed.append(email.id)
        if email.id == "email-1":
            raise RuntimeError("unexpected programming failure")
        return make_analysis(email.id)

    monkeypatch.setattr(email_report, "analyze_email", analyze)

    response = client.get("/daily-report/stream")
    events = parse_sse_events(response.text)

    assert analyzed == ["email-1"]
    assert events[0]["type"] == "started"
    assert events[-1] == {
        "type": "error",
        "message": "Daily report could not be generated. Check the server logs.",
    }
    assert all(event["type"] != "email_error" for event in events)
    assert "unexpected programming failure" not in response.text
    assert caplog.text.count("Daily report stream failed;") == 1
    assert "error_type=RuntimeError" in caplog.text
    assert "unexpected programming failure" not in caplog.text


def test_stream_passes_selected_date_to_loader(monkeypatch):
    selected_dates = []

    def load_for_date(*, selected_date):
        selected_dates.append(selected_date)
        return []

    monkeypatch.setattr(email_report, "load_emails", load_for_date)

    response = client.get("/daily-report/stream?date=2026-10-29")
    events = parse_sse_events(response.text)

    assert selected_dates == [date(2026, 10, 29)]
    assert events[0]["type"] == "started"
    assert events[-1]["type"] == "completed"
    assert events[-1]["status"] == "success"
    assert events[-1]["successful"] == 0
    assert events[-1]["failed"] == 0
    assert events[-1]["report"]["total_emails"] == 0