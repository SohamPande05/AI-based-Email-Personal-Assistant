"""Focused tests for optional, privacy-preserving Langfuse/OTel tracing."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from agent_framework import observability as maf_observability
from agent_framework.exceptions import ChatClientException
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import Link, SpanContext, Status, StatusCode, TraceFlags

from app import main as main_module
from app import observability
from app import run_pipeline
from app.models.analysis import EmailDetailsFields, EmailTriageFields
from app.models.email import Email
from app.services import ai_agent
from app.settings import LangfuseSettings, NvidiaNimSettings
from app.workflows import email_report


def _enabled_settings(
    *,
    capture_synthetic_content: bool = False,
    capture_content_on_failure: bool = False,
    content_max_chars: int = 8000,
) -> LangfuseSettings:
    return LangfuseSettings(
        enabled=True,
        capture_synthetic_content=capture_synthetic_content,
        capture_content_on_failure=capture_content_on_failure,
        content_max_chars=content_max_chars,
        secret_key="sk-lf-secret-private",
        project_id="project-test-id",
        base_url="https://cloud.langfuse.com",
        service_name="email-assistant-test",
        environment="test",
        _env_file=None,
    )


def _disabled_settings() -> LangfuseSettings:
    return LangfuseSettings(
        enabled=False,
        capture_synthetic_content=False,
        capture_content_on_failure=False,
        _env_file=None,
    )


def _make_email(email_id: str = "sensitive-gmail-id-999") -> Email:
    return Email(
        id=email_id,
        sender="alice.private@example.com",
        subject="Confidential Merger Term Sheet",
        received_at=datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc),
        body="SUPER_SECRET_BODY_DO_NOT_EXPORT token=secret-oauth-value",
    )


async def _async_return(value):
    return value


@pytest.fixture
def isolated_tracing(monkeypatch):
    """Provide an isolated TracerProvider + InMemorySpanExporter per test."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider(
        resource=Resource({
            "service.name": "email-assistant-test",
            "deployment.environment": "test",
            "secret.host.env": "MUST_NOT_EXPORT",
        })
    )

    monkeypatch.setattr(observability, "_configured", False)
    monkeypatch.setattr(observability, "_enabled", False)
    monkeypatch.setattr(observability, "_capture_synthetic_content_enabled", False)
    monkeypatch.setattr(observability, "_provider", None)
    monkeypatch.setattr(observability, "_owns_global_provider", False)
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)
    monkeypatch.setattr(
        trace,
        "get_tracer",
        lambda *args, **kwargs: provider.get_tracer(*args, **kwargs),
    )

    yield exporter, provider

    observability.flush_tracing()
    provider.shutdown()
    maf_observability.disable_instrumentation()


def _all_exported_text(spans) -> str:
    parts: list[str] = []
    for span in spans:
        parts.append(span.name)
        parts.append(span.status.description or "")
        for key, value in (span.attributes or {}).items():
            parts.append(str(key))
            parts.append(str(value))
        for key, value in span.resource.attributes.items():
            parts.append(str(key))
            parts.append(str(value))
        for event in span.events or ():
            parts.append(event.name)
            for key, value in (event.attributes or {}).items():
                parts.append(str(key))
                parts.append(str(value))
        for link in span.links or ():
            for key, value in (link.attributes or {}).items():
                parts.append(str(key))
                parts.append(str(value))
    return "\n".join(parts)


def test_tracing_disabled_by_default_sets_no_provider_and_disables_maf(
    monkeypatch,
):
    monkeypatch.setenv("ENABLE_SENSITIVE_DATA", "true")
    monkeypatch.setattr(observability, "_configured", False)
    monkeypatch.setattr(observability, "_enabled", False)
    monkeypatch.setattr(observability, "_provider", None)
    monkeypatch.setattr(observability, "_owns_global_provider", False)

    enabled = observability.configure_tracing(_disabled_settings())

    assert enabled is False
    assert observability.is_tracing_enabled() is False
    assert isinstance(observability.get_tracer(), trace.NoOpTracer)
    assert maf_observability.OBSERVABILITY_SETTINGS.enable_instrumentation is False
    assert maf_observability.OBSERVABILITY_SETTINGS.enable_sensitive_data is False


