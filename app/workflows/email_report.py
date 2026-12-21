"""Application workflow for loading, analyzing, and reporting on email."""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import date, datetime, timezone

from pydantic import SecretStr
from sqlalchemy.exc import SQLAlchemyError

from opentelemetry.trace import Span

from app.db.models import EmailRecord
from app.db.repository import (
    EmailAlreadyProcessing,
    EmailRepository,
    RepositoryConfigurationError,
    create_repository_from_env,
    mailbox_key_from_env,
)
from app.models.analysis import DailyReport, EmailAnalysis
from app.models.email import Email
from app.observability import (
    get_current_trigger,
    record_span_error,
    set_span_attributes,
    start_span,
    start_unattached_span,
)
from app.services.ai_agent import (
    EmailAnalysisError,
    EmailAnalysisRuntime,
    analyze_email,
)
from app.services.email_processor import EmailLoadError, load_emails
from app.services.gmail_client import GmailClientError
from app.services.report_generator import generate_daily_report


logger = logging.getLogger(__name__)
HEARTBEAT_INTERVAL_SECONDS = 10
MAX_CONCURRENT_EMAIL_ANALYSES = 3


@dataclass(frozen=True)
class WorkflowStarted:
    total: int


@dataclass(frozen=True)
class EmailStarted:
    email: Email
    index: int
    total: int


@dataclass(frozen=True)
class WorkflowHeartbeat:
    index: int
    total: int


@dataclass(frozen=True)
class EmailSucceeded:
    email: Email
    index: int
    total: int
    analysis: EmailAnalysis
    reused: bool = False


@dataclass(frozen=True)
class EmailFailed:
    email: Email
    index: int
    total: int
    error: Exception
    deferred: bool = False


@dataclass(frozen=True)
class WorkflowCompleted:
    report: DailyReport
    successful: int
    failed: int


WorkflowEvent = (
    WorkflowStarted
    | EmailStarted
    | WorkflowHeartbeat
    | EmailSucceeded
    | EmailFailed
    | WorkflowCompleted
)


class ReportWorkflowError(RuntimeError):
    """Raised when a fail-fast report workflow cannot complete."""

    def __init__(self, message: str, *, stage: str):
        super().__init__(message)
        self.stage = stage


class SavedAnalysisError(RuntimeError):
    """Raised when a processed checkpoint has no valid saved analysis."""


class FailureRecordingError(RuntimeError):
    """Raised when persisting a failure also fails."""

    def __init__(
        self,
        primary_error: Exception,
        *recording_errors: Exception,
    ) -> None:
        super().__init__("The processing failure could not be recorded.")
        self.primary_error = primary_error
        self.recording_errors = recording_errors


class RunFinalizationError(RuntimeError):
    """Raised when the processing run could not be finalized."""


def error_type_summary(error: BaseException) -> str:
    """Return sanitized error categories, retaining paired persistence failures."""
    if isinstance(error, FailureRecordingError):
        return (
            f"primary={type(error.primary_error).__name__},"
            "failure_recording="
            + ",".join(type(item).__name__ for item in error.recording_errors)
        )
    return type(error).__name__


@dataclass
class _RunContext:
    emails: list[Email]
    repository: EmailRepository | None
    run_id: uuid.UUID | None
    records: dict[str, EmailRecord]
    mailbox_key: str
    report_date: date


@dataclass(frozen=True)
class _RunPreparation:
    repository: EmailRepository | None
    mailbox_key: str
    report_date: date


@dataclass(frozen=True)
class _EmailOutcome:
    analysis: EmailAnalysis | None = None
    error: Exception | None = None
    reused: bool = False
    deferred: bool = False


def _require_run_id(run_id: uuid.UUID | None) -> uuid.UUID:
    if run_id is None:
        raise RuntimeError("Persistent email processing requires a run ID.")
    return run_id


def _require_mailbox_key(mailbox_key: str | None) -> str:
    if mailbox_key is None:
        raise RuntimeError("Persistent processing requires a mailbox owner.")
    return mailbox_key


def _prepare_run(
    selected_date: date | None,
    *,
    owner_subject: str | None,
) -> _RunPreparation:
    report_date = selected_date or datetime.now(timezone.utc).date()
    mailbox_key = (
        mailbox_key_for_subject(owner_subject)
        if owner_subject is not None
        else mailbox_key_from_env()
    )
    repository = create_repository_from_env()
    if repository is not None:
        repository.purge_expired_data()

    return _RunPreparation(repository, mailbox_key, report_date)


