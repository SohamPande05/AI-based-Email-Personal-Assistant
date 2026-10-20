''' Runs the complete email analysis pipeline and generates the daily report.'''

import asyncio
import logging
import time
from app.logging_config import configure_logging
from app.services.email_processor import load_emails
from app.services.ai_agent import analyze_email
from app.services.report_generator import generate_daily_report

configure_logging()
logger = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    """Raised when an email-processing pipeline stage fails."""

# Loads all the emails
async def process_all_emails():
    request_start = time.perf_counter()

    try:
        logger.info("[stage] Loading emails...")
        stage_start = time.perf_counter()
        emails = load_emails()
    except Exception as exc:
        raise PipelineError(f"Failed to load emails: {exc}") from exc

    logger.info(
        f"[stage] Loaded {len(emails)} emails in "
        f"{time.perf_counter() - stage_start:.2f}s."
    )

    analyses = []

    # 2. Analyze every email
    for index, email in enumerate(emails, start=1):
        email_start = time.perf_counter()
        logger.info(
            f"[email {index}/{len(emails)}] Analyzing: {email.subject}",
        )

        try:
            analysis = await analyze_email(email)
        except Exception as exc:
            logger.exception(
                f"[email {index}/{len(emails)}] Failed after "
                f"{time.perf_counter() - email_start:.2f}s."
            )
            raise PipelineError(
                f"Failed to analyze email '{email.id}': {exc}"
            ) from exc

        analyses.append(analysis)

        logger.info(
            f"[email {index}/{len(emails)}] Completed in "
            f"{time.perf_counter() - email_start:.2f}s "
            f"(priority={analysis.priority}, important={analysis.is_important})."
        )

    # 3. Generate daily report
    try:
        logger.info("[stage] Generating daily report...")
        stage_start = time.perf_counter()
        report = generate_daily_report(analyses)
    except Exception as exc:
        raise PipelineError(f"Failed to generate the daily report: {exc}") from exc

    logger.info(
        f"[stage] Report generated in {time.perf_counter() - stage_start:.2f}s; "
        f"total request time {time.perf_counter() - request_start:.2f}s."
    )
    return report


async def main():

    report = await process_all_emails()

    logger.info("=" * 60)
    logger.info("DAILY EMAIL REPORT")
    logger.info("=" * 60)

    logger.info("Total emails: %s", report.total_emails)

    logger.info("IMPORTANT UPDATES")
    for item in report.important_updates:
        logger.info("- %s", item.summary)

    logger.info("ACTION ITEMS")
    for item in report.action_items:
        logger.info("- %s", item.task)
        if item.deadline:
            logger.info("  Deadline: %s", item.deadline)

    logger.info("DEADLINES")
    for item in report.deadlines:
        logger.info("- %s", item.deadline)

    logger.info("UPCOMING EVENTS")
    for item in report.events:
        logger.info("- %s", item.event)

    logger.info("PRIORITY EMAILS")
    for item in report.priority_emails:
        logger.info(
            f"- [{item.priority.upper()}] "
            f"{item.summary}"
        )


def run_cli() -> int:
    try:
        asyncio.run(main())
    except PipelineError as exc:
        logger.error("Pipeline failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())