def test_configure_tracing_protects_against_duplicate_initialization_and_sensitive_env(
    isolated_tracing,
    monkeypatch,
):
    exporter, provider = isolated_tracing
    monkeypatch.setenv("ENABLE_SENSITIVE_DATA", "true")

    first = observability.configure_tracing(
        _enabled_settings(),
        span_exporter=exporter,
        batch=False,
    )
    second = observability.configure_tracing(
        _enabled_settings(),
        span_exporter=exporter,
        batch=False,
    )

    assert first is True
    assert second is True
    assert maf_observability.OBSERVABILITY_SETTINGS.enable_instrumentation is True
    assert maf_observability.OBSERVABILITY_SETTINGS.enable_sensitive_data is False
    assert maf_observability.OBSERVABILITY_SETTINGS.enable_message_events is False

    # Exactly one SanitizingSpanExporter processor should be added (no duplicates).
    with observability.start_span(
        "email.analysis",
        attributes={"app.component": "email_analysis", "app.provider": "nvidia_nim"},
    ):
        pass

    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "email.analysis"


def test_sanitizing_exporter_strips_events_error_text_and_unsafe_attributes(
    isolated_tracing,
):
    exporter, provider = isolated_tracing
    observability.configure_tracing(
        _enabled_settings(),
        span_exporter=exporter,
        batch=False,
    )
    tracer = provider.get_tracer("test.privacy")

    with tracer.start_as_current_span(
        "chat nvidia/nemotron-3.5-lightning-30b-a3b",
        attributes={
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.request.model": "nvidia/nemotron-3.5-lightning-30b-a3b",
            "gen_ai.usage.input_tokens": 120,
            "gen_ai.usage.output_tokens": 45,
            "gen_ai.input.messages": '[{"role":"user","content":"SECRET_PROMPT"}]',
            "gen_ai.output.messages": '[{"role":"assistant","content":"SECRET_OUTPUT"}]',
            "gen_ai.system_instructions": "SECRET_SYSTEM_INSTRUCTIONS",
            "gen_ai.tool.call.arguments": '{"query":"payroll"}',
            "gen_ai.tool.call.result": '{"snippet":"SECRET_SNIPPET"}',
            "gen_ai.conversation.id": "user_secret_123",
            "gen_ai.response.id": "resp_secret_456",
            "email_id": "sensitive-gmail-id-999",
            "owner_subject": "clerk_user_secret",
            "mailbox_key": "clerk:user_secret",
            "api_key": "nvapi-secret-key",
            "error.type": "EmailAnalysisError",
        },
        links=[
            Link(
                context=SpanContext(
                    trace_id=0x12345678901234567890123456789012,
                    span_id=0x1234567890123456,
                    is_remote=True,
                    trace_flags=TraceFlags(TraceFlags.SAMPLED),
                ),
                attributes={
                    "app.component": "linked_component",
                    "email.body": "SECRET_LINK_BODY",
                    "api_key": "SECRET_LINK_KEY",
                },
            )
        ],
    ) as span:
        span.add_event(
            "gen_ai.user.message",
            {"content": "SUPER_SECRET_EVENT_CONTENT"},
        )
        span.record_exception(RuntimeError("sk-lf-secret-private body leaked"))
        span.set_status(Status(StatusCode.ERROR, "raw exception secret text"))

    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    exported = spans[0]
    assert exported.events == ()
    assert exported.status.status_code == StatusCode.ERROR
    assert not exported.status.description
    assert exported.attributes["gen_ai.request.model"] == (
        "nvidia/nemotron-3.5-lightning-30b-a3b"
    )
    assert exported.attributes["gen_ai.usage.input_tokens"] == 120
    assert exported.attributes["gen_ai.usage.output_tokens"] == 45
    assert exported.attributes["error.type"] == "EmailAnalysisError"
    assert "secret.host.env" not in exported.resource.attributes
    assert len(exported.links) == 1
    assert exported.links[0].attributes == {"app.component": "linked_component"}

    serialized = _all_exported_text(spans)
    for forbidden in (
        "SECRET_PROMPT",
        "SECRET_OUTPUT",
        "SECRET_SYSTEM_INSTRUCTIONS",
        "SECRET_SNIPPET",
        "SUPER_SECRET_EVENT_CONTENT",
        "sensitive-gmail-id-999",
        "clerk_user_secret",
        "clerk:user_secret",
        "nvapi-secret-key",
        "sk-lf-secret-private",
        "raw exception secret text",
        "SECRET_LINK_BODY",
        "SECRET_LINK_KEY",
        "MUST_NOT_EXPORT",
    ):
        assert forbidden not in serialized


