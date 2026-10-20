import asyncio

import pytest

from app import run_pipeline


def test_process_all_emails_reports_load_failure(monkeypatch):
    failure = OSError("data file missing")

    def fail_to_load():
        raise failure

    monkeypatch.setattr(run_pipeline, "load_emails", fail_to_load)

    with pytest.raises(run_pipeline.PipelineError, match="Failed to load emails") as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.__cause__ is failure


def test_process_all_emails_reports_analysis_failure(monkeypatch):
    email = type("EmailStub", (), {"id": "email-1", "subject": "Subject"})()
    failure = RuntimeError("model unavailable")
    monkeypatch.setattr(run_pipeline, "load_emails", lambda: [email])

    async def fail_to_analyze(email):
        assert email.id == "email-1"
        raise failure

    monkeypatch.setattr(run_pipeline, "analyze_email", fail_to_analyze)

    with pytest.raises(
        run_pipeline.PipelineError,
        match="Failed to analyze email 'email-1'",
    ) as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.__cause__ is failure


def test_process_all_emails_reports_report_generation_failure(monkeypatch):
    email = type("EmailStub", (), {"id": "email-1", "subject": "Subject"})()
    analysis = type("AnalysisStub", (), {"priority": "low", "is_important": False})()
    failure = ValueError("invalid report data")
    monkeypatch.setattr(run_pipeline, "load_emails", lambda: [email])

    async def analyze(email):
        assert email.id == "email-1"
        return analysis

    def fail_to_generate(analyses):
        assert analyses == [analysis]
        raise failure

    monkeypatch.setattr(run_pipeline, "analyze_email", analyze)
    monkeypatch.setattr(run_pipeline, "generate_daily_report", fail_to_generate)

    with pytest.raises(
        run_pipeline.PipelineError,
        match="Failed to generate the daily report",
    ) as exc_info:
        asyncio.run(run_pipeline.process_all_emails())

    assert exc_info.value.__cause__ is failure


def test_run_cli_returns_nonzero_and_reports_pipeline_failure(monkeypatch, caplog):
    failure = run_pipeline.PipelineError("Failed to load emails: file missing")

    def fail_to_run(coroutine):
        coroutine.close()
        raise failure

    monkeypatch.setattr(run_pipeline.asyncio, "run", fail_to_run)

    assert run_pipeline.run_cli() == 1
    assert "Pipeline failed: Failed to load emails" in caplog.text
