import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from app.services import email_background_worker
from app.workflows.email_report import WorkflowCompleted
from app.models.analysis import DailyReport


def test_local_worker_retries_after_a_poll_failure(monkeypatch, caplog):
    runtime = object()
    polls = []
    sleeps = []

    async def fake_stream_report_events(
        selected_date,
        *,
        analysis_runtime,
        allow_local_gmail_oauth,
    ):
        polls.append((selected_date, analysis_runtime, allow_local_gmail_oauth))
        if len(polls) == 1:
            raise OSError("private failure detail")
        yield WorkflowCompleted(
            report=DailyReport(total_emails=0),
            successful=0,
            failed=0,
        )

    async def stop_after_second_poll(delay):
        sleeps.append(delay)
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(
        email_background_worker,
        "stream_report_events",
        fake_stream_report_events,
    )
    monkeypatch.setattr(
        email_background_worker,
        "asyncio",
        SimpleNamespace(sleep=stop_after_second_poll),
    )

    try:
        asyncio.run(email_background_worker.run_local_email_polling_worker(runtime))
    except asyncio.CancelledError:
        pass

    today = datetime.now(timezone.utc).date()
    assert polls == [(today, runtime, True), (today, runtime, True)]
    assert sleeps == [30 * 60, 30 * 60]
    assert "error_type=OSError" in caplog.text
    assert "private failure detail" not in caplog.text
