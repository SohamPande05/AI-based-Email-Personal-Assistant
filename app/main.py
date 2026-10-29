"""Defines the FastAPI application and exposes daily email report APIs."""

import asyncio
import json
import logging
import time
import uuid
from datetime import date
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse
from app.logging_config import configure_logging
from app.db.repository import (
    EmailAlreadyProcessing,
    EmailRepository,
    create_repository_from_env,
    mailbox_key_from_env,
)
from app.services.email_processor import load_emails
from app.services.ai_agent import analyze_email
from app.services.report_generator import generate_daily_report

configure_logging()
logger = logging.getLogger(__name__)

app = FastAPI(
    title="AI Email Personal Assistant",
    description="AI email assistant using Microsoft Agent Framework and Ollama",
)


def _prepare_persistence(emails: list):
    repository = create_repository_from_env()
    if repository is None:
        return emails, None, None, {}

    # Keep one copy of each source message before creating the run and checkpoints.
    emails = list({email.id: email for email in emails}.values())
    run_id, records = repository.start_run(mailbox_key_from_env(), emails)
    return emails, repository, run_id, records


def _require_run_id(run_id: uuid.UUID | None) -> uuid.UUID:
    if run_id is None:
        raise RuntimeError("Persistent email processing requires a run ID.")
    return run_id


def _reuse_analysis(repository: EmailRepository, run_id, record):
    # A processed checkpoint is only reusable when its saved analysis is present.
    analysis = repository.get_analysis(record.id)
    if analysis is None:
        raise RuntimeError(
            f"Email '{record.source_message_id}' is marked processed but has no saved analysis."
        )
    repository.record_cached_success(run_id)
    return analysis


@app.get("/")
def root():
    return {
        "message": "AI Email Personal Assistant API is running"
    }


@app.get("/daily-report")
async def daily_report(
    selected_date: date | None = Query(default=None, alias="date"),
):
    """Process source emails for an optional UTC date and return a full report."""
    request_start = time.perf_counter()
    stage = "loading emails"
    try:
        logger.info("[stage] Loading emails...")
        stage_start = time.perf_counter()
        emails = (
            load_emails(selected_date=selected_date)
            if selected_date is not None
            else load_emails()
        )
        emails, repository, run_id, records = _prepare_persistence(emails)
        logger.info(
            f"[stage] Loaded {len(emails)} emails in "
            f"{time.perf_counter() - stage_start:.2f}s."
        )
        stage = "analyzing emails"
        analyses = []

        for index, email in enumerate(emails, start=1):
            email_start = time.perf_counter()
            logger.info(
                "[email %d/%d] Analyzing email.",
                index,
                len(emails),
            )
            record = records.get(email.id) if repository else None
            attempt_id = None
            try:
                if repository and record:
                    if record.status == "processed":
                        active_run_id = _require_run_id(run_id)
                        analysis = _reuse_analysis(repository, active_run_id, record)
                        analyses.append(analysis)
                        logger.info(
                            "[email %d/%d] Reused saved analysis.",
                            index,
                            len(emails),
                        )
                        continue
                    # Claim the checkpoint so another request cannot analyze it too.
                    active_run_id = _require_run_id(run_id)
                    attempt_id = repository.mark_processing(active_run_id, record.id)
                    if attempt_id is None:
                        # The email may have finished after this run loaded its records.
                        analysis = _reuse_analysis(repository, active_run_id, record)
                    else:
                        analysis = await analyze_email(email)
                        repository.mark_processed(
                            active_run_id,
                            record.id,
                            attempt_id,
                            analysis,
                        )
                else:
                    analysis = await analyze_email(email)
                analyses.append(analysis)
                logger.info(
                    f"[email {index}/{len(emails)}] Completed in "
                    f"{time.perf_counter() - email_start:.2f}s "
                    f"(priority={analysis.priority})."
                )
            except Exception as exc:
                # Persist the failure before ending this all-or-nothing report request.
                if repository and record and attempt_id:
                    repository.mark_failed(
                        _require_run_id(run_id),
                        record.id,
                        attempt_id,
                        exc,
                    )
                elif repository and isinstance(exc, EmailAlreadyProcessing):
                    repository.record_deferred_email(_require_run_id(run_id))
                elif repository:
                    repository.record_run_failure(_require_run_id(run_id))
                if repository:
                    repository.finish_run(_require_run_id(run_id))
                logger.error(
                    "[email %d/%d] Failed after %.2fs; error_type=%s.",
                    index,
                    len(emails),
                    time.perf_counter() - email_start,
                    type(exc).__name__,
                )
                raise

        if repository:
            repository.finish_run(_require_run_id(run_id))
        stage = "generating report"
        logger.info("[stage] Generating daily report...")
        report_start = time.perf_counter()
        report = generate_daily_report(analyses)
        logger.info(
            f"[stage] Report generated in {time.perf_counter() - report_start:.2f}s; "
            f"total request time {time.perf_counter() - request_start:.2f}s."
        )
        return report

    except Exception as exc:
        # Keep implementation details in server logs, not in the HTTP response.
        logger.error(
            "Failed while %s. Failed to generate daily report; error_type=%s.",
            stage,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="Daily report could not be generated. Check the server logs.",
        ) from exc


