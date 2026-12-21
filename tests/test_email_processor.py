import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from agent_framework import FunctionInvocationContext
from pydantic import SecretStr

from app.models.email import Email
from app.services import gmail_assistant
from app.services.email_processor import EmailLoadError, load_emails
from app.services.gmail_client import GmailClientError


def make_email() -> Email:
    return Email(
        id="message-1",
        sender="sender@example.com",
        subject="Report source",
        received_at=datetime(2026, 10, 29, 10, 0, tzinfo=timezone.utc),
        body="Private report source body.",
    )


class FakeAgent:
    def __init__(self, *, invoke_tool: bool = True):
        self.invoke_tool = invoke_tool
        self.observed_result = None
        self.observed_prompt = None

    async def run(self, prompt, *, function_invocation_kwargs):
        self.observed_prompt = prompt
        if self.invoke_tool:
            tool = gmail_assistant.load_report_emails
            context = FunctionInvocationContext(
                function=tool,
                arguments={},
                kwargs=function_invocation_kwargs,
            )
            self.observed_result = await tool.invoke(
                arguments={},
                context=context,
                skip_parsing=True,
            )
        return SimpleNamespace(text="Loaded.")


class FakeRuntime:
    def __init__(self, *, invoke_tool: bool = True):
        self.agent = FakeAgent(invoke_tool=invoke_tool)
        self.report_tool = None
        self.creation_args = None

    def create_email_report_loader_agent(self, **kwargs):
        self.creation_args = kwargs
        self.report_tool = gmail_assistant.GmailReportTool(**kwargs)
        return self.agent, self.report_tool


def test_load_emails_calls_maf_tool_and_returns_its_gmail_data(monkeypatch):
    emails = [make_email()]
    selected_date = date(2026, 10, 29)
    access_token = SecretStr("request-only-google-token")
    fetch_calls = []

    def fake_fetch_emails(**kwargs):
        fetch_calls.append(kwargs)
        return emails

    monkeypatch.setattr(gmail_assistant, "fetch_emails", fake_fetch_emails)
    runtime = FakeRuntime()

    loaded = asyncio.run(
        load_emails(
            selected_date=selected_date,
            access_token=access_token,
            runtime=runtime,
        )
    )

    assert loaded == emails
    assert runtime.creation_args == {
        "selected_date": selected_date,
        "access_token": access_token,
        "allow_local_oauth": False,
    }
    assert fetch_calls == [
        {
            "received_on": selected_date,
            "access_token": access_token,
            "allow_local_oauth": False,
        }
    ]
    assert runtime.agent.observed_result == {
        "count": 1,
        "messages": [
            {
                "id": "message-1",
                "sender": "sender@example.com",
                "subject": "Report source",
                "received_at": "2026-10-29T10:00:00Z",
                "body": "Private report source body.",
            }
        ],
    }
    assert "request-only-google-token" not in str(runtime.agent.observed_result)
    assert "request-only-google-token" not in str(runtime.agent.observed_prompt)


def test_load_emails_fails_if_maf_does_not_invoke_retrieval_tool(monkeypatch):
    monkeypatch.setattr(
        gmail_assistant,
        "fetch_emails",
        lambda **kwargs: pytest.fail("Gmail must only be fetched by the tool"),
    )
    runtime = FakeRuntime(invoke_tool=False)

    with pytest.raises(EmailLoadError, match="did not invoke"):
        asyncio.run(load_emails(runtime=runtime))


def test_load_emails_surfaces_gmail_tool_failures(monkeypatch):
    failure = GmailClientError("Gmail retrieval failed.")
    monkeypatch.setattr(
        gmail_assistant,
        "fetch_emails",
        lambda **kwargs: (_ for _ in ()).throw(failure),
    )
    runtime = FakeRuntime()

    with pytest.raises(EmailLoadError, match="tool failed") as exc_info:
        asyncio.run(load_emails(runtime=runtime))

    assert exc_info.value.__cause__ is failure