def _start_run(
    preparation: _RunPreparation,
    emails: list[Email],
) -> _RunContext:
    repository = preparation.repository
    if repository is None:
        return _RunContext(
            emails,
            None,
            None,
            {},
            preparation.mailbox_key,
            preparation.report_date,
        )

    # Collapse duplicate Gmail IDs before creating checkpoints for this run.
    emails = list({email.id: email for email in emails}.values())
    run_id, records = repository.start_run(preparation.mailbox_key, emails)
    return _RunContext(
        emails,
        repository,
        run_id,
        records,
        preparation.mailbox_key,
        preparation.report_date,
    )


def mailbox_key_for_subject(owner_subject: str) -> str:
    if not owner_subject or owner_subject != owner_subject.strip():
        raise RepositoryConfigurationError(
            "A valid verified user identity is required for persistent report access."
        )
    mailbox_key = f"clerk:{owner_subject}"
    if len(mailbox_key) > 255:
        raise RepositoryConfigurationError(
            "The verified user identity is too long for persistent report access."
        )
    return mailbox_key


def _reuse_analysis(
    repository: EmailRepository,
    run_id: uuid.UUID,
    record: EmailRecord,
    mailbox_key: str,
) -> EmailAnalysis:
    analysis = repository.get_analysis(record.id, mailbox_key)
    if analysis is None:
        raise SavedAnalysisError("Processed email checkpoint has no saved analysis.")
    repository.record_cached_success(run_id)
    return analysis


def _record_failure(
    context: _RunContext,
    record: EmailRecord,
    attempt_id: uuid.UUID | None,
    primary_error: Exception,
) -> None:
    repository = context.repository
    if repository is None:
        return
    run_id = _require_run_id(context.run_id)
    try:
        # Record both the per-email attempt and run outcome when possible.
        if attempt_id is not None:
            repository.mark_failed(run_id, record.id, attempt_id, primary_error)
        else:
            repository.record_run_failure(run_id)
    except Exception as recording_error:
        if attempt_id is not None:
            try:
                # Preserve run-level failure status if attempt recording failed.
                repository.record_run_failure(run_id)
            except Exception as run_recording_error:
                raise FailureRecordingError(
                    primary_error,
                    recording_error,
                    run_recording_error,
                ) from primary_error
        raise FailureRecordingError(primary_error, recording_error) from primary_error


async def _process_email(
    email: Email,
    context: _RunContext,
    analysis_runtime: EmailAnalysisRuntime | None,
    parent_span: Span | None = None,
) -> _EmailOutcome:
    with start_span(
        "email.process",
        parent_span=parent_span,
        attributes={
            "app.component": "email_report",
            "app.provider": "nvidia_nim",
        },
    ) as email_span:
        outcome = await _process_email_inner(email, context, analysis_runtime)
        if outcome.deferred:
            set_span_attributes(
                email_span,
                {
                    "app.deferred": True,
                    "app.reused": False,
                    "app.outcome": "deferred",
                },
            )
        elif outcome.error is not None:
            set_span_attributes(
                email_span,
                {
                    "app.deferred": False,
                    "app.reused": False,
                },
            )
            record_span_error(email_span, outcome.error)
        else:
            set_span_attributes(
                email_span,
                {
                    "app.deferred": False,
                    "app.reused": outcome.reused,
                    "app.outcome": "reused" if outcome.reused else "success",
                },
            )
        return outcome


async def _process_email_inner(
    email: Email,
    context: _RunContext,
    analysis_runtime: EmailAnalysisRuntime | None,
) -> _EmailOutcome:
    repository = context.repository
    record = context.records.get(email.id) if repository else None
    attempt_id = None

    if repository is None or record is None:
        try:
            return _EmailOutcome(
                analysis=await _analyze_email(email, analysis_runtime)
            )
        except EmailAnalysisError as exc:
            return _EmailOutcome(error=exc)

    run_id = _require_run_id(context.run_id)
    try:
        if record.status == "processed":
            return _EmailOutcome(
                analysis=_reuse_analysis(
                    repository,
                    run_id,
                    record,
                    _require_mailbox_key(context.mailbox_key),
                ),
                reused=True,
            )

        # Claiming prevents concurrent requests from analyzing the same email twice.
        attempt_id = repository.mark_processing(run_id, record.id)
        if attempt_id is None:
            return _EmailOutcome(
                analysis=_reuse_analysis(
                    repository,
                    run_id,
                    record,
                    _require_mailbox_key(context.mailbox_key),
                ),
                reused=True,
            )

        analysis = await _analyze_email(email, analysis_runtime)
        repository.mark_processed(run_id, record.id, attempt_id, analysis)
        return _EmailOutcome(analysis=analysis)
    except EmailAlreadyProcessing as exc:
        try:
            repository.record_deferred_email(run_id)
        except Exception as recording_error:
            try:
                repository.record_run_failure(run_id)
            except Exception as run_recording_error:
                raise FailureRecordingError(
                    exc,
                    recording_error,
                    run_recording_error,
                ) from exc
            raise FailureRecordingError(exc, recording_error) from exc
        return _EmailOutcome(error=exc, deferred=True)
    except (EmailAnalysisError, SavedAnalysisError) as exc:
        _record_failure(context, record, attempt_id, exc)
        return _EmailOutcome(error=exc)
    except Exception as exc:
        _record_failure(context, record, attempt_id, exc)
        raise