def test_tracing_flushes_but_remains_active_across_lifecycle_boundaries(
    isolated_tracing,
):
    exporter, _ = isolated_tracing

    for cycle in range(2):
        with observability.open_tracing(
            _enabled_settings(),
            span_exporter=exporter,
            batch=False,
        ) as enabled:
            assert enabled is True
            with observability.start_span(f"lifecycle.{cycle}"):
                pass

    spans = exporter.get_finished_spans()
    assert [span.name for span in spans] == ["lifecycle.0", "lifecycle.1"]


def test_otlp_exporter_uses_langfuse_bearer_auth_and_project_header(monkeypatch):
    captured = {}

    def fake_exporter(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(observability, "OTLPSpanExporter", fake_exporter)

    observability._build_otlp_exporter(_enabled_settings())

    assert captured["endpoint"] == (
        "https://cloud.langfuse.com/api/public/otel/v1/traces"
    )
    assert captured["headers"] == {
        "Authorization": "Bearer sk-lf-secret-private",
        "langfuse-project-id": "project-test-id",
        "x-langfuse-ingestion-version": "4",
    }


def test_synthetic_capture_exports_only_marked_agent_content(isolated_tracing):
    exporter, provider = isolated_tracing
    settings = _enabled_settings(capture_synthetic_content=True)
    observability.configure_tracing(
        settings,
        span_exporter=exporter,
        batch=False,
    )

    assert maf_observability.OBSERVABILITY_SETTINGS.enable_sensitive_data is True
    assert maf_observability.OBSERVABILITY_SETTINGS.enable_message_events is True

    with observability.synthetic_content_capture_scope():
        with provider.get_tracer("test.synthetic").start_as_current_span(
            "invoke_agent SyntheticTestAgent",
            attributes={
                "gen_ai.input.messages": '[{"role":"user","content":"synthetic input"}]',
                "gen_ai.output.messages": (
                    '[{"role":"assistant","content":"synthetic output"}]'
                ),
                "gen_ai.system_instructions": "synthetic-only instructions",
                "email.body": "must not pass through arbitrary attributes",
            },
        ):
            pass

    [span] = exporter.get_finished_spans()
    assert span.attributes["app.capture_mode"] == "synthetic"
    assert span.attributes["gen_ai.input.messages"] == (
        '[{"role":"user","content":"synthetic input"}]'
    )
    assert span.attributes["gen_ai.output.messages"] == (
        '[{"role":"assistant","content":"synthetic output"}]'
    )
    assert span.attributes["gen_ai.system_instructions"] == (
        "synthetic-only instructions"
    )
    assert "email.body" not in span.attributes


def test_synthetic_capture_scope_is_rejected_when_not_configured(
    isolated_tracing,
):
    with pytest.raises(RuntimeError, match="not enabled"):
        with observability.synthetic_content_capture_scope():
            pytest.fail("the capture scope must reject disabled settings")


def test_synthetic_langfuse_endpoint_uses_only_fixed_local_email(
    monkeypatch,
):
    observed = {}
    runtime = object()
    app_state = SimpleNamespace(
        auth_settings=SimpleNamespace(app_env="development"),
        langfuse_settings=SimpleNamespace(
            enabled=True,
            capture_synthetic_content=True,
        ),
        email_analysis_runtime=runtime,
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=app_state),
        client=SimpleNamespace(host="127.0.0.1"),
    )

    async def fake_analyze_email(email, *, runtime):
        observed["email"] = email
        observed["runtime"] = runtime

    monkeypatch.setattr(main_module, "analyze_email", fake_analyze_email)
    monkeypatch.setattr(main_module, "flush_tracing", lambda: True)
    monkeypatch.setattr(observability, "_capture_synthetic_content_enabled", True)

    result = asyncio.run(main_module.langfuse_synthetic_trace(request))

    assert result == {"message": "Synthetic Langfuse trace sent."}
    assert observed["runtime"] is runtime
    assert observed["email"].id == "synthetic-langfuse-test"
    assert observed["email"].sender == "sender@example.invalid"
    assert "synthetic test content" in observed["email"].body.lower()


