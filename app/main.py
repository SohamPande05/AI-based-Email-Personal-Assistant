"""Defines the FastAPI application and exposes daily email report APIs."""

import asyncio
import json
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from app.services.email_processor import load_emails
from app.services.ai_agent import analyze_email
from app.services.report_generator import generate_daily_report

app = FastAPI(
    title="AI Email Personal Assistant",
    description="AI/ML based Email Personal Assistant using MAF and Llama 3.1:8B",
    version="0.2.0",
)


@app.get("/")
def root():
    return {
        "message": "AI Email Personal Assistant API is running"
    }


@app.get("/daily-report")
async def daily_report():
    """Generate and return the complete report in one response."""
    try:
        emails = load_emails()
        analyses = []

        for email in emails:
            analysis = await analyze_email(email)
            analyses.append(analysis)

        return generate_daily_report(analyses)

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e),
        )


def format_sse(data: dict) -> str:
    """Format data as a Server-Sent Event."""
    return f"data: {json.dumps(data, default=str)}\n\n"


async def daily_report_event_stream():
    """Stream email processing progress and the final report."""
    analyses = []

    try:
        emails = load_emails()
        total = len(emails)

        yield format_sse({
            "type": "started",
            "total": total,
            "message": f"Loaded {total} emails.",
        })

        for index, email in enumerate(emails, start=1):
            yield format_sse({
                "type": "progress",
                "current": index,
                "total": total,
                "subject": email.subject,
                "message": f"Analyzing email {index} of {total}.",
            })

            # Run analysis while periodically sending keep-alive comments.
            task = asyncio.create_task(analyze_email(email))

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

                yield format_sse({
                    "type": "email_completed",
                    "current": index,
                    "total": total,
                    "subject": email.subject,
                    "analysis": analysis.model_dump(mode="json"),
                })

            except Exception as e:
                yield format_sse({
                    "type": "email_error",
                    "current": index,
                    "total": total,
                    "subject": email.subject,
                    "message": str(e),
                })

        report = generate_daily_report(analyses)

        yield format_sse({
            "type": "completed",
            "report": report.model_dump(mode="json"),
        })

    except Exception as e:
        yield format_sse({
            "type": "error",
            "message": str(e),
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
