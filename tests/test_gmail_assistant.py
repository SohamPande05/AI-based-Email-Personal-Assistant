import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from agent_framework import FunctionInvocationContext
from pydantic import SecretStr, ValidationError

from app.models.email import GmailMessage
from app.services import gmail_assistant
from app.services.ai_agent import EmailAnalysisRuntime
from app.services.gmail_client import GmailClientError
from app.settings import NvidiaNimSettings


def make_runtime() -> EmailAnalysisRuntime:
    return EmailAnalysisRuntime(
        object(),
        NvidiaNimSettings(
            api_key="test-api-key",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            _env_file=None,
        ),
    )


def make_message() -> GmailMessage:
    return GmailMessage(
        id="gmail-message-1",
        sender="sender@example.com",
        subject="Project timeline",
        received_at=datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc),
        snippet="The project timeline is ready.",
    )


async def invoke_tool(tool, arguments, function_invocation_kwargs):
    context = FunctionInvocationContext(
        function=tool,
        arguments=arguments,
        kwargs=function_invocation_kwargs,
    )
    return await tool.invoke(
        arguments=arguments,
        context=context,
        skip_parsing=True,
    )


def test_email_assistant_registers_and_calls_gmail_tool(monkeypatch):
    observed = {}
    connector = object()

    def make_connector(**kwargs):
        observed["connector"] = kwargs
        return connector

    class FakeAgent:
        def __init__(self, **kwargs):
            observed["agent"] = kwargs

        async def run(self, prompt, *, function_invocation_kwargs):
            observed["prompt"] = prompt
            [gmail_search] = observed["agent"]["tools"]
            observed["tool_result"] = await invoke_tool(
                gmail_search,
                {
                    "query": 'subject:"Project timeline"',
                    "after_date": date(2026, 12, 1),
                    "limit": 3,
                },
                function_invocation_kwargs,
            )
            return SimpleNamespace(text="I found the project timeline email.")

    tool_messages = []

    def search_messages(query, **kwargs):
        tool_messages.append((query, kwargs))
        return [make_message()], False

    monkeypatch.setattr(
        gmail_assistant,
        "OpenAIChatCompletionClient",
        make_connector,
    )
    monkeypatch.setattr(gmail_assistant, "Agent", FakeAgent)
    monkeypatch.setattr(gmail_assistant, "search_messages", search_messages)

    answer = asyncio.run(
        gmail_assistant.answer_email_question(
            make_runtime(),
            "Find the project timeline email.",
            access_token=SecretStr("secret-google-token"),
        )
    )

    assert answer == "I found the project timeline email."
    assert observed["agent"]["name"] == "GmailAssistant"
    assert observed["agent"]["instructions"] == (
        gmail_assistant.EMAIL_ASSISTANT_INSTRUCTIONS
    )
    assert observed["agent"]["client"] is connector
    assert len(observed["agent"]["tools"]) == 1
    assert observed["agent"]["tools"][0].name == "search_gmail"
    assert observed["connector"]["async_client"] is not None
    assert tool_messages == [
        (
            'subject:"Project timeline"',
            {
                "after_date": date(2026, 12, 1),
                "before_date": None,
                "max_results": 3,
                "include_body": False,
                "access_token": SecretStr("secret-google-token"),
                "allow_local_oauth": False,
            },
        )
    ]
    assert observed["tool_result"]["messages"] == [
        {
            "id": "gmail-message-1",
            "sender": "sender@example.com",
            "subject": "Project timeline",
            "received_at": "2026-12-20T10:00:00Z",
            "snippet": "The project timeline is ready.",
        }
    ]
    assert "secret-google-token" not in str(observed["agent"])
    assert "secret-google-token" not in str(observed["tool_result"])


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"query": "   "}, "query must not be empty"),
        ({"query": "in:anywhere invoice"}, "typed date fields and inbox scope"),
        ({"query": "invoice OR receipt"}, "Disjunction"),
        ({"query": "invoice", "limit": 0}, "greater than or equal to 1"),
        ({"query": "invoice", "limit": 11}, "less than or equal to 10"),
        ({"query": "invoice", "limit": True}, "integer"),
        (
            {
                "query": "invoice",
                "after_date": date(2026, 12, 2),
                "before_date": date(2026, 12, 1),
            },
            "on or before",
        ),
    ],
)
def test_gmail_tool_validates_input_before_search(monkeypatch, arguments, message):
    monkeypatch.setattr(
        gmail_assistant,
        "search_messages",
        lambda *args, **kwargs: pytest.fail("invalid inputs must not search Gmail"),
    )
    tool = gmail_assistant.GmailSearchTool()
    with pytest.raises(ValidationError, match=message):
        tool.search_gmail(**arguments)


def test_gmail_tool_returns_structured_empty_result_for_no_matches(monkeypatch):
    monkeypatch.setattr(
        gmail_assistant,
        "search_messages",
        lambda *args, **kwargs: ([], False),
    )

    result = gmail_assistant.GmailSearchTool().search_gmail("missing phrase")

    assert result == {"messages": [], "count": 0, "has_more": False}


def test_gmail_search_failure_is_not_converted_to_empty_result(monkeypatch):
    failure = GmailClientError("Gmail search failed.")
    monkeypatch.setattr(
        gmail_assistant,
        "search_messages",
        lambda *args, **kwargs: (_ for _ in ()).throw(failure),
    )

    tool = gmail_assistant.GmailSearchTool()
    with pytest.raises(GmailClientError, match="Gmail search failed"):
        tool.search_gmail("project")
    assert tool.failure is failure


def test_email_assistant_surfaces_tool_failure_after_agent_response(monkeypatch):
    failure = GmailClientError("Gmail search failed.")

    class FakeAgent:
        def __init__(self, **kwargs):
            self.search = kwargs["tools"][0]

        async def run(self, prompt, *, function_invocation_kwargs):
            try:
                await invoke_tool(
                    self.search,
                    {"query": "project"},
                    function_invocation_kwargs,
                )
            except GmailClientError:
                pass
            return SimpleNamespace(text="No matching emails were found.")

    monkeypatch.setattr(gmail_assistant, "Agent", FakeAgent)
    monkeypatch.setattr(
        gmail_assistant,
        "OpenAIChatCompletionClient",
        lambda **kwargs: object(),
    )
    monkeypatch.setattr(
        gmail_assistant,
        "search_messages",
        lambda *args, **kwargs: (_ for _ in ()).throw(failure),
    )

    with pytest.raises(GmailClientError, match="could not be completed"):
        asyncio.run(
            gmail_assistant.answer_email_question(
                make_runtime(),
                "Find the project email.",
            )
        )