def test_synthetic_langfuse_endpoint_rejects_non_loopback_requests(monkeypatch):
    app_state = SimpleNamespace(
        auth_settings=SimpleNamespace(app_env="development"),
        langfuse_settings=SimpleNamespace(
            enabled=True,
            capture_synthetic_content=True,
        ),
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=app_state),
        client=SimpleNamespace(host="198.51.100.10"),
    )
    monkeypatch.setattr(
        main_module,
        "analyze_email",
        lambda *_args, **_kwargs: pytest.fail(
            "non-loopback requests must not analyze an email"
        ),
    )

    with pytest.raises(main_module.HTTPException) as exc_info:
        asyncio.run(main_module.langfuse_synthetic_trace(request))

    assert exc_info.value.status_code == 404


def test_sanitizing_exporter_swallows_export_failures_without_leaking_details(
    caplog,
):
    class FailingExporter(SpanExporter):
        def export(self, spans):
            raise RuntimeError("https://langfuse.example?secret=do-not-log")

        def shutdown(self):
            raise RuntimeError("shutdown secret detail")

    wrapper = observability.SanitizingSpanExporter(FailingExporter())
    assert wrapper.export([]) == SpanExportResult.FAILURE
    wrapper.shutdown()
    assert "error_type=RuntimeError" in caplog.text
    assert "do-not-log" not in caplog.text
    assert "shutdown secret detail" not in caplog.text


def test_workflow_tracing_captures_stages_retries_and_excludes_email_data(
    isolated_tracing,
    monkeypatch,
):
    exporter, _ = isolated_tracing
    observability.configure_tracing(
        _enabled_settings(),
        span_exporter=exporter,
        batch=False,
    )
    email = _make_email()
    calls = []

    class FakeAgent:
        def __init__(self, role):
            self.role = role
            self.client = SimpleNamespace(
                model="nvidia/nemotron-3.5-lightning-30b-a3b"
            )

        async def run(self, prompt, *, options):
            attempt = sum(item == self.role for item in calls) + 1
            calls.append(self.role)
            if self.role == "triage" and attempt == 1:
                raise ChatClientException("transient provider secret detail")
            if self.role == "triage":
                return SimpleNamespace(
                    value=EmailTriageFields(
                        summary="CONFIDENTIAL_SUMMARY",
                        category="work",
                        is_important=True,
                        priority="high",
                    )
                )
            return SimpleNamespace(
                value=EmailDetailsFields(
                    action_items=[{"task": "CONFIDENTIAL_TASK", "deadline": None}],
                    deadlines=[],
                    events=[],
                )
            )

    runtime = ai_agent.EmailAnalysisRuntime(
        object(),
        NvidiaNimSettings(
            api_key="nvapi-test-secret",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            _env_file=None,
        ),
    )
    monkeypatch.setattr(
        runtime,
        "create_specialist_agent",
        lambda role: FakeAgent(role),
    )

    async def no_sleep(_delay):
        return None

    monkeypatch.setattr(ai_agent.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(email_report, "create_repository_from_env", lambda: None)
    monkeypatch.setattr(email_report, "mailbox_key_from_env", lambda: "test-mailbox")
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_return([email]),
    )

    with observability.report_trigger_scope("cli"):
        report = asyncio.run(
            email_report.generate_report(analysis_runtime=runtime)
        )

    assert report.total_emails == 1
    spans = exporter.get_finished_spans()
    span_names = [span.name for span in spans]
    assert "report.run" in span_names
    assert "report.load_emails" in span_names
    assert "email.process" in span_names
    assert "email.analysis" in span_names
    assert "email.analysis.stage" in span_names
    assert "report.aggregate" in span_names
    assert "workflow.run" in span_names

    triage_stage = next(
        span
        for span in spans
        if span.name == "email.analysis.stage"
        and span.attributes.get("app.stage") == "triage"
    )
    assert triage_stage.attributes["app.attempt"] == 2
    assert triage_stage.attributes["app.retry_count"] == 1
    assert triage_stage.attributes["app.outcome"] == "success"
    assert triage_stage.attributes["app.provider"] == "nvidia_nim"

    run_span = next(span for span in spans if span.name == "report.run")
    assert run_span.attributes["app.trigger"] == "cli"
    assert run_span.attributes["app.email_count"] == 1
    assert run_span.attributes["app.successful_count"] == 1
    assert run_span.attributes["app.failed_count"] == 0
    assert run_span.attributes["app.outcome"] == "success"

    serialized = _all_exported_text(spans)
    for forbidden in (
        email.id,
        email.sender,
        email.subject,
        "SUPER_SECRET_BODY_DO_NOT_EXPORT",
        "secret-oauth-value",
        "CONFIDENTIAL_SUMMARY",
        "CONFIDENTIAL_TASK",
        "nvapi-test-secret",
        "transient provider secret detail",
    ):
        assert forbidden not in serialized


