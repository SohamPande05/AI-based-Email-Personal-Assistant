import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

from app.models.analysis import (
    EmailDetailsFields,
    EmailTriageFields,
)
from app.models.email import Email
from app.workflows.email_analysis import build_email_analysis_workflow


class FakeRuntime:
    def __init__(self):
        self.calls = []

    def create_specialist_agent(self, role):
        return FakeAgent(role, self.calls)


class FakeAgent:
    def __init__(self, role, calls):
        self.role = role
        self.calls = calls

    async def run(self, prompt, *, options):
        payload = json.loads(prompt.split("\n", 1)[1])
        self.calls.append((self.role, payload, options["response_format"]))
        outputs = {
            "triage": EmailTriageFields(
                summary="The project report is due Friday.",
                category="work",
                is_important=True,
                priority="high",
            ),
            "details": EmailDetailsFields(
                action_items=[
                    {"task": "Submit the report", "deadline": "Friday"}
                ],
                deadlines=["Friday"],
                events=["Project review on Monday at 10 AM"],
            ),
        }
        return SimpleNamespace(value=outputs[self.role])


def test_email_analysis_workflow_chains_specialists_with_scoped_handoffs():
    email = Email(
        id="email-123",
        sender="manager@example.com",
        subject="Project report",
        received_at=datetime(2026, 10, 15, 7, 30, tzinfo=timezone.utc),
        body="Submit the report by Friday. Project review on Monday at 10 AM.",
    )
    runtime = FakeRuntime()
    workflow = build_email_analysis_workflow(runtime)

    result = asyncio.run(workflow.run(email))

    assert [role for role, _, _ in runtime.calls] == ["triage", "details"]
    triage_payload = runtime.calls[0][1]
    details_payload = runtime.calls[1][1]
    expected_source = {
        "sender": email.sender,
        "subject": email.subject,
        "received_at": email.received_at.isoformat(),
        "body": email.body,
    }
    assert triage_payload == {"email": expected_source}
    assert details_payload == {
        "email": expected_source,
        "preceding_stage_output": {
            "summary": "The project report is due Friday.",
            "category": "work",
            "is_important": True,
            "priority": "high",
        },
    }

    [analysis] = result.get_outputs()
    assert analysis.email_id == email.id
    assert analysis.summary == "The project report is due Friday."
    assert analysis.action_items[0].task == "Submit the report"
    assert analysis.deadlines == ["Friday"]
    assert analysis.events == ["Project review on Monday at 10 AM"]
