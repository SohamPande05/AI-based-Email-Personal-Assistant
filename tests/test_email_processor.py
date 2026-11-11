from datetime import date

import pytest

from app.services.email_processor import EmailLoadError, load_emails


def test_load_emails_uses_gmail_with_default_limit(monkeypatch):
    requested_limits = []

    def fake_fetch_emails(
        *, max_results, received_on, access_token, allow_local_oauth
    ):
        requested_limits.append(
            (max_results, received_on, access_token, allow_local_oauth)
        )
        return []

    monkeypatch.setattr(
        "app.services.email_processor.fetch_emails",
        fake_fetch_emails,
    )

    assert load_emails() == []
    assert requested_limits == [(10, None, None, False)]


def test_load_emails_uses_configured_limit(monkeypatch):
    requested_limits = []
    monkeypatch.setenv("GMAIL_MAX_RESULTS", "15")

    def fake_fetch_emails(
        *, max_results, received_on, access_token, allow_local_oauth
    ):
        requested_limits.append(
            (max_results, received_on, access_token, allow_local_oauth)
        )
        return []

    monkeypatch.setattr(
        "app.services.email_processor.fetch_emails",
        fake_fetch_emails,
    )

    assert load_emails() == []
    assert requested_limits == [(15, None, None, False)]


def test_load_emails_passes_selected_date_to_gmail(monkeypatch):
    received_dates = []
    selected_date = date(2026, 10, 29)

    def fake_fetch_emails(
        *, max_results, received_on, access_token, allow_local_oauth
    ):
        received_dates.append((received_on, access_token, allow_local_oauth))
        return []

    monkeypatch.setattr(
        "app.services.email_processor.fetch_emails",
        fake_fetch_emails,
    )

    assert load_emails(selected_date=selected_date) == []
    assert received_dates == [(selected_date, None, False)]


def test_load_emails_passes_transient_user_token(monkeypatch):
    from pydantic import SecretStr

    access_token = SecretStr("transient-user-token")
    received = []

    def fake_fetch_emails(
        *, max_results, received_on, access_token, allow_local_oauth
    ):
        received.append((access_token, allow_local_oauth))
        return []

    monkeypatch.setattr(
        "app.services.email_processor.fetch_emails",
        fake_fetch_emails,
    )

    assert load_emails(
        access_token=access_token,
        allow_local_oauth=False,
    ) == []
    assert received == [(access_token, False)]


@pytest.mark.parametrize("configured_limit", ["invalid", "0", "-2"])
def test_load_emails_rejects_invalid_gmail_limit(monkeypatch, configured_limit):
    monkeypatch.setenv("GMAIL_MAX_RESULTS", configured_limit)

    with pytest.raises(EmailLoadError, match="GMAIL_MAX_RESULTS must be"):
        load_emails()