async def _analyze_email(
    email: Email,
    analysis_runtime: EmailAnalysisRuntime | None,
) -> EmailAnalysis:
    if analysis_runtime is None:
        return await analyze_email(email)
    return await analyze_email(email, runtime=analysis_runtime)


async def _iter_report_events(
    selected_date: date | None,
    analysis_runtime: EmailAnalysisRuntime | None,
    gmail_access_token: SecretStr | None,
    allow_local_gmail_oauth: bool,
    owner_subject: str | None,
) -> AsyncGenerator[WorkflowEvent, None]:
    request_start = time.perf_counter()
    load_start = time.perf_counter()
    trigger = get_current_trigger() or "unspecified"
    run_span = start_unattached_span(
        "report.run",
        attributes={
            "app.component": "email_report",
            "app.trigger": trigger,
            "app.provider": "nvidia_nim",
        },
    )
    run_finished = False
    try:
        try:
            with start_span(
                "report.load_emails",
                parent_span=run_span,
                attributes={"app.component": "email_report"},
            ) as load_span:
                preparation = await asyncio.to_thread(
                    _prepare_run,
                    selected_date,
                    owner_subject=owner_subject,
                )
                emails = await load_emails(
                    selected_date=selected_date,
                    access_token=gmail_access_token,
                    allow_local_oauth=allow_local_gmail_oauth,
                    runtime=analysis_runtime,
                )
                context = await asyncio.to_thread(
                    _start_run,
                    preparation,
                    emails,
                )
                set_span_attributes(
                    load_span,
                    {
                        "app.email_count": len(context.emails),
                        "app.outcome": "success",
                    },
                )
        except (
            EmailLoadError,
            GmailClientError,
            RepositoryConfigurationError,
            SQLAlchemyError,
        ) as exc:
            record_span_error(run_span, exc)
            raise ReportWorkflowError(
                "Email source could not be loaded.",
                stage="loading emails",
            ) from exc
        except BaseException as exc:
            record_span_error(run_span, exc)
            raise

        set_span_attributes(run_span, {"app.email_count": len(context.emails)})
        logger.info(
            "Email source loaded count=%d duration_seconds=%.3f",
            len(context.emails),
            time.perf_counter() - load_start,
        )

        analyses_by_index: dict[int, EmailAnalysis] = {}
        failed_count = 0
        workflow_error: BaseException | None = None
        active_tasks: dict[
            asyncio.Task[_EmailOutcome],
            tuple[int, Email, float],
        ] = {}
        try:
            # Typed events let API callers choose their own progress representation.
            yield WorkflowStarted(total=len(context.emails))

            next_index = 0
            while (
                next_index < len(context.emails)
                and len(active_tasks) < MAX_CONCURRENT_EMAIL_ANALYSES
            ):
                email = context.emails[next_index]
                index = next_index + 1
                yield EmailStarted(email=email, index=index, total=len(context.emails))
                task = asyncio.create_task(
                    _process_email(email, context, analysis_runtime, run_span)
                )
                active_tasks[task] = (index, email, time.perf_counter())
                next_index += 1

            while active_tasks:
                done, _ = await asyncio.wait(
                    active_tasks,
                    timeout=HEARTBEAT_INTERVAL_SECONDS,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    for index, _, _ in sorted(
                        active_tasks.values(),
                        key=lambda item: item[0],
                    ):
                        yield WorkflowHeartbeat(
                            index=index,
                            total=len(context.emails),
                        )
                    continue

                for task in sorted(done, key=lambda item: active_tasks[item][0]):
                    index, email, email_start = active_tasks.pop(task)
                    outcome = task.result()

                    if outcome.error is not None:
                        failed_count += 1
                        yield EmailFailed(
                            email=email,
                            index=index,
                            total=len(context.emails),
                            error=outcome.error,
                            deferred=outcome.deferred,
                        )
                    else:
                        if outcome.analysis is None:
                            raise RuntimeError("Email workflow produced no result.")
                        analyses_by_index[index] = outcome.analysis
                        logger.info(
                            "Email processing completed index=%d total=%d "
                            "duration_seconds=%.3f reused=%s",
                            index,
                            len(context.emails),
                            time.perf_counter() - email_start,
                            outcome.reused,
                        )
                        yield EmailSucceeded(
                            email=email,
                            index=index,
                            total=len(context.emails),
                            analysis=outcome.analysis,
                            reused=outcome.reused,
                        )

                    if next_index < len(context.emails):
                        email = context.emails[next_index]
                        next_index += 1
                        next_email_index = next_index
                        yield EmailStarted(
                            email=email,
                            index=next_email_index,
                            total=len(context.emails),
                        )
                        task = asyncio.create_task(
                            _process_email(email, context, analysis_runtime, run_span)
                        )
                        active_tasks[task] = (
                            next_email_index,
                            email,
                            time.perf_counter(),
                        )
        except BaseException as exc:
            workflow_error = exc
            record_span_error(run_span, exc)
            raise
        finally:
            for task in active_tasks:
                if not task.done():
                    task.cancel()
            if active_tasks:
                await asyncio.gather(*active_tasks, return_exceptions=True)
            if context.repository is not None:
                try:
                    # Finalize persistence even if iteration or a consumer was interrupted.
                    context.repository.finish_run(_require_run_id(context.run_id))
                except Exception as finalization_error:
                    if workflow_error is None:
                        record_span_error(run_span, finalization_error)
                        raise RunFinalizationError(
                            "The processing run could not be finalized."
                        ) from finalization_error
                    logger.error(
                        "Run finalization also failed while handling another error; "
                        "primary_error_type=%s finalization_error_type=%s.",
                        type(workflow_error).__name__,
                        type(finalization_error).__name__,
                    )

        report_start = time.perf_counter()
        with start_span(
            "report.aggregate",
            parent_span=run_span,
            attributes={
                "app.component": "email_report",
                "app.successful_count": len(analyses_by_index),
                "app.failed_count": failed_count,
            },
        ) as aggregate_span:
            analyses = [
                analyses_by_index[index]
                for index in sorted(analyses_by_index)
            ]
            report = generate_daily_report(analyses)
            set_span_attributes(
                aggregate_span,
                {
                    "app.email_count": report.total_emails,
                    "app.outcome": "success",
                },
            )
        logger.info(
            "Report generated duration_seconds=%.3f request_duration_seconds=%.3f",
            time.perf_counter() - report_start,
            time.perf_counter() - request_start,
        )
        if context.repository is not None:
            try:
                with start_span(
                    "report.persist_history",
                    parent_span=run_span,
                    attributes={"app.component": "email_report"},
                ) as persist_span:
                    context.repository.save_daily_history(
                        context.mailbox_key,
                        context.report_date,
                        "partial" if failed_count else "completed",
                        report.total_emails,
                        report.model_dump(mode="json"),
                    )
                    set_span_attributes(
                        persist_span,
                        {"app.outcome": "success"},
                    )
            except BaseException as exc:
                record_span_error(run_span, exc)
                raise
        set_span_attributes(
            run_span,
            {
                "app.successful_count": len(analyses),
                "app.failed_count": failed_count,
                "app.outcome": "partial" if failed_count else "success",
            },
        )
        run_finished = True
        run_span.end()
        yield WorkflowCompleted(
            report=report,
            successful=len(analyses),
            failed=failed_count,
        )
    finally:
        if not run_finished:
            run_span.end()


async def generate_report(
    selected_date: date | None = None,
    *,
    analysis_runtime: EmailAnalysisRuntime | None = None,
    gmail_access_token: SecretStr | None = None,
    allow_local_gmail_oauth: bool = False,
    owner_subject: str | None = None,
) -> DailyReport:
    """Generate a fail-fast report for API and CLI callers."""
    events = _iter_report_events(
        selected_date,
        analysis_runtime,
        gmail_access_token,
        allow_local_gmail_oauth,
        owner_subject,
    )
    try:
        async for event in events:
            if isinstance(event, EmailFailed):
                # JSON API and CLI treat any email failure as a failed report.
                raise ReportWorkflowError(
                    "An email could not be processed.",
                    stage="analyzing emails",
                ) from event.error
            if isinstance(event, WorkflowCompleted):
                return event.report
    except ReportWorkflowError:
        raise
    except (SQLAlchemyError, RunFinalizationError) as exc:
        raise ReportWorkflowError(
            "The report workflow could not access or finalize persistence.",
            stage="persisting report processing",
        ) from exc
    finally:
        await events.aclose()

    raise ReportWorkflowError(
        "The report workflow ended without a report.",
        stage="generating report",
    )


async def stream_report_events(
    selected_date: date | None = None,
    *,
    analysis_runtime: EmailAnalysisRuntime | None = None,
    gmail_access_token: SecretStr | None = None,
    allow_local_gmail_oauth: bool = False,
    owner_subject: str | None = None,
) -> AsyncGenerator[WorkflowEvent, None]:
    """Yield typed progress and per-email results for streaming API callers."""
    # Streaming callers receive failures as events and may return partial reports.
    async for event in _iter_report_events(
        selected_date,
        analysis_runtime,
        gmail_access_token,
        allow_local_gmail_oauth,
        owner_subject,
    ):
        yield event
