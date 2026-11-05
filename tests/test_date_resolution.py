from datetime import date, datetime, timezone

import pytest

from app.services.date_resolution import resolve_date_reference


def test_resolves_date_only_deadline_with_source_evidence():
    received_at = datetime(2026, 10, 1, 8, tzinfo=timezone.utc)
    body = "Please submit the report by October 2, 2026."

    reference = resolve_date_reference(
        "October 2, 2026",
        body,
        received_at,
    )

    assert reference.original_phrase == "October 2, 2026"
    assert reference.normalized_date == date(2026, 10, 2)
    assert reference.normalized_datetime is None
    assert reference.resolution_status == "resolved"
    assert reference.evidence == body
    assert reference.timezone == "Asia/Kolkata"


def test_resolves_timed_event_to_timezone_aware_datetime():
    received_at = datetime(2026, 10, 15, 7, 30, tzinfo=timezone.utc)
    body = "The meeting is scheduled for Thursday at 3 PM."

    reference = resolve_date_reference(
        "Weekly meeting on Thursday at 3 PM",
        body,
        received_at,
    )

    assert reference.normalized_date is None
    assert reference.normalized_datetime == datetime.fromisoformat(
        "2026-10-15T15:00:00+05:30"
    )
    assert reference.resolution_status == "resolved"
    assert reference.evidence == body


def test_resolves_relative_tomorrow_from_local_received_date_across_utc_boundary():
    received_at = datetime(2026, 10, 15, 20, 30, tzinfo=timezone.utc)
    body = "Please send the update tomorrow."

    reference = resolve_date_reference("tomorrow", body, received_at)

    assert reference.normalized_date == date(2026, 10, 17)
    assert reference.resolution_status == "resolved"


def test_resolves_weekday_time_after_received_time_on_local_day_boundary():
    received_at = datetime(2026, 10, 15, 20, 30, tzinfo=timezone.utc)
    body = "The call is on Friday at 9 AM."

    reference = resolve_date_reference("Friday at 9 AM", body, received_at)

    assert reference.normalized_datetime == datetime.fromisoformat(
        "2026-10-16T09:00:00+05:30"
    )


def test_keeps_ambiguous_time_expressions_unresolved():
    received_at = datetime(2026, 10, 15, 7, 30, tzinfo=timezone.utc)
    body = "We expect to finish next week."

    reference = resolve_date_reference("next week", body, received_at)

    assert reference.normalized_date is None
    assert reference.normalized_datetime is None
    assert reference.resolution_status == "ambiguous"
    assert reference.evidence == body


def test_does_not_resolve_a_phrase_without_matching_source_evidence():
    received_at = datetime(2026, 10, 15, 7, 30, tzinfo=timezone.utc)

    reference = resolve_date_reference(
        "tomorrow",
        "Please review the project update.",
        received_at,
    )

    assert reference.normalized_date is None
    assert reference.normalized_datetime is None
    assert reference.resolution_status == "unresolved"
    assert reference.evidence is None


def test_does_not_resolve_when_source_has_a_different_explicit_year():
    received_at = datetime(2026, 10, 1, 8, tzinfo=timezone.utc)

    reference = resolve_date_reference(
        "October 2, 2026",
        "Please submit the report by October 2, 2025.",
        received_at,
    )

    assert reference.normalized_date is None
    assert reference.resolution_status == "unresolved"
    assert reference.evidence is None


def test_does_not_resolve_when_source_has_a_different_time():
    received_at = datetime(2026, 10, 15, 7, 30, tzinfo=timezone.utc)

    reference = resolve_date_reference(
        "Friday at 5 PM",
        "The review is scheduled Friday at 4 PM.",
        received_at,
    )

    assert reference.normalized_datetime is None
    assert reference.resolution_status == "unresolved"
    assert reference.evidence is None


@pytest.mark.parametrize(
    "phrase",
    ["10/11/2026", "October 2", "in a few days", "last Friday"],
)
def test_keeps_unsupported_or_ambiguous_phrases_unresolved(phrase):
    received_at = datetime(2026, 10, 1, 8, tzinfo=timezone.utc)

    reference = resolve_date_reference(phrase, f"Deadline: {phrase}.", received_at)

    assert reference.normalized_date is None
    assert reference.normalized_datetime is None
    assert reference.resolution_status in {"ambiguous", "unresolved"}
