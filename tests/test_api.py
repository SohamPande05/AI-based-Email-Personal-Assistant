'''Tests Pydantic email and analysis models for correct validation.'''
import json
from datetime import datetime

from fastapi.testclient import TestClient

from app import main as api
from app.main import app
from app.models.analysis import EmailAnalysis
from app.models.email import Email
from app.services.sse_protocol import validate_sse_event


client = TestClient(app)


def test_root():
    response = client.get("/")

    assert response.status_code == 200

    assert response.json() == {
        "message": "AI Email Personal Assistant API is running"
    }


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
    def fail_to_load():
        raise OSError("sensitive local path")

    monkeypatch.setattr(api, "load_emails", fail_to_load)

    response = client.get("/daily-report")

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Daily report could not be generated. Check the server logs."
    )
    assert "sensitive local path" not in response.text


def test_daily_report_returns_generated_report(monkeypatch):
    emails = [make_email("email-1"), make_email("email-2")]
    monkeypatch.setattr(api, "load_emails", lambda: emails)

    async def analyze(email):
        return make_analysis(email.id)

    monkeypatch.setattr(api, "analyze_email", analyze)

    response = client.get("/daily-report")

    assert response.status_code == 200
    assert response.json()["total_emails"] == 2
    assert response.json()["priority_emails"] == []


def test_stream_hides_report_setup_error(monkeypatch):
    def fail_to_load():
        raise OSError("sensitive local path")

    monkeypatch.setattr(api, "load_emails", fail_to_load)

    response = client.get("/daily-report/stream")
    events = parse_sse_events(response.text)

    assert events[-1] == {
        "type": "error",
        "message": "Daily report could not be generated. Check the server logs.",
    }
    assert "sensitive local path" not in response.text


def test_stream_reports_partial_completion(monkeypatch, caplog):
    emails = [make_email("email-1"), make_email("email-2")]

    async def analyze(email):
        if email.id == "email-2":
            raise RuntimeError("sensitive model error")
        return make_analysis(email.id)

    monkeypatch.setattr(api, "load_emails", lambda: emails)
    monkeypatch.setattr(api, "analyze_email", analyze)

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
    assert completed["successful"] == 1
    assert completed["failed"] == 1
    assert completed["report"]["total_emails"] == 1

    logged_messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "[stage] Loading emails..." in logged_messages
    assert "[stage] Loaded 2 emails in " in logged_messages
    assert "[email 1/2] Completed in " in logged_messages
    assert "[email 2/2] Failed after " in logged_messages
    assert "[stage] Report generated in " in logged_messages