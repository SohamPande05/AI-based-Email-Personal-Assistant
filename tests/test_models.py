'''Tests Pydantic email and analysis models for correct validation.'''
from datetime import datetime
from app.models.email import Email
from app.models.analysis import EmailAnalysis, ActionItem

def test_email_model():
    email = Email(
        id="email_001",
        sender="manager@example.com",
        subject="Project Update",
        received_at=datetime.fromisoformat("2026-10-01T10:00:00"),
        body="Please submit the report by tomorrow."
    )

    assert email.id == "email_001"
    assert email.subject == "Project Update"


def test_analysis_model():
    analysis = EmailAnalysis(
        email_id="email_001",
        summary="The manager requested a report.",
        category="work",
        is_important=True,
        priority="high",
        action_items=[
            ActionItem(
                task="Submit the report",
                deadline="2026-10-02"
            )
        ],
        deadlines=["2026-10-02"],
        events=[]
    )

    assert analysis.is_important is True
    assert len(analysis.action_items) == 1
