import asyncio
import logging
from datetime import datetime
from types import SimpleNamespace

import pytest
from agent_framework.exceptions import (
    ChatClientException,
    ChatClientInvalidAuthException,
)
from pydantic import ValidationError

from app.models.analysis import EmailAnalysis, EmailAnalysisFields
from app.models.email import Email
from app.services import ai_agent
from app.services.ai_agent import EmailAnalysisError


def make_email() -> Email:
    return Email(
        id="email-123",
        sender="sender@example.com",
        subject="Project update",
        received_at=datetime(2026, 10, 15, 7, 30),
        body="Please review the project update.",
    )


def make_analysis_fields() -> EmailAnalysisFields:
    return EmailAnalysisFields(
        summary="A project update.",
        category="work",
        is_important=False,
        priority="low",
    )


def test_create_email_agent_uses_configured_ollama_model(monkeypatch):
    created_client = {}
    monkeypatch.setenv("OLLAMA_MODEL", "configured-model:latest")
    monkeypatch.setattr(
        ai_agent,
        "OllamaChatClient",
        lambda **kwargs: created_client.update(kwargs) or object(),
    )
    monkeypatch.setattr(ai_agent, "Agent", lambda **kwargs: kwargs)

    agent = ai_agent.create_email_agent()

    assert created_client == {"model": "configured-model:latest"}
    assert agent["client"] is not None


def test_create_email_agent_uses_approved_default_model(monkeypatch):
    created_client = {}
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.setattr(
        ai_agent,
        "OllamaChatClient",
        lambda **kwargs: created_client.update(kwargs) or object(),
    )
    monkeypatch.setattr(ai_agent, "Agent", lambda **kwargs: kwargs)

    ai_agent.create_email_agent()

    assert created_client == {"model": "llama3.1:8b"}


def test_analyze_email_returns_structured_result(monkeypatch, caplog):
    expected = make_analysis_fields()

    class FakeAgent:
        async def run(self, prompt, *, options):
            assert "Please review the project update." in prompt
            assert "email-123" not in prompt
            assert options["response_format"] is EmailAnalysisFields
            return SimpleNamespace(value=expected)

    monkeypatch.setattr(ai_agent, "create_email_agent", lambda: FakeAgent())

    with caplog.at_level(logging.INFO, logger="app.services.ai_agent"):
        result = asyncio.run(ai_agent.analyze_email(make_email()))

    assert result == EmailAnalysis(email_id="email-123", **expected.model_dump())
    assert any(
        "email_analysis_completed email_id=email-123 duration_seconds=" in record.message
        and "attempts=1" in record.message
        for record in caplog.records
    )


def test_analyze_email_wraps_agent_framework_failure(monkeypatch):
    failure = ChatClientException("Ollama is unavailable")

    class FakeAgent:
        async def run(self, prompt, *, options):
            assert prompt
            assert options["response_format"] is EmailAnalysisFields
            raise failure

    monkeypatch.setattr(ai_agent, "create_email_agent", lambda: FakeAgent())

    with pytest.raises(EmailAnalysisError, match="email-123") as exc_info:
        asyncio.run(ai_agent.analyze_email(make_email()))

    assert exc_info.value.__cause__ is failure


def test_analyze_email_rejects_missing_structured_result(monkeypatch):
    class FakeAgent:
        async def run(self, prompt, *, options):
            assert prompt
            assert options["response_format"] is EmailAnalysisFields
            return SimpleNamespace(value=None)

    monkeypatch.setattr(ai_agent, "create_email_agent", lambda: FakeAgent())

    with pytest.raises(EmailAnalysisError, match="no structured analysis"):
        asyncio.run(ai_agent.analyze_email(make_email()))


def test_analyze_email_validates_model_output(monkeypatch):
    class FakeAgent:
        async def run(self, prompt, *, options):
            assert prompt
            assert options["response_format"] is EmailAnalysisFields
            return SimpleNamespace(value={"email_id": "email-123"})

    monkeypatch.setattr(ai_agent, "create_email_agent", lambda: FakeAgent())

    with pytest.raises(EmailAnalysisError, match="invalid analysis") as exc_info:
        asyncio.run(ai_agent.analyze_email(make_email()))

    assert isinstance(exc_info.value.__cause__, ValidationError)


def test_analyze_email_retries_framework_failures_with_limit(monkeypatch):
    attempts = 0
    sleeps = []
    expected = make_analysis_fields()

    async def record_sleep(delay):
        sleeps.append(delay)

    class FakeAgent:
        async def run(self, prompt, *, options):
            nonlocal attempts
            assert prompt
            assert options["response_format"] is EmailAnalysisFields
            attempts += 1
            if attempts < ai_agent.MAX_ANALYSIS_ATTEMPTS:
                raise ChatClientException("Ollama is temporarily unavailable")
            return SimpleNamespace(value=expected)

    monkeypatch.setattr(ai_agent, "create_email_agent", lambda: FakeAgent())
    monkeypatch.setattr(ai_agent.asyncio, "sleep", record_sleep)

    result = asyncio.run(ai_agent.analyze_email(make_email()))

    assert result == EmailAnalysis(email_id="email-123", **expected.model_dump())
    assert attempts == ai_agent.MAX_ANALYSIS_ATTEMPTS
    assert sleeps == [0.5, 1.0]


def test_analyze_email_fails_after_retry_limit(monkeypatch, caplog):
    attempts = 0
    sleeps = []

    async def record_sleep(delay):
        sleeps.append(delay)

    class FakeAgent:
        async def run(self, prompt, *, options):
            nonlocal attempts
            assert prompt
            assert options["response_format"] is EmailAnalysisFields
            attempts += 1
            raise ChatClientException("Ollama is unavailable")

    monkeypatch.setattr(ai_agent, "create_email_agent", lambda: FakeAgent())
    monkeypatch.setattr(ai_agent.asyncio, "sleep", record_sleep)

    with caplog.at_level(logging.ERROR, logger="app.services.ai_agent"):
        with pytest.raises(EmailAnalysisError, match="failed to analyze"):
            asyncio.run(ai_agent.analyze_email(make_email()))

    assert attempts == ai_agent.MAX_ANALYSIS_ATTEMPTS
    assert sleeps == [0.5, 1.0]
    assert any(
        "email_analysis_failed email_id=email-123 duration_seconds=" in record.message
        and "attempts=3" in record.message
        for record in caplog.records
    )


def test_analyze_email_does_not_retry_authentication_failure(monkeypatch):
    attempts = 0

    class FakeAgent:
        async def run(self, prompt, *, options):
            nonlocal attempts
            assert prompt
            assert options["response_format"] is EmailAnalysisFields
            attempts += 1
            raise ChatClientInvalidAuthException("invalid Ollama credentials")

    monkeypatch.setattr(ai_agent, "create_email_agent", lambda: FakeAgent())

    with pytest.raises(EmailAnalysisError, match="failed to analyze"):
        asyncio.run(ai_agent.analyze_email(make_email()))

    assert attempts == 1


def test_analyze_email_uses_source_email_id_for_result(monkeypatch):
    analysis_fields = make_analysis_fields()

    class FakeAgent:
        async def run(self, prompt, *, options):
            assert prompt
            assert options["response_format"] is EmailAnalysisFields
            return SimpleNamespace(value=analysis_fields)

    monkeypatch.setattr(ai_agent, "create_email_agent", lambda: FakeAgent())

    result = asyncio.run(ai_agent.analyze_email(make_email()))

    assert result.email_id == "email-123"
