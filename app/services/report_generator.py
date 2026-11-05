''' Combines individual email analyses into a structured daily report.'''
import logging
import time

from app.models.analysis import (
    DailyReport,
    DateReference,
    EmailAnalysis,
    ImportantUpdate,
    PriorityEmail,
    ReportActionItem,
    ReportDeadline,
    ReportEvent,
)

logger = logging.getLogger(__name__)


def _date_details(
    phrase: str,
    references: list[DateReference],
    index: int,
) -> DateReference:
    if index < len(references):
        return references[index]
    return DateReference(
        original_phrase=phrase,
        resolution_status="unresolved",
    )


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
                    structured_deadline=(
                        item.structured_deadline
                        or (
                            DateReference(
                                original_phrase=item.deadline,
                                resolution_status="unresolved",
                            )
                            if item.deadline
                            else None
                        )
                    ),
                )
            )

        # Deadlines
        for index, deadline in enumerate(analysis.deadlines):
            deadlines.append(
                ReportDeadline(
                    email_id=analysis.email_id,
                    deadline=deadline,
                    date_details=_date_details(
                        deadline,
                        analysis.structured_deadlines,
                        index,
                    ),
                )
            )

        # Events
        for index, event in enumerate(analysis.events):
            events.append(
                ReportEvent(
                    email_id=analysis.email_id,
                    event=event,
                    date_details=_date_details(
                        event,
                        analysis.structured_events,
                        index,
                    ),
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