def test_stream_early_close_ends_run_span_without_context_error(
    isolated_tracing,
    monkeypatch,
):
    exporter, _ = isolated_tracing
    observability.configure_tracing(
        _enabled_settings(),
        span_exporter=exporter,
        batch=False,
    )
    monkeypatch.setattr(email_report, "create_repository_from_env", lambda: None)
    monkeypatch.setattr(email_report, "mailbox_key_from_env", lambda: "test-mailbox")
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_return([_make_email()]),
    )

    async def exercise():
        gen = email_report.stream_report_events()
        first = await gen.__anext__()
        assert isinstance(first, email_report.WorkflowStarted)
        await gen.aclose()

    asyncio.run(exercise())
    run_spans = [s for s in exporter.get_finished_spans() if s.name == "report.run"]
    assert len(run_spans) == 1


def test_history_persistence_failure_marks_report_trace_as_error(
    isolated_tracing,
    monkeypatch,
):
    exporter, _ = isolated_tracing
    observability.configure_tracing(
        _enabled_settings(),
        span_exporter=exporter,
        batch=False,
    )

    class FailingRepository:
        def finish_run(self, _run_id):
            return None

        def save_daily_history(self, *_args):
            raise RuntimeError("sensitive persistence details")

    context = email_report._RunContext(
        emails=[],
        repository=FailingRepository(),
        run_id=uuid4(),
        records={},
        mailbox_key="test-mailbox",
        report_date=datetime.now(timezone.utc).date(),
    )
    preparation = email_report._RunPreparation(
        repository=context.repository,
        mailbox_key=context.mailbox_key,
        report_date=context.report_date,
    )
    monkeypatch.setattr(
        email_report,
        "_prepare_run",
        lambda *_args, **_kwargs: preparation,
    )
    monkeypatch.setattr(email_report, "_start_run", lambda *_args, **_kwargs: context)
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_return([]),
    )

    async def consume():
        async for _event in email_report.stream_report_events():
            pass

    with pytest.raises(RuntimeError, match="sensitive persistence details"):
        asyncio.run(consume())

    spans = exporter.get_finished_spans()
    run_span = next(span for span in spans if span.name == "report.run")
    history_span = next(
        span for span in spans if span.name == "report.persist_history"
    )
    for span in (run_span, history_span):
        assert span.status.status_code == StatusCode.ERROR
        assert span.status.description is None
        assert span.attributes["error.type"] == "RuntimeError"
    assert "sensitive persistence details" not in _all_exported_text(spans)