def format_sse(data: dict) -> str:
    """Format one JSON event using the SSE data-field framing."""
    return f"data: {json.dumps(data, default=str)}\n\n"


async def daily_report_event_stream(selected_date: date | None = None):
    """Yield per-email progress/results, then a complete or partial report."""
    analyses = []
    failed_count = 0
    request_start = time.perf_counter()
    stage = "loading emails"

    try:
        logger.info("[stage] Loading emails...")
        stage_start = time.perf_counter()
        emails = (
            load_emails(selected_date=selected_date)
            if selected_date is not None
            else load_emails()
        )
        emails, repository, run_id, records = _prepare_persistence(emails)
        total = len(emails)
        logger.info(
            f"[stage] Loaded {total} emails in "
            f"{time.perf_counter() - stage_start:.2f}s."
        )
        stage = "analyzing emails"

        # Tell clients the work size before emitting per-email progress.
        yield format_sse({
            "type": "started",
            "total": total,
            "message": f"Loaded {total} emails.",
        })

        for index, email in enumerate(emails, start=1):
            email_start = time.perf_counter()
            logger.info(
                "[email %d/%d] Analyzing email.",
                index,
                total,
            )
            yield format_sse({
                "type": "progress",
                "current": index,
                "total": total,
                "subject": email.subject,
                "message": f"Analyzing email {index} of {total}.",
            })

            # Run analysis while periodically sending keep-alive comments.
            record = records.get(email.id) if repository else None
            attempt_id = None
            if repository and record and record.status == "processed":
                try:
                    active_run_id = _require_run_id(run_id)
                    analysis = _reuse_analysis(repository, active_run_id, record)
                except Exception as exc:
                    failed_count += 1
                    repository.record_run_failure(_require_run_id(run_id))
                    logger.error(
                        "Unable to load saved analysis for email %d/%d; error_type=%s.",
                        index,
                        total,
                        type(exc).__name__,
                    )
                    yield format_sse({
                        "type": "email_error",
                        "current": index,
                        "total": total,
                        "subject": email.subject,
                        "message": "Saved email analysis could not be loaded.",
                    })
                    continue
                analyses.append(analysis)
                logger.info(
                    "[email %d/%d] Reused saved analysis.",
                    index,
                    total,
                )
                yield format_sse({
                    "type": "email_completed",
                    "current": index,
                    "total": total,
                    "subject": email.subject,
                    "analysis": analysis.model_dump(mode="json"),
                })
                continue

            if repository and record:
                try:
                    active_run_id = _require_run_id(run_id)
                    attempt_id = repository.mark_processing(active_run_id, record.id)
                except EmailAlreadyProcessing:
                    # Another active request owns this checkpoint; report it and continue.
                    failed_count += 1
                    repository.record_deferred_email(_require_run_id(run_id))
                    logger.warning(
                        "Email %d/%d was deferred because it is already being processed.",
                        index,
                        total,
                    )
                    yield format_sse({
                        "type": "email_error",
                        "current": index,
                        "total": total,
                        "subject": email.subject,
                        "message": "This email is already being processed by another request.",
                    })
                    continue

                if attempt_id is None:
                    try:
                        analysis = _reuse_analysis(
                            repository,
                            _require_run_id(run_id),
                            record,
                        )
                    except Exception as exc:
                        failed_count += 1
                        repository.record_run_failure(_require_run_id(run_id))
                        logger.error(
                            "Unable to load saved analysis for email %d/%d; error_type=%s.",
                            index,
                            total,
                            type(exc).__name__,
                        )
                        yield format_sse({
                            "type": "email_error",
                            "current": index,
                            "total": total,
                            "subject": email.subject,
                            "message": "Saved email analysis could not be loaded.",
                        })
                        continue
                    analyses.append(analysis)
                    yield format_sse({
                        "type": "email_completed",
                        "current": index,
                        "total": total,
                        "subject": email.subject,
                        "analysis": analysis.model_dump(mode="json"),
                    })
                    continue

            # Keep the connection alive during slow model calls so clients do not time out.
            task = asyncio.create_task(analyze_email(email))
            try:
                while not task.done():
                    done, _ = await asyncio.wait(
                        {task},
                        timeout=10,
                    )

                    if not done:
                        # SSE comment; clients ignore it, but the connection
                        # remains active while the model is processing.
                        yield ": keep-alive\n\n"

                try:
                    analysis = task.result()
                    if repository and record and attempt_id:
                        active_run_id = _require_run_id(run_id)
                        repository.mark_processed(
                            active_run_id,
                            record.id,
                            attempt_id,
                            analysis,
                        )
                    analyses.append(analysis)
                    logger.info(
                        f"[email {index}/{total}] Completed in "
                        f"{time.perf_counter() - email_start:.2f}s "
                        f"(priority={analysis.priority})."
                    )

                    yield format_sse({
                        "type": "email_completed",
                        "current": index,
                        "total": total,
                        "subject": email.subject,
                        "analysis": analysis.model_dump(mode="json"),
                    })

                except Exception as exc:
                    failed_count += 1
                    if repository and record and attempt_id:
                        repository.mark_failed(
                            _require_run_id(run_id),
                            record.id,
                            attempt_id,
                            exc,
                        )
                    logger.error(
                        "[email %d/%d] Failed after %.2fs; error_type=%s.",
                        index,
                        total,
                        time.perf_counter() - email_start,
                        type(exc).__name__,
                    )
                    yield format_sse({
                        "type": "email_error",
                        "current": index,
                        "total": total,
                        "subject": email.subject,
                        "message": "Email analysis failed. Check the server logs.",
                    })
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        if repository:
            repository.finish_run(_require_run_id(run_id))
        stage = "generating report"
        logger.info("[stage] Generating daily report...")
        report_start = time.perf_counter()
        report = generate_daily_report(analyses)
        logger.info(
            f"[stage] Report generated in {time.perf_counter() - report_start:.2f}s; "
            f"{len(analyses)} succeeded, {failed_count} failed; total request time "
            f"{time.perf_counter() - request_start:.2f}s."
        )

        # Failed messages are excluded from the report, so expose partial completion.
        yield format_sse({
            "type": "completed",
            "status": "partial" if failed_count else "success",
            "successful": len(analyses),
            "failed": failed_count,
            "report": report.model_dump(mode="json"),
        })

    except Exception as exc:
        # The stream is already open; return an SSE error event instead of an HTTP error.
        logger.error(
            "Failed while %s. Failed to generate daily report stream; error_type=%s.",
            stage,
            type(exc).__name__,
        )
        yield format_sse({
            "type": "error",
            "message": "Daily report could not be generated. Check the server logs.",
        })


@app.get("/daily-report/stream")
async def stream_daily_report(
    selected_date: date | None = Query(default=None, alias="date"),
):
    """Expose the report event generator as an SSE HTTP response."""
    return StreamingResponse(
        daily_report_event_stream(selected_date),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
