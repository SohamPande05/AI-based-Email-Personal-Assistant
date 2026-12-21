"""Optional, privacy-preserving OpenTelemetry tracing for Langfuse."""

from __future__ import annotations

import atexit
import contextvars
import logging
import os
import re
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from agent_framework import observability as maf_observability
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanProcessor,
    SpanExportResult,
)
from opentelemetry.trace import Link, Span, SpanKind, Status, StatusCode, Tracer
from opentelemetry.util.types import AttributeValue

from app.settings import LangfuseSettings

logger = logging.getLogger(__name__)

TRACER_NAME = "app.email_assistant"
_ERROR_TYPE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_MAX_ERROR_TYPE_LENGTH = 120

# Strict allowlist of non-sensitive operational attributes permitted for export.
ALLOWED_SPAN_ATTRIBUTES: frozenset[str] = frozenset({
    # OpenTelemetry GenAI operational metadata (no content, prompts, or IDs)
    "gen_ai.operation.name",
    "gen_ai.provider.name",
    "gen_ai.system",
    "gen_ai.request.model",
    "gen_ai.response.model",
    "gen_ai.request.max_tokens",
    "gen_ai.request.temperature",
    "gen_ai.request.top_p",
    "gen_ai.request.choice.count",
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.cache_creation.input_tokens",
    "gen_ai.usage.cache_read.input_tokens",
    "gen_ai.usage.reasoning.output_tokens",
    "gen_ai.response.finish_reasons",
    "gen_ai.agent.name",
    "gen_ai.tool.name",
    "gen_ai.tool.type",
    # MAF workflow structural metadata (static names/types only)
    "workflow.name",
    "executor.id",
    "executor.type",
    "message.type",
    "message.destination_executor_id",
    "edge_group.type",
    "edge_group.delivered",
    "edge_group.delivery_status",
    # Error class metadata only (never messages or tracebacks)
    "error.type",
    "build.error.type",
    # Application operational metadata
    "app.component",
    "app.trigger",
    "app.stage",
    "app.provider",
    "app.model",
    "app.attempt",
    "app.retry_count",
    "app.max_attempts",
    "app.outcome",
    "app.reused",
    "app.deferred",
    "app.email_count",
    "app.successful_count",
    "app.failed_count",
    "app.stages_count",
    "app.capture_mode",
})

ALLOWED_RESOURCE_ATTRIBUTES: frozenset[str] = frozenset({
    "service.name",
    "service.version",
    "deployment.environment",
})

_ERROR_TYPE_ATTRIBUTES: frozenset[str] = frozenset({
    "error.type",
    "build.error.type",
})
_SYNTHETIC_CAPTURE_ATTRIBUTE = "_app.synthetic_content_capture"
_FAILURE_CAPTURE_ATTRIBUTE = "_app.failure_content_capture"
_CONTENT_SPAN_ATTRIBUTES = frozenset({
    "gen_ai.input.messages",
    "gen_ai.output.messages",
    "gen_ai.system_instructions",
})
_FAILURE_CONTENT_ATTRIBUTES = frozenset({
    "langfuse.observation.input",
    "langfuse.observation.output",
})
_DEFAULT_CONTENT_MAX_CHARS = 8000
_SECRET_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?(?:bearer|basic)\s+)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"\b(?:nvapi|sk-lf|pk-lf|sk_test|sk_live|pk_test|pk_live|ya29|AIza)[A-Za-z0-9._-]{6,}"), "[REDACTED]"),
    (re.compile(r"(?i)([\"']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|secret[_-]?key|password|client[_-]?secret)[\"']?\s*[:=]\s*[\"']?)([^\"'\s&,;}]+)"), r"\1[REDACTED]"),
)

_state_lock = threading.Lock()
_configured = False
_enabled = False
_capture_synthetic_content_enabled = False
_capture_content_on_failure_enabled = False
_content_max_chars = _DEFAULT_CONTENT_MAX_CHARS
_provider: TracerProvider | None = None
_span_processor: BatchSpanProcessor | SimpleSpanProcessor | None = None
_owns_global_provider = False
_flush_timeout_seconds = 5.0
_current_trigger: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "langfuse_current_trigger",
    default=None,
)
_capture_synthetic_content: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "langfuse_capture_synthetic_content",
    default=False,
)


def get_current_trigger() -> str | None:
    """Return the active operational trigger label, if set."""
    return _current_trigger.get()


@contextmanager
def report_trigger_scope(trigger: str) -> Iterator[None]:
    """Tag spans created in this async/sync scope with a non-sensitive trigger."""
    token = _current_trigger.set(trigger)
    try:
        yield
    finally:
        _current_trigger.reset(token)


