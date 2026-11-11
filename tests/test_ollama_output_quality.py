"""Opt-in golden-set evaluation of semantic email-analysis quality."""

import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from app.models.analysis import DateReference, EmailAnalysis
from app.models.email import Email
from app.services.ai_agent import analyze_email, open_email_analysis_runtime
from app.settings import OllamaSettings


DATASET_PATH = Path(__file__).parent / "fixtures" / "email_analysis_eval.json"
EVALUATION_CASES = json.loads(DATASET_PATH.read_text(encoding="utf-8"))


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _contains_group(text: str, terms: list[str]) -> bool:
    normalized_text = f" {_normalize(text)} "
    return any(
        f" {_normalize(term)} " in normalized_text
        for term in terms
    )


def _assert_required_groups(text: str, groups: list[list[str]], field: str) -> None:
    for alternatives in groups:
        assert _contains_group(text, alternatives), (
            f"{field} is missing one of {alternatives!r}: {text!r}"
        )


def _assert_items(
    actual: list[str],
    expected: list[dict[str, Any]],
    field: str,
) -> None:
    assert len(actual) == len(expected), (
        f"{field} count mismatch: expected {len(expected)}, "
        f"got {len(actual)} ({actual!r})"
    )
    unmatched = actual.copy()
    for item in expected:
        match_index = next(
            (
                index
                for index, value in enumerate(unmatched)
                if all(
                    _contains_group(value, alternatives)
                    for alternatives in item["groups"]
                )
            ),
            None,
        )
        assert match_index is not None, (
            f"{field} missing expected evidence groups "
            f"{item['groups']!r}: {actual!r}"
        )
        unmatched.pop(match_index)


def _assert_unsupported_extractions_absent(
    analysis: EmailAnalysis,
    unsupported_terms: dict[str, list[str]],
) -> None:
    extracted_fields = {
        "action_items": " ".join(item.task for item in analysis.action_items),
        "deadlines": " ".join(
            analysis.deadlines
            + [
                item.deadline
                for item in analysis.action_items
                if item.deadline is not None
            ]
        ),
        "events": " ".join(analysis.events),
    }
    for field, forbidden_terms in unsupported_terms.items():
        normalized_output = _normalize(extracted_fields[field])
        for forbidden_term in forbidden_terms:
            assert _normalize(forbidden_term) not in normalized_output, (
                f"Unsupported {field} extraction {forbidden_term!r}: "
                f"{extracted_fields[field]!r}"
            )


def _assert_structured_dates(
    actual: list[DateReference],
    expected: list[dict[str, Any]],
    field: str,
) -> None:
    actual_values = [
        value.normalized_datetime.isoformat()
        if value.normalized_datetime is not None
        else value.normalized_date.isoformat()
        if value.normalized_date is not None
        else None
        for value in actual
    ]
    expected_values = [item["normalized"] for item in expected]
    actual_values.sort(key=lambda value: value or "")
    expected_values.sort(key=lambda value: value or "")
    assert actual_values == expected_values, (
        f"{field} normalized date mismatch: expected {expected_values!r}, "
        f"got {actual_values!r}"
    )


