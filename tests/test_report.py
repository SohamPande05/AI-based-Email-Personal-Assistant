'''Tests generation of daily reports from email analyses.'''
import logging

from app.models.analysis import (
    DailyReport,
    DateReference,
    EmailAnalysis,
    ActionItem,
)

from app.services.report_generator import generate_daily_report


def test_generate_daily_report():

    analyses = [
        EmailAnalysis(
            email_id="email_001",
            summary="Manager requested the project report.",
            category="work",
            is_important=True,
            priority="high",
            action_items=[
                ActionItem(
                    task="Complete the project report",
                    deadline="2026-10-02 17:00",
                    structured_deadline=DateReference(
                        original_phrase="October 2, 2026 at 5 PM",
                        normalized_datetime="2026-10-02T17:00:00+05:30",
                        evidence="Submit the report by October 2, 2026 at 5 PM.",
                        resolution_status="resolved",
                    ),
                )
            ],
            deadlines=["2026-10-02 17:00"],
            events=["Team meeting Thursday at 3 PM"],
            structured_deadlines=[
                DateReference(
                    original_phrase="October 2, 2026 at 5 PM",
                    normalized_datetime="2026-10-02T17:00:00+05:30",
                    evidence="Submit the report by October 2, 2026 at 5 PM.",
                    resolution_status="resolved",
                )
            ],
            structured_events=[
                DateReference(
                    original_phrase="Thursday at 3 PM",
                    normalized_datetime="2026-10-01T15:00:00+05:30",
                    evidence="Team meeting Thursday at 3 PM.",
                    resolution_status="resolved",
                )
            ],
        )
    ]

    report = generate_daily_report(analyses)

    assert isinstance(report, DailyReport)

    assert report.total_emails == 1

    assert len(report.important_updates) == 1

    assert len(report.action_items) == 1

    assert report.action_items[0].task == (
        "Complete the project report"
    )
    assert report.action_items[0].deadline == "2026-10-02 17:00"
    assert report.action_items[0].structured_deadline.normalized_datetime.isoformat() == (
        "2026-10-02T17:00:00+05:30"
    )
    assert report.deadlines[0].date_details.evidence == (
        "Submit the report by October 2, 2026 at 5 PM."
    )
    assert report.events[0].event == "Team meeting Thursday at 3 PM"
    assert report.events[0].date_details.normalized_datetime.isoformat() == (
        "2026-10-01T15:00:00+05:30"
    )

    assert report.priority_emails[0].priority == "high"


def test_generate_daily_report_handles_empty_input():
    report = generate_daily_report([])

    assert report.total_emails == 0
    assert report.important_updates == []
    assert report.action_items == []
    assert report.deadlines == []
    assert report.events == []
    assert report.priority_emails == []


def test_generate_daily_report_logs_success(caplog):
    with caplog.at_level(logging.INFO, logger="app.services.report_generator"):
        generate_daily_report([])

    assert any(
        "report_generation_completed total_emails=0 duration_seconds=" in record.message
        for record in caplog.records
    )