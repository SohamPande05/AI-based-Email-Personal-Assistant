"""CLI entry point for the shared email report workflow."""

import asyncio
import logging

from app.logging_config import configure_logging
from app.models.analysis import DailyReport
from app.observability import open_tracing, report_trigger_scope
from app.services.ai_agent import (
    EmailAnalysisRuntime,
    open_email_analysis_runtime,
)
from app.settings import AuthSettings
from app.workflows import email_report
from app.workflows.email_report import ReportWorkflowError, generate_report


configure_logging()
logger = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    """Raised when the CLI report workflow fails."""


async def process_all_emails(
    analysis_runtime: EmailAnalysisRuntime | None = None,
) -> DailyReport:
    """Run the same fail-fast application workflow used by the JSON API."""
    settings = AuthSettings()
    allow_local_gmail_oauth = (
        settings.auth_mode == "development"
        and settings.gmail_local_oauth_enabled
    )
    try:
        if analysis_runtime is not None:
            return await generate_report(
                analysis_runtime=analysis_runtime,
                allow_local_gmail_oauth=allow_local_gmail_oauth,
            )
        return await generate_report(
            allow_local_gmail_oauth=allow_local_gmail_oauth,
        )
    except ReportWorkflowError as exc:
        raise PipelineError(
            f"Failed during {exc.stage}."
        ) from (exc.__cause__ or exc)


async def main(analysis_runtime: EmailAnalysisRuntime | None = None) -> None:
    report = await process_all_emails(analysis_runtime)

    logger.info("=" * 60)
    logger.info("DAILY EMAIL REPORT")
    logger.info("=" * 60)
    logger.info("Total emails: %s", report.total_emails)
    logger.info(
        "Report sections generated: important_updates=%d action_items=%d "
        "deadlines=%d events=%d priority_emails=%d",
        len(report.important_updates),
        len(report.action_items),
        len(report.deadlines),
        len(report.events),
        len(report.priority_emails),
    )


async def run_pipeline() -> None:
    with report_trigger_scope("cli"):
        async with open_email_analysis_runtime() as runtime:
            await main(runtime)


def run_cli() -> int:
    try:
        with open_tracing():
            asyncio.run(run_pipeline())
    except PipelineError as exc:
        logger.error(
            "Pipeline failed; error_type=%s.",
            email_report.error_type_summary(exc.__cause__ or exc),
        )
        return 1
    except Exception as exc:
        logger.error(
            "Unexpected pipeline failure; error_type=%s.",
            email_report.error_type_summary(exc),
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
