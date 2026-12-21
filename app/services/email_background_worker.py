"""Periodic local email analysis while the API process is running."""

import asyncio
import logging
from datetime import datetime, timezone

from app.observability import report_trigger_scope
from app.services.ai_agent import EmailAnalysisRuntime
from app.workflows.email_report import (
    EmailFailed,
    WorkflowCompleted,
    error_type_summary,
    stream_report_events,
)


logger = logging.getLogger(__name__)
POLL_INTERVAL_SECONDS = 30 * 60


async def run_local_email_polling_worker(
    analysis_runtime: EmailAnalysisRuntime,
) -> None:
    """Analyze the current UTC day's Gmail messages on a fixed local interval."""
    logger.info(
        "Local email polling worker started interval_minutes=%d.",
        POLL_INTERVAL_SECONDS // 60,
    )
    while True:
        selected_date = datetime.now(timezone.utc).date()
        try:
            with report_trigger_scope("worker"):
                async for event in stream_report_events(
                    selected_date,
                    analysis_runtime=analysis_runtime,
                    allow_local_gmail_oauth=True,
                ):
                    if isinstance(event, EmailFailed):
                        logger.warning(
                            "Background email analysis failed index=%d total=%d "
                            "error_type=%s deferred=%s.",
                            event.index,
                            event.total,
                            error_type_summary(event.error),
                            event.deferred,
                        )
                    elif isinstance(event, WorkflowCompleted):
                        logger.info(
                            "Background email polling completed date=%s "
                            "successful=%d failed=%d.",
                            selected_date.isoformat(),
                            event.successful,
                            event.failed,
                        )
        except Exception as exc:
            logger.error(
                "Background email polling failed date=%s error_type=%s.",
                selected_date.isoformat(),
                error_type_summary(exc.__cause__ or exc),
            )
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
