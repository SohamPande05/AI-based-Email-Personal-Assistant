import pytest

from app.services.sse_protocol import SSEProtocolError, validate_sse_event


def valid_completed_event():
    return {
        "type": "completed",
        "status": "success",
        "successful": 1,
        "failed": 0,
        "report": {
            "total_emails": 1,
            "important_updates": [],
            "action_items": [],
            "deadlines": [],
            "events": [],
            "priority_emails": [],
        },
    }


def test_validate_sse_event_accepts_valid_completed_event():
    event = valid_completed_event()

    assert validate_sse_event(event) is event


@pytest.mark.parametrize("event", [
    None,
    [],
    {},
    {"type": "mystery"},
    {"type": "started", "total": True, "message": "Loaded emails"},
    {"type": "email_completed", "current": 1, "total": 1, "subject": "Subject", "analysis": {}},
    {
        **valid_completed_event(),
        "report": {
            **valid_completed_event()["report"],
            "action_items": {},
        },
    },
])
def test_validate_sse_event_rejects_invalid_shapes(event):
    with pytest.raises(SSEProtocolError):
        validate_sse_event(event)


@pytest.mark.parametrize("event_type,event", [
    ("started", {"total": 3, "message": "Loaded 3 emails."}),
    ("progress", {"current": 1, "total": 3, "subject": "Subject", "message": "Analyzing"}),
    (
        "email_completed",
        {
            "current": 1,
            "total": 3,
            "subject": "Subject",
            "analysis": {
                "priority": "high",
                "summary": "Summary",
                "action_items": [],
                "events": [],
            },
        },
    ),
    (
        "email_error",
        {"current": 1, "total": 3, "subject": "Subject", "message": "Failed"},
    ),
    ("error", {"message": "Failed"}),
])
def test_validate_sse_event_accepts_valid_nonterminal_events(event_type, event):
    assert validate_sse_event({"type": event_type, **event})["type"] == event_type