def test_api_lifespan_and_cli_manage_tracing_lifecycle_order(monkeypatch):
    events = []

    @contextmanager
    def fake_open_tracing(*_args, **_kwargs):
        events.append("tracing_started")
        try:
            yield True
        finally:
            events.append("tracing_stopped")

    @asynccontextmanager
    async def fake_open_runtime():
        events.append("runtime_started")
        try:
            yield object()
        finally:
            events.append("runtime_stopped")

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "development")
    monkeypatch.setenv("GMAIL_LOCAL_OAUTH_ENABLED", "false")
    monkeypatch.setenv("API_TRUSTED_HOSTS", '["testserver","localhost","127.0.0.1"]')
    monkeypatch.setattr(main_module, "open_tracing", fake_open_tracing)
    monkeypatch.setattr(main_module, "open_email_analysis_runtime", fake_open_runtime)

    with TestClient(main_module.app) as client:
        assert client.get("/frontend-config").status_code == 200

    assert events == [
        "tracing_started",
        "runtime_started",
        "runtime_stopped",
        "tracing_stopped",
    ]

    events.clear()
    monkeypatch.setattr(run_pipeline, "open_tracing", fake_open_tracing)
    monkeypatch.setattr(run_pipeline, "open_email_analysis_runtime", fake_open_runtime)

    async def fake_main(_runtime):
        events.append("pipeline_ran")

    monkeypatch.setattr(run_pipeline, "main", fake_main)
    assert run_pipeline.run_cli() == 0
    assert events == [
        "tracing_started",
        "runtime_started",
        "pipeline_ran",
        "runtime_stopped",
        "tracing_stopped",
    ]


def test_failure_capture_exports_redacted_input_and_output_only_on_failure(
    isolated_tracing,
    monkeypatch,
):
    exporter, _ = isolated_tracing
    monkeypatch.setenv("APP_ENV", "development")
    observability.configure_tracing(
        _enabled_settings(capture_content_on_failure=True, content_max_chars=500),
        span_exporter=exporter,
        batch=False,
    )

    class FailingAgent:
        def __init__(self, mode):
            self.mode = mode
            self.client = SimpleNamespace(
                model="nvidia/nemotron-3.5-lightning-30b-a3b"
            )

        async def run(self, _prompt, *, options):
            if self.mode == "ok":
                return SimpleNamespace(
                    value=EmailTriageFields(
                        summary="SUCCESS_SUMMARY_MUST_NOT_EXPORT",
                        category="work",
                        is_important=False,
                        priority="low",
                    )
                )
            if self.mode == "invalid_schema":
                return SimpleNamespace(value={"summary": "BROKEN_SCHEMA_PAYLOAD"})
            if self.mode == "no_value":
                return SimpleNamespace(value=None, text="UNPARSED_RAW_MODEL_TEXT")
            raise ChatClientException("provider timeout detail")

    async def no_sleep(_delay):
        return None

    monkeypatch.setattr(ai_agent.asyncio, "sleep", no_sleep)

    # 1. Success must NOT export input/output even when failure capture is enabled.
    ok_fields, _ = asyncio.run(
        ai_agent.run_specialist(
            FailingAgent("ok"),
            "SUCCESS_PROMPT_MUST_NOT_EXPORT",
            EmailTriageFields,
            email_id="email-ok",
            stage="triage",
        )
    )
    assert ok_fields.summary == "SUCCESS_SUMMARY_MUST_NOT_EXPORT"

    # 2. Invalid structured output exports prompt + invalid value.
    with pytest.raises(ai_agent.EmailAnalysisError):
        asyncio.run(
            ai_agent.run_specialist(
                FailingAgent("invalid_schema"),
                "FAILED_SCHEMA_PROMPT Bearer supersecrettoken123",
                EmailTriageFields,
                email_id="email-bad-schema",
                stage="triage",
            )
        )

    # 3. Missing structured value exports prompt + raw text output.
    with pytest.raises(ai_agent.EmailAnalysisError):
        asyncio.run(
            ai_agent.run_specialist(
                FailingAgent("no_value"),
                "FAILED_NONE_PROMPT nvapi-1234567890abcdef",
                EmailTriageFields,
                email_id="email-none",
                stage="details",
            )
        )

    # 4. Provider exception exports prompt + sanitized error marker (no raw exc text).
    with pytest.raises(ai_agent.EmailAnalysisError):
        asyncio.run(
            ai_agent.run_specialist(
                FailingAgent("exc"),
                "FAILED_EXC_PROMPT sk-lf-secret-private-key",
                EmailTriageFields,
                email_id="email-exc",
                stage="triage",
            )
        )

    spans = [
        s for s in exporter.get_finished_spans() if s.name == "email.analysis.stage"
    ]
    assert len(spans) == 4

    ok_span, schema_span, none_span, exc_span = spans
    assert "langfuse.observation.input" not in ok_span.attributes
    assert "langfuse.observation.output" not in ok_span.attributes
    assert "SUCCESS_PROMPT_MUST_NOT_EXPORT" not in _all_exported_text([ok_span])
    assert "SUCCESS_SUMMARY_MUST_NOT_EXPORT" not in _all_exported_text([ok_span])

    assert schema_span.status.status_code == StatusCode.ERROR
    assert schema_span.attributes["app.capture_mode"] == "failure"
    assert "FAILED_SCHEMA_PROMPT" in schema_span.attributes["langfuse.observation.input"]
    assert "supersecrettoken123" not in schema_span.attributes["langfuse.observation.input"]
    assert "[REDACTED]" in schema_span.attributes["langfuse.observation.input"]
    assert "BROKEN_SCHEMA_PAYLOAD" in schema_span.attributes["langfuse.observation.output"]

    assert none_span.status.status_code == StatusCode.ERROR
    assert "FAILED_NONE_PROMPT" in none_span.attributes["langfuse.observation.input"]
    assert "nvapi-1234567890abcdef" not in none_span.attributes["langfuse.observation.input"]
    assert "UNPARSED_RAW_MODEL_TEXT" in none_span.attributes["langfuse.observation.output"]

    assert exc_span.status.status_code == StatusCode.ERROR
    assert "FAILED_EXC_PROMPT" in exc_span.attributes["langfuse.observation.input"]
    assert "sk-lf-secret-private-key" not in exc_span.attributes["langfuse.observation.input"]
    assert exc_span.attributes["langfuse.observation.output"] == "error:ChatClientException"
    assert "provider timeout detail" not in _all_exported_text([exc_span])


