'''Tests Pydantic email and analysis models for correct validation.'''
from datetime import date, datetime

import pytest

from app.models.email import Email
from app.models.analysis import (
    AnalysisActionItem,
    DateReference,
    EmailAnalysis,
    EmailAnalysisFields,
    ActionItem,
)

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
    assert analysis.structured_deadlines == []


def test_date_reference_requires_timezone_aware_normalized_datetime():
    with pytest.raises(ValueError, match="timezone-aware"):
        DateReference(
            original_phrase="Friday at 5 PM",
            normalized_datetime=datetime(2026, 10, 2, 17),
            resolution_status="resolved",
        )


def test_date_reference_accepts_normalized_date_and_serializes_as_iso():
    reference = DateReference(
        original_phrase="October 2, 2026",
        normalized_date=date(2026, 10, 2),
        evidence="Submit by October 2, 2026.",
        resolution_status="resolved",
    )

    assert reference.model_dump(mode="json")["normalized_date"] == "2026-10-02"


def test_email_analysis_accepts_legacy_analysis_fields_action_items():
    fields = EmailAnalysisFields(
        summary="A request",
        category="work",
        is_important=True,
        priority="medium",
        action_items=[
            AnalysisActionItem(task="Send the report", deadline="Friday")
        ],
    )

    analysis = EmailAnalysis(email_id="email_001", **fields.model_dump())

    assert analysis.action_items == [
        ActionItem(task="Send the report", deadline="Friday")
    ]
