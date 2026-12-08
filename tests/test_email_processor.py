from datetime import date

from app.services.email_processor import load_emails


def test_load_emails_does_not_apply_a_fixed_gmail_limit(monkeypatch):
    requested = []
    monkeypatch.setenv("GMAIL_MAX_RESULTS", "10")

    def fake_fetch_emails(
        *, received_on, access_token, allow_local_oauth
    ):
        requested.append((received_on, access_token, allow_local_oauth))
        return []

    monkeypatch.setattr(
        "app.services.email_processor.fetch_emails",
        fake_fetch_emails,
    )

    assert load_emails() == []
    assert requested == [(None, None, False)]


def test_load_emails_passes_selected_date_to_gmail(monkeypatch):
    received_dates = []
    selected_date = date(2026, 10, 29)

    def fake_fetch_emails(
        *, received_on, access_token, allow_local_oauth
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
        *, received_on, access_token, allow_local_oauth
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