@contextmanager
def synthetic_content_capture_scope() -> Iterator[None]:
    """Allow content export only for the fixed, non-Gmail synthetic trace path."""
    if not _capture_synthetic_content_enabled:
        raise RuntimeError(
            "Synthetic content capture is not enabled in Langfuse settings."
        )
    token = _capture_synthetic_content.set(True)
    try:
        yield
    finally:
        _capture_synthetic_content.reset(token)


class _SyntheticContentMarkerProcessor(SpanProcessor):
    """Mark only spans started inside the synthetic test capture scope."""

    def on_start(self, span, parent_context=None) -> None:
        if _capture_synthetic_content.get():
            span.set_attribute(_SYNTHETIC_CAPTURE_ATTRIBUTE, True)

    def on_end(self, span) -> None:
        return None

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def sanitize_error_type(error: BaseException | str) -> str:
    """Return a bounded, identifier-safe error type name."""
    raw = error if isinstance(error, str) else type(error).__name__
    if len(raw) > _MAX_ERROR_TYPE_LENGTH or not _ERROR_TYPE_PATTERN.fullmatch(raw):
        return "Error"
    return raw


def _is_safe_scalar(value: Any) -> bool:
    return isinstance(value, (str, bool, int, float))


def _sanitize_attribute_value(key: str, value: Any) -> AttributeValue | None:
    if key in _ERROR_TYPE_ATTRIBUTES:
        return sanitize_error_type(str(value)) if value is not None else None
    if _is_safe_scalar(value):
        return value
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        items = list(value)
        if all(_is_safe_scalar(item) for item in items):
            return tuple(items)
    return None


def sanitize_attributes(
    attributes: Mapping[str, Any] | None,
) -> dict[str, AttributeValue]:
    """Filter attributes strictly to the non-sensitive allowlist."""
    if not attributes:
        return {}
    sanitized: dict[str, AttributeValue] = {}
    for key, value in attributes.items():
        if key not in ALLOWED_SPAN_ATTRIBUTES or value is None:
            continue
        safe_value = _sanitize_attribute_value(key, value)
        if safe_value is not None:
            sanitized[key] = safe_value
    return sanitized


def _sanitize_resource(resource: Resource | None) -> Resource:
    if resource is None:
        return Resource.get_empty()
    safe_attrs = {
        key: value
        for key, value in resource.attributes.items()
        if key in ALLOWED_RESOURCE_ATTRIBUTES and _is_safe_scalar(value)
    }
    return Resource(safe_attrs)


def is_failure_content_capture_enabled() -> bool:
    """Return whether opt-in failure-only agent I/O capture is active."""
    return _enabled and _capture_content_on_failure_enabled


def redact_and_truncate_content(
    value: str,
    max_chars: int | None = None,
) -> str:
    """Redact common credential patterns and bound debug trace payload size."""
    redacted = value
    for pattern, replacement in _SECRET_REDACTION_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    limit = _content_max_chars if max_chars is None else max_chars
    limit = max(1, min(limit, 32000))
    if len(redacted) > limit:
        return redacted[:limit] + "...[truncated]"
    return redacted


def sanitize_span(span: ReadableSpan) -> ReadableSpan:
    """Return a copy of a finished span with events, error text, and unsafe attrs removed."""
    safe_attributes = sanitize_attributes(span.attributes)
    if span.attributes.get(_SYNTHETIC_CAPTURE_ATTRIBUTE) is True:
        safe_attributes["app.capture_mode"] = "synthetic"
        for key in _CONTENT_SPAN_ATTRIBUTES:
            value = span.attributes.get(key)
            if isinstance(value, str):
                safe_attributes[key] = value
    elif (
        span.attributes.get(_FAILURE_CAPTURE_ATTRIBUTE) is True
        and span.status.status_code == StatusCode.ERROR
    ):
        safe_attributes["app.capture_mode"] = "failure"
        for key in _FAILURE_CONTENT_ATTRIBUTES:
            value = span.attributes.get(key)
            if isinstance(value, str):
                safe_attributes[key] = redact_and_truncate_content(value)
    safe_links = tuple(
        Link(
            context=link.context,
            attributes=sanitize_attributes(link.attributes),
        )
        for link in span.links
    )
    if span.status.status_code == StatusCode.ERROR:
        safe_status = Status(StatusCode.ERROR)
    else:
        safe_status = Status(span.status.status_code)

    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=_sanitize_resource(span.resource),
        attributes=safe_attributes,
        events=(),
        links=safe_links,
        kind=span.kind,
        instrumentation_scope=span.instrumentation_scope,
        status=safe_status,
        start_time=span.start_time,
        end_time=span.end_time,
    )


