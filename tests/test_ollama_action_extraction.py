"""Opt-in semantic action-extraction checks against the configured Ollama model."""

import asyncio
import os
import re

import pytest

from app.models.analysis import EmailAnalysis
from app.models.email import Email
from app.services.ai_agent import analyze_email, open_email_analysis_runtime
from app.settings import OllamaSettings


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_OLLAMA_EVAL") != "1",
    reason="set RUN_OLLAMA_EVAL=1 to run the configured Ollama evaluation",
)


def _email(subject: str, body: str) -> Email:
    return Email(
        id="ollama-action-eval",
        sender="manager@example.com",
        subject=subject,
        received_at="2026-10-15T07:30:00+00:00",
        body=body,
    )


def _normalized_task(task: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", task.lower()).strip()


def _analyze(email: Email) -> EmailAnalysis:
    async def run():
        async with open_email_analysis_runtime(OllamaSettings()) as runtime:
            return await analyze_email(email, runtime=runtime)

    return asyncio.run(run())


def test_submission_with_required_attachment_is_one_action():
    analysis = _analyze(
        _email(
            "Project report",
            "Please submit the project report by Friday, 5 PM. Also, make sure "
            "the final presentation is attached before submitting.",
        )
    )

    tasks = [_normalized_task(item.task) for item in analysis.action_items]

    assert len(tasks) == 1, tasks
    assert len(set(tasks)) == len(tasks)
    assert all(
        term in tasks[0]
        for term in ("submit", "project report", "presentation")
    )


def test_independent_requests_remain_distinct_actions():
    analysis = _analyze(
        _email(
            "Budget and travel",
            "Please send the updated budget to Finance. Also, book a hotel for "
            "the conference.",
        )
    )

    tasks = [_normalized_task(item.task) for item in analysis.action_items]

    assert len(tasks) == 2, tasks
    assert len(set(tasks)) == len(tasks)
    assert any(
        "budget" in task and ("send" in task or "finance" in task)
        for task in tasks
    )
    assert any(
        "hotel" in task and ("book" in task or "conference" in task)
        for task in tasks
    )