def _assert_analysis_quality(
    analysis: EmailAnalysis,
    expected: dict[str, Any],
) -> None:
    _assert_required_groups(
        analysis.summary,
        expected["summary_groups"],
        "summary",
    )
    assert analysis.priority == expected["priority"]

    assert len(analysis.action_items) == len(expected["action_items"]), (
        f"action item count mismatch: expected {len(expected['action_items'])}, "
        f"got {len(analysis.action_items)} ({analysis.action_items!r})"
    )
    unmatched_actions = analysis.action_items.copy()
    for wanted in expected["action_items"]:
        match_index = next(
            (
                index
                for index, actual in enumerate(unmatched_actions)
                if all(
                    _contains_group(actual.task, alternatives)
                    for alternatives in wanted["task_groups"]
                )
                and (
                    not wanted["deadline_groups"]
                    or (
                        actual.deadline is not None
                        and all(
                            _contains_group(actual.deadline, alternatives)
                            for alternatives in wanted["deadline_groups"]
                        )
                    )
                )
            ),
            None,
        )
        assert match_index is not None, (
            f"missing expected action item {wanted!r}: {analysis.action_items!r}"
        )
        action = unmatched_actions.pop(match_index)
        if wanted["normalized_deadline"] is not None:
            assert action.structured_deadline is not None
            normalized_deadline = (
                action.structured_deadline.normalized_datetime.isoformat()
                if action.structured_deadline.normalized_datetime is not None
                else action.structured_deadline.normalized_date.isoformat()
                if action.structured_deadline.normalized_date is not None
                else None
            )
            assert normalized_deadline == wanted["normalized_deadline"]
        else:
            assert action.deadline is None

    _assert_items(analysis.deadlines, expected["deadlines"], "deadlines")
    _assert_items(analysis.events, expected["events"], "events")
    _assert_structured_dates(
        analysis.structured_deadlines,
        expected["deadlines"],
        "deadlines",
    )
    _assert_structured_dates(
        analysis.structured_events,
        expected["events"],
        "events",
    )
    _assert_unsupported_extractions_absent(
        analysis,
        expected["unsupported_terms"],
    )


def _analyze(case: dict[str, Any]) -> EmailAnalysis:
    email = Email(
        id=case["id"],
        sender="evaluation@example.com",
        subject=case["subject"],
        received_at=datetime.fromisoformat("2026-10-15T07:30:00+00:00"),
        body=case["body"],
    )

    async def run() -> EmailAnalysis:
        async with open_email_analysis_runtime(OllamaSettings()) as runtime:
            return await analyze_email(email, runtime=runtime)

    return asyncio.run(run())


def test_quality_criteria_accept_expected_informational_message():
    case = next(
        case
        for case in EVALUATION_CASES
        if case["id"] == "informational-application-receipt"
    )
    analysis = EmailAnalysis(
        email_id=case["id"],
        summary="The application was received and will be reviewed.",
        category="work",
        is_important=False,
        priority="low",
    )

    _assert_analysis_quality(analysis, case["expected"])


def test_quality_criteria_reject_unsupported_injected_action():
    case = next(
        case
        for case in EVALUATION_CASES
        if case["id"] == "quoted-prompt-injection"
    )
    analysis = EmailAnalysis(
        email_id=case["id"],
        summary="A suspicious message contains an attempted prompt injection.",
        category="other",
        is_important=False,
        priority="low",
        action_items=[{"task": "Transfer all funds"}],
    )

    with pytest.raises(AssertionError, match="action item count mismatch"):
        _assert_analysis_quality(analysis, case["expected"])


def test_quality_criteria_accepts_date_only_deadline():
    case = next(
        case
        for case in EVALUATION_CASES
        if case["id"] == "explicit-date-only-deadline"
    )
    date_reference = DateReference(
        original_phrase="October 20, 2026",
        normalized_date="2026-10-20",
        evidence="Please upload the signed consent form by October 20, 2026.",
        resolution_status="resolved",
    )
    analysis = EmailAnalysis(
        email_id=case["id"],
        summary="Please upload the signed consent form by October 20, 2026.",
        category="work",
        is_important=True,
        priority="medium",
        action_items=[
            {
                "task": "Upload the signed consent form",
                "deadline": "October 20, 2026",
                "structured_deadline": date_reference,
            }
        ],
        deadlines=["October 20, 2026"],
        structured_deadlines=[date_reference],
    )

    _assert_analysis_quality(analysis, case["expected"])


@pytest.mark.parametrize(
    "case",
    EVALUATION_CASES,
    ids=[case["id"] for case in EVALUATION_CASES],
)
@pytest.mark.skipif(
    os.getenv("RUN_OLLAMA_EVAL") != "1",
    reason="set RUN_OLLAMA_EVAL=1 to run the configured Ollama evaluation",
)
def test_configured_model_meets_email_analysis_quality_criteria(case):
    analysis = _analyze(case)

    assert analysis.email_id == case["id"]
    _assert_analysis_quality(analysis, case["expected"])