class SanitizingSpanExporter(SpanExporter):
    """Wrap any SpanExporter to enforce the privacy allowlist before export."""

    def __init__(self, exporter: SpanExporter) -> None:
        self._exporter = exporter

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        sanitized_spans = [sanitize_span(span) for span in spans]
        try:
            return self._exporter.export(sanitized_spans)
        except Exception as exc:
            logger.warning(
                "Trace export failed; error_type=%s.",
                sanitize_error_type(exc),
            )
            return SpanExportResult.FAILURE

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        try:
            return self._exporter.force_flush(timeout_millis=timeout_millis)
        except Exception as exc:
            logger.warning(
                "Trace flush failed; error_type=%s.",
                sanitize_error_type(exc),
            )
            return False

    def shutdown(self) -> None:
        try:
            self._exporter.shutdown()
        except Exception as exc:
            logger.warning(
                "Trace exporter shutdown failed; error_type=%s.",
                sanitize_error_type(exc),
            )


def _build_otlp_exporter(settings: LangfuseSettings) -> OTLPSpanExporter:
    if settings.project_id is None:
        raise RuntimeError(
            "LANGFUSE_PROJECT_ID must be configured before exporting traces."
        )
    return OTLPSpanExporter(
        endpoint=settings.otlp_traces_endpoint,
        headers={
            "Authorization": settings.authorization_header(),
            "langfuse-project-id": settings.project_id,
            "x-langfuse-ingestion-version": "4",
        },
        timeout=settings.export_timeout_seconds,
    )


def configure_tracing(
    settings: LangfuseSettings | None = None,
    *,
    span_exporter: SpanExporter | None = None,
    batch: bool = True,
) -> bool:
    """Initialize optional OpenTelemetry tracing for Langfuse once per process.

    Returns True when tracing is active and False when disabled.
    """
    global _configured, _enabled, _capture_synthetic_content_enabled
    global _capture_content_on_failure_enabled, _content_max_chars
    global _provider, _span_processor, _owns_global_provider
    global _flush_timeout_seconds

    resolved_settings = settings if settings is not None else LangfuseSettings()

    with _state_lock:
        if _configured:
            return _enabled

        _flush_timeout_seconds = resolved_settings.flush_timeout_seconds
        _content_max_chars = resolved_settings.content_max_chars
        if not resolved_settings.enabled:
            maf_observability.disable_instrumentation()
            _configured = True
            _enabled = False
            _capture_synthetic_content_enabled = False
            _capture_content_on_failure_enabled = False
            _provider = None
            _owns_global_provider = False
            logger.info("Langfuse tracing is disabled.")
            return False

        if (
            resolved_settings.capture_content_on_failure
            and os.getenv("APP_ENV", "").strip().lower() == "production"
        ):
            raise ValueError(
                "LANGFUSE_CAPTURE_CONTENT_ON_FAILURE may not be enabled when "
                "APP_ENV=production."
            )

        resource_attrs: dict[str, AttributeValue] = {
            "service.name": resolved_settings.service_name,
        }
        if resolved_settings.environment is not None:
            resource_attrs["deployment.environment"] = resolved_settings.environment

        exporter = span_exporter or _build_otlp_exporter(resolved_settings)
        sanitized_exporter = SanitizingSpanExporter(exporter)
        processor = (
            BatchSpanProcessor(
                sanitized_exporter,
                export_timeout_millis=int(
                    resolved_settings.export_timeout_seconds * 1000
                ),
            )
            if batch
            else SimpleSpanProcessor(sanitized_exporter)
        )

        current_provider = trace.get_tracer_provider()
        if isinstance(current_provider, TracerProvider):
            if resolved_settings.capture_synthetic_content:
                current_provider.add_span_processor(
                    _SyntheticContentMarkerProcessor()
                )
            current_provider.add_span_processor(processor)
            _provider = current_provider
            _owns_global_provider = False
        else:
            provider = TracerProvider(resource=Resource(resource_attrs))
            if resolved_settings.capture_synthetic_content:
                provider.add_span_processor(_SyntheticContentMarkerProcessor())
            provider.add_span_processor(processor)
            trace.set_tracer_provider(provider)
            _provider = provider
            _owns_global_provider = True

        _span_processor = processor
        # Always force MAF sensitive-data and message-event capture off.
        _capture_synthetic_content_enabled = (
            resolved_settings.capture_synthetic_content
        )
        _capture_content_on_failure_enabled = (
            resolved_settings.capture_content_on_failure
        )
        maf_observability.enable_instrumentation(
            enable_sensitive_data=resolved_settings.capture_synthetic_content,
            enable_message_events=resolved_settings.capture_synthetic_content,
            force=True,
        )
        _configured = True
        _enabled = True
        logger.info(
            "Langfuse tracing configured capture_content_on_failure=%s.",
            _capture_content_on_failure_enabled,
        )
        return True


