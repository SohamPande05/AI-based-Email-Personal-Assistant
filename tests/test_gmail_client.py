from datetime import timezone

import pytest
from google.auth.exceptions import GoogleAuthError
from googleapiclient.errors import HttpError

from app.services import gmail_client
from app.services.gmail_client import GmailClientError


class FakeRequest:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    def execute(self):
        if self.error:
            raise self.error
        return self.result


class SequencedRequest:
    def __init__(self, outcomes):
        self.outcomes = iter(outcomes)
        self.calls = 0

    def execute(self):
        self.calls += 1
        outcome = next(self.outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_http_error(status):
    response = type(
        "Response",
        (),
        {"status": status, "reason": "temporary Gmail failure"},
    )()
    return HttpError(response, b"temporary Gmail failure")


class FakeMessages:
    def __init__(self, list_request, message_requests):
        self.list_request = list_request
        self.message_requests = message_requests

    def list(self, *, userId, q, maxResults):
        assert userId == "me"
        assert q == "in:anywhere"
        assert maxResults == 4
        return self.list_request

    def get(self, *, userId, id, format):
        assert userId == "me"
        assert format == "full"
        return self.message_requests[id]


class FakeService:
    def __init__(self, messages):
        self._messages = messages

    def users(self):
        return self

    def messages(self):
        return self._messages


def test_get_gmail_service_reports_missing_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(gmail_client, "TOKEN_FILE", tmp_path / "token.json")
    monkeypatch.setattr(gmail_client, "CREDENTIALS_FILE", tmp_path / "credentials.json")

    with pytest.raises(GmailClientError, match="credentials.json"):
        gmail_client.get_gmail_service()


def test_get_gmail_service_reports_invalid_saved_token(monkeypatch, tmp_path):
    token_path = tmp_path / "token.json"
    token_path.write_text("invalid", encoding="utf-8")
    monkeypatch.setattr(gmail_client, "TOKEN_FILE", token_path)
    monkeypatch.setattr(gmail_client, "CREDENTIALS_FILE", tmp_path / "credentials.json")

    def reject_token(filename, scopes):
        assert filename == str(token_path)
        assert scopes == gmail_client.SCOPES
        raise ValueError("invalid token data")

    monkeypatch.setattr(
        gmail_client.Credentials,
        "from_authorized_user_file",
        reject_token,
    )

    with pytest.raises(GmailClientError, match="saved Gmail token") as exc_info:
        gmail_client.get_gmail_service()

    assert isinstance(exc_info.value.__cause__, ValueError)


def test_get_gmail_service_reports_expired_credentials(monkeypatch, tmp_path):
    class ExpiredCredentials:
        expired = True
        refresh_token = "refresh-token"
        valid = False

        def refresh(self, request):
            assert isinstance(request, gmail_client.Request)
            raise GoogleAuthError("refresh rejected")

    token_path = tmp_path / "token.json"
    token_path.write_text("token", encoding="utf-8")
    monkeypatch.setattr(gmail_client, "TOKEN_FILE", token_path)
    monkeypatch.setattr(gmail_client, "CREDENTIALS_FILE", tmp_path / "credentials.json")
    def expired_credentials(filename, scopes):
        assert filename == str(token_path)
        assert scopes == gmail_client.SCOPES
        return ExpiredCredentials()

    monkeypatch.setattr(
        gmail_client.Credentials,
        "from_authorized_user_file",
        expired_credentials,
    )

    with pytest.raises(GmailClientError, match="refresh Gmail authorization") as exc_info:
        gmail_client.get_gmail_service()

    assert isinstance(exc_info.value.__cause__, GoogleAuthError)


def test_fetch_emails_wraps_gmail_api_failures(monkeypatch):
    failure = GoogleAuthError("sensitive transport detail")
    messages = FakeMessages(
        list_request=FakeRequest(error=failure),
        message_requests={},
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda: FakeService(messages),
    )

    with pytest.raises(GmailClientError, match="list messages") as exc_info:
        gmail_client.fetch_emails()

    assert exc_info.value.__cause__ is failure


def test_execute_request_retries_transient_gmail_failure(monkeypatch):
    request = SequencedRequest([
        make_http_error(503),
        {"messages": []},
    ])
    sleeps = []
    monkeypatch.setattr(gmail_client.time, "sleep", sleeps.append)

    result = gmail_client._execute_request(request, "list messages")

    assert result == {"messages": []}
    assert request.calls == 2
    assert sleeps == [0.5]


def test_execute_request_caps_rate_limit_retries(monkeypatch):
    request = SequencedRequest(
        [make_http_error(429) for _ in range(gmail_client.MAX_REQUEST_ATTEMPTS)]
    )
    sleeps = []
    monkeypatch.setattr(gmail_client.time, "sleep", sleeps.append)

    with pytest.raises(GmailClientError, match="list messages") as exc_info:
        gmail_client._execute_request(request, "list messages")

    assert isinstance(exc_info.value.__cause__, HttpError)
    assert request.calls == gmail_client.MAX_REQUEST_ATTEMPTS
    assert sleeps == [0.5, 1.0]


def test_execute_request_does_not_retry_authentication_failures(monkeypatch):
    request = SequencedRequest([make_http_error(401)])
    sleeps = []
    monkeypatch.setattr(gmail_client.time, "sleep", sleeps.append)

    with pytest.raises(GmailClientError):
        gmail_client._execute_request(request, "list messages")

    assert request.calls == 1
    assert sleeps == []


def test_fetch_emails_validates_message_data(monkeypatch):
    messages = FakeMessages(
        list_request=FakeRequest(result={"messages": [{"id": "email-1"}]}),
        message_requests={
            "email-1": FakeRequest(result={
                "id": "email-1",
                "internalDate": "not-a-timestamp",
                "payload": {"headers": []},
            })
        },
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda: FakeService(messages),
    )

    with pytest.raises(GmailClientError, match="invalid message at index 0") as exc_info:
        gmail_client.fetch_emails()

    assert isinstance(exc_info.value.__cause__, ValueError)


def test_fetch_emails_maps_gmail_message(monkeypatch):
    timestamp_ms = 1_792_050_600_000
    messages = FakeMessages(
        list_request=FakeRequest(result={"messages": [{"id": "email-1"}]}),
        message_requests={
            "email-1": FakeRequest(result={
                "id": "email-1",
                "internalDate": str(timestamp_ms),
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [
                        {"name": "From", "value": "Sender <sender@example.com>"},
                        {"name": "Subject", "value": "Project update"},
                    ],
                    "body": {"data": "SGVsbG8"},
                },
            })
        },
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda: FakeService(messages),
    )

    emails = gmail_client.fetch_emails()

    assert len(emails) == 1
    assert emails[0].id == "email-1"
    assert emails[0].sender == "Sender <sender@example.com>"
    assert emails[0].subject == "Project update"
    assert emails[0].body == "Hello"
    assert emails[0].received_at.tzinfo == timezone.utc
