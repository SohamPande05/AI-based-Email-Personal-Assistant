"""Validation for events sent by the daily-report SSE endpoint."""


class SSEProtocolError(ValueError):
    """Raised when a daily-report SSE event does not match the API contract."""

def _require_int(event: dict, key: str) -> None:
    value = event.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise SSEProtocolError(
            f"SSE event '{event['type']}' has an invalid '{key}' field."
        )


def _require_string(event: dict, key: str) -> None:
    if not isinstance(event.get(key), str):
        raise SSEProtocolError(
            f"SSE event '{event['type']}' has an invalid '{key}' field."
        )

 
def validate_sse_event(event: object) -> dict:
    """Validate an event's shape before the UI reads its fields."""
    if not isinstance(event, dict):
        raise SSEProtocolError("Received an invalid event from the streaming API.")

    event_type = event.get("type")
    if not isinstance(event_type, str):
        raise SSEProtocolError("Streaming API event is missing its type.")

    if event_type == "started":
        _require_int(event, "total")
        _require_string(event, "message")
    elif event_type == "progress":
        _require_int(event, "current")
        _require_int(event, "total")
        _require_string(event, "subject")
        _require_string(event, "message")
    elif event_type == "email_completed":
        _require_int(event, "current")
        _require_int(event, "total")
        _require_string(event, "subject")
        analysis = event.get("analysis")
        if not isinstance(analysis, dict):
            raise SSEProtocolError(
                "SSE event 'email_completed' has an invalid 'analysis' field."
            )
        if analysis.get("priority") not in {"low", "medium", "high"}:
            raise SSEProtocolError(
                "SSE event 'email_completed' has an invalid analysis priority."
            )
        _require_string(analysis, "summary")
        if not isinstance(analysis.get("action_items"), list):
            raise SSEProtocolError(
                "SSE event 'email_completed' has invalid analysis action items."
            )
        if not isinstance(analysis.get("events"), list):
            raise SSEProtocolError(
                "SSE event 'email_completed' has invalid analysis events."
            )
    elif event_type == "email_error":
        _require_int(event, "current")
        _require_int(event, "total")
        _require_string(event, "subject")
        _require_string(event, "message")
    elif event_type == "completed":
        if event.get("status") not in {"success", "partial"}:
            raise SSEProtocolError("SSE event 'completed' has an invalid status.")
        _require_int(event, "successful")
        _require_int(event, "failed")
        report = event.get("report")
        if not isinstance(report, dict):
            raise SSEProtocolError(
                "SSE event 'completed' has an invalid 'report' field."
            )
        _require_int(report, "total_emails")
        for key in (
            "important_updates",
            "action_items",
            "deadlines",
            "events",
            "priority_emails",
        ):
            if not isinstance(report.get(key), list):
                raise SSEProtocolError(
                    f"SSE event 'completed' has an invalid report '{key}' field."
                )
    elif event_type == "error":
        _require_string(event, "message")
    else:
        raise SSEProtocolError(
            f"Streaming API sent an unsupported event type '{event_type}'."
        )

    return event