def test_failure_capture_strips_content_when_span_is_not_error(isolated_tracing):
    exporter, _ = isolated_tracing
    observability.configure_tracing(
        _enabled_settings(capture_content_on_failure=True),
        span_exporter=exporter,
        batch=False,
    )

    with observability.start_span("email.analysis.stage") as span:
        observability.record_failure_io(
            span,
            input_text="SHOULD_BE_STRIPPED_ON_OK",
            output_text="SHOULD_BE_STRIPPED_OUTPUT",
        )

    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    assert "langfuse.observation.input" not in spans[0].attributes
    assert "langfuse.observation.output" not in spans[0].attributes
    assert "SHOULD_BE_STRIPPED_ON_OK" not in _all_exported_text(spans)


def test_failure_capture_is_blocked_when_app_env_is_production(
    isolated_tracing,
    monkeypatch,
):
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValueError, match="APP_ENV=production"):
        observability.configure_tracing(
            _enabled_settings(capture_content_on_failure=True),
            span_exporter=isolated_tracing[0],
            batch=False,
        )


def test_failure_capture_truncates_large_payloads(isolated_tracing):
    exporter, _ = isolated_tracing
    observability.configure_tracing(
        _enabled_settings(capture_content_on_failure=True, content_max_chars=40),
        span_exporter=exporter,
        batch=False,
    )

    with observability.start_span("email.analysis.stage") as span:
        observability.record_failure_io(
            span,
            input_text="A" * 200,
            output_text="B" * 200,
        )
        observability.record_span_error(span, RuntimeError("boom"))

    [exported] = exporter.get_finished_spans()
    assert exported.attributes["langfuse.observation.input"] == (
        "A" * 40 + "...[truncated]"
    )
    assert exported.attributes["langfuse.observation.output"] == (
        "B" * 40 + "...[truncated]"
    )
