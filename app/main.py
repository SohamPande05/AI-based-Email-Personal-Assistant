"""Defines the FastAPI application and exposes daily email report APIs."""

import asyncio
import json
import logging
import time
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from app.logging_config import configure_logging
from app.services.email_processor import load_emails
from app.services.ai_agent import analyze_email
from app.services.report_generator import generate_daily_report

configure_logging()
logger = logging.getLogger(__name__)

app = FastAPI(
    title="AI Email Personal Assistant",
    description="AI/ML based Email Personal Assistant using MAF and Llama 3.1:8B",
)


@app.get("/")
def root():
    return {
        "message": "AI Email Personal Assistant API is running"
    }


@app.get("/daily-report")
async def daily_report():
    """Generate and return the complete report in one response."""
    request_start = time.perf_counter()
    stage = "loading emails"
    try:
        logger.info("[stage] Loading emails...")
        stage_start = time.perf_counter()
        emails = load_emails()
        logger.info(
            f"[stage] Loaded {len(emails)} emails in "
            f"{time.perf_counter() - stage_start:.2f}s."
        )
        stage = "analyzing emails"
        analyses = []

        for index, email in enumerate(emails, start=1):
            email_start = time.perf_counter()
            logger.info(
                f"[email {index}/{len(emails)}] Analyzing: {email.subject}",
            )
            try:
                analysis = await analyze_email(email)
                analyses.append(analysis)
                logger.info(
                    f"[email {index}/{len(emails)}] Completed in "
                    f"{time.perf_counter() - email_start:.2f}s "
                    f"(priority={analysis.priority})."
                )
            except Exception:
                logger.exception(
                    f"[email {index}/{len(emails)}] Failed after "
                    f"{time.perf_counter() - email_start:.2f}s."
                )
                raise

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
        logger.exception("Failed while %s. Failed to generate daily report.", stage)
        raise HTTPException(
            status_code=500,
            detail="Daily report could not be generated. Check the server logs.",
        ) from exc


def format_sse(data: dict) -> str:
    """Format data as a Server-Sent Event."""
    return f"data: {json.dumps(data, default=str)}\n\n"


async def daily_report_event_stream():
    """Stream email processing progress and the final report."""
    analyses = []
    failed_count = 0
    request_start = time.perf_counter()
    stage = "loading emails"

    try:
        logger.info("[stage] Loading emails...")
        stage_start = time.perf_counter()
        emails = load_emails()
        total = len(emails)
        logger.info(
            f"[stage] Loaded {total} emails in "
            f"{time.perf_counter() - stage_start:.2f}s."
        )
        stage = "analyzing emails"

        yield format_sse({
            "type": "started",
            "total": total,
            "message": f"Loaded {total} emails.",
        })

        for index, email in enumerate(emails, start=1):
            email_start = time.perf_counter()
            logger.info(
                f"[email {index}/{total}] Analyzing: {email.subject}",
            )
            yield format_sse({
                "type": "progress",
                "current": index,
                "total": total,
                "subject": email.subject,
                "message": f"Analyzing email {index} of {total}.",
            })

            # Run analysis while periodically sending keep-alive comments.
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

                except Exception:
                    failed_count += 1
                    logger.exception(
                        f"[email {index}/{total}] Failed after "
                        f"{time.perf_counter() - email_start:.2f}s."
                    )
                    logger.error("Failed to analyze email %s.", email.id)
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

        stage = "generating report"
        logger.info("[stage] Generating daily report...")
        report_start = time.perf_counter()
        report = generate_daily_report(analyses)
        logger.info(
            f"[stage] Report generated in {time.perf_counter() - report_start:.2f}s; "
            f"{len(analyses)} succeeded, {failed_count} failed; total request time "
            f"{time.perf_counter() - request_start:.2f}s."
        )

        yield format_sse({
            "type": "completed",
            "status": "partial" if failed_count else "success",
            "successful": len(analyses),
            "failed": failed_count,
            "report": report.model_dump(mode="json"),
        })

    except Exception:
        logger.exception("Failed while %s. Failed to generate daily report stream.", stage)
        yield format_sse({
            "type": "error",
            "message": "Daily report could not be generated. Check the server logs.",
        })


@app.get("/daily-report/stream")
async def stream_daily_report():
    """Stream progress and results using Server-Sent Events."""
    return StreamingResponse(
        daily_report_event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
