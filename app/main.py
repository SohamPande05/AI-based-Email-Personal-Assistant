"""Defines the FastAPI application and exposes daily email report APIs."""

import json
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import date

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.logging_config import configure_logging
from app.services.ai_agent import (
    EmailAnalysisRuntime,
    open_email_analysis_runtime,
)
from app.workflows import email_report


configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    async with open_email_analysis_runtime() as runtime:
        application.state.email_analysis_runtime = runtime
        try:
            yield
        finally:
            del application.state.email_analysis_runtime


app = FastAPI(
    title="AI Email Personal Assistant",
    description="AI email assistant using Microsoft Agent Framework and Ollama",
    lifespan=lifespan,
)


@app.get("/")
def root():
    return {"message": "AI Email Personal Assistant API is running"}


@app.get("/daily-report")
async def daily_report(
    selected_date: date | None = Query(default=None, alias="date"),
):
    """Process source emails for an optional UTC date and return a full report."""
    try:
        runtime: EmailAnalysisRuntime | None = getattr(
            app.state,
            "email_analysis_runtime",
            None,
        )
        if runtime is None:
            return await email_report.generate_report(selected_date)
        return await email_report.generate_report(
            selected_date,
            analysis_runtime=runtime,
        )
    except email_report.ReportWorkflowError as exc:
        logger.error(
            "Failed while %s. Failed to generate daily report; error_type=%s.",
            exc.stage,
            email_report.error_type_summary(exc.__cause__ or exc),
        )
        raise HTTPException(
            status_code=500,
            detail="Daily report could not be generated. Check the server logs.",
        ) from exc
    except Exception as exc:
        logger.error(
            "Unexpected daily report failure; error_type=%s.",
            email_report.error_type_summary(exc),
        )
        raise HTTPException(
            status_code=500,
            detail="Daily report could not be generated. Check the server logs.",
        ) from exc


def format_sse(data: dict) -> str:
    """Format one JSON event using the SSE data-field framing."""
    return f"data: {json.dumps(data, default=str)}\n\n"


async def daily_report_event_stream(selected_date: date | None = None):
    """Translate typed workflow events into the existing SSE response contract."""
    try:
        runtime: EmailAnalysisRuntime | None = getattr(
            app.state,
            "email_analysis_runtime",
            None,
        )
        if runtime is None:
            events = email_report.stream_report_events(selected_date)
        else:
            events = email_report.stream_report_events(
                selected_date,
                analysis_runtime=runtime,
            )
        async for event in events:
            if isinstance(event, email_report.WorkflowStarted):
                yield format_sse({
                    "type": "started",
                    "total": event.total,
                    "message": f"Loaded {event.total} emails.",
                })
            elif isinstance(event, email_report.EmailStarted):
                yield format_sse({
                    "type": "progress",
                    "current": event.index,
                    "total": event.total,
                    "subject": event.email.subject,
                    "message": f"Analyzing email {event.index} of {event.total}.",
                })
            elif isinstance(event, email_report.WorkflowHeartbeat):
                yield ": keep-alive\n\n"
            elif isinstance(event, email_report.EmailSucceeded):
                yield format_sse({
                    "type": "email_completed",
                    "current": event.index,
                    "total": event.total,
                    "subject": event.email.subject,
                    "analysis": event.analysis.model_dump(mode="json"),
                })
            elif isinstance(event, email_report.EmailFailed):
                logger.error(
                    "Email processing failed index=%d total=%d error_type=%s.",
                    event.index,
                    event.total,
                    email_report.error_type_summary(event.error),
                )
                message = (
                    "This email is already being processed by another request."
                    if event.deferred
                    else "Email analysis failed. Check the server logs."
                )
                yield format_sse({
                    "type": "email_error",
                    "current": event.index,
                    "total": event.total,
                    "subject": event.email.subject,
                    "message": message,
                })
            elif isinstance(event, email_report.WorkflowCompleted):
                yield format_sse({
                    "type": "completed",
                    "status": "partial" if event.failed else "success",
                    "successful": event.successful,
                    "failed": event.failed,
                    "report": event.report.model_dump(mode="json"),
                })
    except Exception as exc:
        logger.error(
            "Daily report stream failed; error_type=%s.",
            email_report.error_type_summary(exc),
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
