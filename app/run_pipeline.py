''' Runs the complete email analysis pipeline and generates the daily report.'''

import asyncio
import logging
import time
from app.logging_config import configure_logging
from app.db.repository import (
    EmailAlreadyProcessing,
    create_repository_from_env,
    mailbox_key_from_env,
)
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
        repository = create_repository_from_env()
        if repository:
            emails = list({email.id: email for email in emails}.values())
            run_id, records = repository.start_run(mailbox_key_from_env(), emails)
        else:
            run_id, records = None, {}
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

        record = records.get(email.id) if repository else None
        attempt_id = None
        try:
            if repository and record and record.status == "processed":
                analysis = repository.get_analysis(record.id)
                if analysis is None:
                    raise RuntimeError(
                        f"Email '{email.id}' is marked processed but has no saved analysis."
                    )
                repository.record_cached_success(run_id)
            elif repository and record:
                attempt_id = repository.mark_processing(run_id, record.id)
                if attempt_id is None:
                    analysis = repository.get_analysis(record.id)
                    if analysis is None:
                        raise RuntimeError(
                            f"Email '{email.id}' is marked processed but has no saved analysis."
                        )
                    repository.record_cached_success(run_id)
                else:
                    analysis = await analyze_email(email)
                    repository.mark_processed(
                        run_id,
                        record.id,
                        attempt_id,
                        analysis,
                    )
            else:
                analysis = await analyze_email(email)
        except Exception as exc:
            if repository and record and attempt_id:
                repository.mark_failed(run_id, record.id, attempt_id, exc)
            elif repository and isinstance(exc, EmailAlreadyProcessing):
                repository.record_deferred_email(run_id)
            elif repository:
                repository.record_run_failure(run_id)
            if repository:
                repository.finish_run(run_id)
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

    if repository:
        repository.finish_run(run_id)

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