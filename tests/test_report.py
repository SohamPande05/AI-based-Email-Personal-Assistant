'''Tests generation of daily reports from email analyses.'''
from app.models.analysis import (
    DailyReport,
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
                )
            ],
            deadlines=["2026-10-02 17:00"],
            events=[],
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

    assert report.priority_emails[0].priority == "high"