''' Combines individual email analyses into a structured daily report.'''
import logging
import time

from app.models.analysis import (
    DailyReport,
    EmailAnalysis,
    ImportantUpdate,
    PriorityEmail,
    ReportActionItem,
    ReportDeadline,
    ReportEvent,
)

logger = logging.getLogger(__name__)


def generate_daily_report(
    analyses: list[EmailAnalysis],
) -> DailyReport:
    request_start = time.perf_counter()

    important_updates = []
    action_items = []
    deadlines = []
    events = []
    priority_emails = []

    for analysis in analyses:

        # Important updates
        if analysis.is_important:
            important_updates.append(
                ImportantUpdate(
                    email_id=analysis.email_id,
                    summary=analysis.summary,
                )
            )

        # Action items
        for item in analysis.action_items:
            action_items.append(
                ReportActionItem(
                    email_id=analysis.email_id,
                    task=item.task,
                    deadline=item.deadline,
                )
            )

        # Deadlines
        for deadline in analysis.deadlines:
            deadlines.append(
                ReportDeadline(
                    email_id=analysis.email_id,
                    deadline=deadline,
                )
            )

        # Events
        for event in analysis.events:
            events.append(
                ReportEvent(
                    email_id=analysis.email_id,
                    event=event,
                )
            )

        # Priority emails
        if analysis.priority in ["high", "medium"]:
            priority_emails.append(
                PriorityEmail(
                    email_id=analysis.email_id,
                    priority=analysis.priority,
                    summary=analysis.summary,
                )
            )

    report = DailyReport(
        total_emails=len(analyses),
        important_updates=important_updates,
        action_items=action_items,
        deadlines=deadlines,
        events=events,
        priority_emails=priority_emails,
    )
    logger.info(
        "report_generation_completed total_emails=%d duration_seconds=%.3f",
        report.total_emails,
        time.perf_counter() - request_start,
    )
    return report