def is_tracing_enabled() -> bool:
    """Return whether Langfuse tracing is currently active."""
    return _enabled


def get_tracer() -> Tracer:
    """Return the application tracer when enabled, otherwise a no-op tracer."""
    if not _enabled or _provider is None:
        return trace.NoOpTracer()
    return _provider.get_tracer(TRACER_NAME)


def flush_tracing(timeout_seconds: float | None = None) -> bool:
    """Flush pending spans without raising export errors into callers."""
    with _state_lock:
        provider = _provider
        timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else _flush_timeout_seconds
        )
    if provider is None:
        return True
    try:
        return provider.force_flush(timeout_millis=int(timeout * 1000))
    except Exception as exc:
        logger.warning(
            "Trace flush failed; error_type=%s.",
            sanitize_error_type(exc),
        )
        return False


def shutdown_tracing(timeout_seconds: float | None = None) -> None:
    """Shut tracing down at process exit, not at each app lifespan boundary."""
    global _enabled, _capture_synthetic_content_enabled
    global _capture_content_on_failure_enabled

    with _state_lock:
        provider = _provider
        processor = _span_processor
        owns_provider = _owns_global_provider
        timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else _flush_timeout_seconds
        )
        _enabled = False
        _capture_synthetic_content_enabled = False
        _capture_content_on_failure_enabled = False

    if provider is None:
        return

    try:
        provider.force_flush(timeout_millis=int(timeout * 1000))
    except Exception as exc:
        logger.warning(
            "Trace flush during shutdown failed; error_type=%s.",
            sanitize_error_type(exc),
        )
    if owns_provider:
        try:
            provider.shutdown()
        except Exception as exc:
            logger.warning(
                "Trace shutdown failed; error_type=%s.",
                sanitize_error_type(exc),
            )
    elif processor is not None:
        try:
            processor.shutdown()
        except Exception as exc:
            logger.warning(
                "Trace processor shutdown failed; error_type=%s.",
                sanitize_error_type(exc),
            )
    maf_observability.disable_instrumentation()


@contextmanager
def open_tracing(
    settings: LangfuseSettings | None = None,
    *,
    span_exporter: SpanExporter | None = None,
    batch: bool = True,
) -> Iterator[bool]:
    """Configure tracing once per process and flush at each lifecycle boundary."""
    enabled = configure_tracing(
        settings,
        span_exporter=span_exporter,
        batch=batch,
    )
    try:
        yield enabled
    finally:
        flush_tracing()


def set_span_attributes(span: Span, attributes: Mapping[str, Any]) -> None:
    """Attach allowlisted non-sensitive attributes to a recording span."""
    if not span.is_recording():
        return
    for key, value in sanitize_attributes(attributes).items():
        span.set_attribute(key, value)


def record_span_error(span: Span, error: BaseException | str) -> None:
    """Mark a span as errored using only the sanitized error class name."""
    if not span.is_recording():
        return
    span.set_attribute("error.type", sanitize_error_type(error))
    span.set_attribute("app.outcome", "error")
    span.set_status(Status(StatusCode.ERROR))


def record_failure_io(
    span: Span,
    *,
    input_text: str | None = None,
    output_text: str | None = None,
) -> None:
    """Attach redacted, truncated agent input/output only when failure capture is enabled."""
    if not is_failure_content_capture_enabled() or not span.is_recording():
        return
    span.set_attribute(_FAILURE_CAPTURE_ATTRIBUTE, True)
    span.set_attribute("app.capture_mode", "failure")
    if input_text is not None:
        span.set_attribute(
            "langfuse.observation.input",
            redact_and_truncate_content(input_text),
        )
    if output_text is not None:
        span.set_attribute(
            "langfuse.observation.output",
            redact_and_truncate_content(output_text),
        )


@contextmanager
def start_span(
    name: str,
    *,
    attributes: Mapping[str, Any] | None = None,
    parent_span: Span | None = None,
    kind: SpanKind = SpanKind.INTERNAL,
) -> Iterator[Span]:
    """Run a non-yielding block inside an attached, sanitized span."""
    parent_context = (
        trace.set_span_in_context(parent_span)
        if parent_span is not None
        else None
    )
    with get_tracer().start_as_current_span(
        name,
        context=parent_context,
        kind=kind,
        attributes=sanitize_attributes(attributes),
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except BaseException as exc:
            record_span_error(span, exc)
            raise


def start_unattached_span(
    name: str,
    *,
    attributes: Mapping[str, Any] | None = None,
    kind: SpanKind = SpanKind.INTERNAL,
) -> Span:
    """Start a span without attaching it to context (safe across async yields)."""
    return get_tracer().start_span(
        name,
        kind=kind,
        attributes=sanitize_attributes(attributes),
    )


atexit.register(shutdown_tracing)
