from datetime import date

import pytest

from app.services.email_processor import EmailLoadError, load_emails


def test_load_emails_uses_gmail_with_default_limit(monkeypatch):
    requested_limits = []

    def fake_fetch_emails(*, max_results, received_on):
        requested_limits.append((max_results, received_on))
        return []

    monkeypatch.setattr(
        "app.services.email_processor.fetch_emails",
        fake_fetch_emails,
    )

    assert load_emails() == []
    assert requested_limits == [(10, None)]


def test_load_emails_uses_configured_limit(monkeypatch):
    requested_limits = []
    monkeypatch.setenv("GMAIL_MAX_RESULTS", "15")

    def fake_fetch_emails(*, max_results, received_on):
        requested_limits.append((max_results, received_on))
        return []

    monkeypatch.setattr(
        "app.services.email_processor.fetch_emails",
        fake_fetch_emails,
    )

    assert load_emails() == []
    assert requested_limits == [(15, None)]


def test_load_emails_passes_selected_date_to_gmail(monkeypatch):
    received_dates = []
    selected_date = date(2026, 10, 29)

    def fake_fetch_emails(*, max_results, received_on):
        received_dates.append(received_on)
        return []

    monkeypatch.setattr(
        "app.services.email_processor.fetch_emails",
        fake_fetch_emails,
    )

    assert load_emails(selected_date=selected_date) == []
    assert received_dates == [selected_date]


@pytest.mark.parametrize("configured_limit", ["invalid", "0", "-2"])
def test_load_emails_rejects_invalid_gmail_limit(monkeypatch, configured_limit):
    monkeypatch.setenv("GMAIL_MAX_RESULTS", configured_limit)

    with pytest.raises(EmailLoadError, match="GMAIL_MAX_RESULTS must be"):
        load_emails()
