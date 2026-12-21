import base64
import pytest
from datetime import datetime, timezone
from google.auth.exceptions import GoogleAuthError
from googleapiclient.errors import HttpError
from pydantic import SecretStr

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
    def __init__(self, list_request=None, message_requests=None, list_requests=None):
        self.list_requests = iter(
            list_requests if list_requests is not None else [list_request]
        )
        self.list_calls = []
        self.get_calls = []
        self.message_requests = message_requests

    def list(self, *, userId, q, maxResults, pageToken=None):
        assert userId == "me"
        self.list_calls.append(
            {"q": q, "maxResults": maxResults, "pageToken": pageToken}
        )
        return next(self.list_requests)

    def get(self, *, userId, id, format, **kwargs):
        assert userId == "me"
        self.get_calls.append(
            {"id": id, "format": format, **kwargs}
        )
        assert self.message_requests is not None
        return self.message_requests[id]


class FakeService:
    def __init__(self, messages):
        self._messages = messages

    def users(self):
        return self

    def messages(self):
        return self._messages


def enable_local_oauth(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "development")
    monkeypatch.setenv("GMAIL_LOCAL_OAUTH_ENABLED", "true")


def test_get_gmail_service_reports_missing_credentials(monkeypatch, tmp_path):
    enable_local_oauth(monkeypatch)
    monkeypatch.setattr(gmail_client, "TOKEN_FILE", tmp_path / "token.json")
    monkeypatch.setattr(gmail_client, "CREDENTIALS_FILE", tmp_path / "credentials.json")

    with pytest.raises(GmailClientError, match="credentials.json"):
        gmail_client.get_gmail_service(allow_local_oauth=True)


def test_get_gmail_service_reports_invalid_saved_token(monkeypatch, tmp_path):
    enable_local_oauth(monkeypatch)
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
        gmail_client.get_gmail_service(allow_local_oauth=True)

    assert isinstance(exc_info.value.__cause__, ValueError)


def test_get_gmail_service_reports_expired_credentials(monkeypatch, tmp_path):
    enable_local_oauth(monkeypatch)
    class ExpiredCredentials:
        expired = True
        refresh_token = "dummy"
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
        gmail_client.get_gmail_service(allow_local_oauth=True)

    assert isinstance(exc_info.value.__cause__, GoogleAuthError)


def test_get_gmail_service_uses_only_transient_clerk_access_token(
    monkeypatch,
    tmp_path,
):
    token_file = tmp_path / "token.json"
    token_file.write_text("shared-token-must-not-be-read", encoding="utf-8")
    monkeypatch.setattr(gmail_client, "TOKEN_FILE", token_file)
    monkeypatch.setattr(
        gmail_client.Credentials,
        "from_authorized_user_file",
        lambda *args, **kwargs: pytest.fail(
            "shared token file must not be read"
        ),
    )
    observed = {}

    def fake_build(service_name, version, *, credentials):
        assert credentials.valid
        assert credentials.refresh_token is None
        observed.update(
            service_name=service_name,
            version=version,
            token=credentials.token,
            scopes=credentials.scopes,
        )
        return "gmail-service"

    monkeypatch.setattr(gmail_client, "build", fake_build)

    service = gmail_client.get_gmail_service(
        access_token=SecretStr("clerk-user-access-token")
    )

    assert service == "gmail-service"
    assert observed == {
        "service_name": "gmail",
        "version": "v1",
        "token": "clerk-user-access-token",
        "scopes": gmail_client.SCOPES,
    }
    assert token_file.read_text(encoding="utf-8") == (
        "shared-token-must-not-be-read"
    )


def test_get_gmail_service_disables_local_oauth_by_default(monkeypatch):
    monkeypatch.delenv("GMAIL_LOCAL_OAUTH_ENABLED", raising=False)
    token_file = type(
        "UnexpectedTokenFile",
        (),
        {
            "exists": staticmethod(
                lambda: pytest.fail("shared token file must not be checked")
            )
        },
    )
    monkeypatch.setattr(gmail_client, "TOKEN_FILE", token_file())

    with pytest.raises(GmailClientError, match="Local OAuth is disabled"):
        gmail_client.get_gmail_service()


def test_get_gmail_service_rejects_local_oauth_without_explicit_setting(
    monkeypatch,
):
    monkeypatch.delenv("GMAIL_LOCAL_OAUTH_ENABLED", raising=False)
    with pytest.raises(GmailClientError, match="GMAIL_LOCAL_OAUTH_ENABLED=true"):
        gmail_client.get_gmail_service(allow_local_oauth=True)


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


def test_fetch_emails_returns_empty_list_for_empty_inbox(monkeypatch):
    messages = FakeMessages(
        list_request=FakeRequest(result={"messages": []}),
        message_requests={},
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda: FakeService(messages),
    )

    assert gmail_client.fetch_emails() == []
    assert messages.list_calls == [
        {
            "q": "in:inbox -in:spam -in:trash",
            "maxResults": 5,
            "pageToken": None,
        }
    ]


def test_fetch_emails_extracts_text_from_nested_multipart_payload(monkeypatch):
    plain_text = base64.urlsafe_b64encode(b"Nested plain text").decode("ascii")
    messages = FakeMessages(
        list_request=FakeRequest(result={"messages": [{"id": "nested-email"}]}),
        message_requests={
            "nested-email": FakeRequest(result={
                "id": "nested-email",
                "internalDate": "1792050600000",
                "payload": {
                    "mimeType": "multipart/mixed",
                    "headers": [],
                    "parts": [
                        {
                            "mimeType": "application/pdf",
                            "body": {},
                        },
                        {
                            "mimeType": "multipart/related",
                            "body": {},
                            "parts": [
                                {
                                    "mimeType": "multipart/alternative",
                                    "body": {},
                                    "parts": [
                                        {
                                            "mimeType": "text/plain",
                                            "body": {"data": plain_text},
                                        }
                                    ],
                                }
                            ],
                        },
                    ],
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
    assert emails[0].body == "Nested plain text"


def test_fetch_emails_rejects_malformed_nested_payload(monkeypatch):
    messages = FakeMessages(
        list_request=FakeRequest(result={"messages": [{"id": "malformed-email"}]}),
        message_requests={
            "malformed-email": FakeRequest(result={
                "id": "malformed-email",
                "internalDate": "1792050600000",
                "payload": {
                    "mimeType": "multipart/mixed",
                    "headers": [],
                    "parts": [None],
                },
            })
        },
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda: FakeService(messages),
    )

    with pytest.raises(GmailClientError, match="invalid message at index 0"):
        gmail_client.fetch_emails()


def test_fetch_emails_paginates_up_to_total_limit(monkeypatch):
    first_page_ids = [f"email-{index}" for index in range(5)]
    second_page_ids = ["email-5", "email-6"]
    message_ids = first_page_ids + second_page_ids
    messages = FakeMessages(
        list_requests=[
            FakeRequest(result={
                "messages": [{"id": message_id} for message_id in first_page_ids],
                "nextPageToken": "page-2",
            }),
            FakeRequest(result={
                "messages": [{"id": message_id} for message_id in second_page_ids],
                "nextPageToken": "page-3",
            }),
        ],
        message_requests={
            message_id: FakeRequest(result={
                "id": message_id,
                "internalDate": "1792050600000",
                "payload": {"headers": []},
            })
            for message_id in message_ids
        },
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda: FakeService(messages),
    )

    emails = gmail_client.fetch_emails(max_results=6)

    assert len(emails) == 6
    assert [call["pageToken"] for call in messages.list_calls] == [None, "page-2"]
    assert [call["maxResults"] for call in messages.list_calls] == [5, 1]
    assert all(
        call["q"] == "in:inbox -in:spam -in:trash"
        for call in messages.list_calls
    )


def test_fetch_emails_paginates_all_results_by_default(monkeypatch):
    message_ids = [f"email-{index}" for index in range(12)]
    pages = [
        FakeRequest(result={
            "messages": [{"id": message_id} for message_id in message_ids[start:start + 5]],
            "nextPageToken": f"page-{page_number + 1}",
        })
        for page_number, start in enumerate((0, 5))
    ]
    pages.append(FakeRequest(result={
        "messages": [{"id": message_id} for message_id in message_ids[10:]],
    }))
    timestamp = str(int(datetime(2026, 10, 29, tzinfo=timezone.utc).timestamp() * 1000))
    messages = FakeMessages(
        list_requests=pages,
        message_requests={
            message_id: FakeRequest(result={
                "id": message_id,
                "internalDate": timestamp,
                "payload": {"headers": []},
            })
            for message_id in message_ids
        },
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda: FakeService(messages),
    )

    emails = gmail_client.fetch_emails()

    assert [email.id for email in emails] == message_ids
    assert [call["pageToken"] for call in messages.list_calls] == [
        None,
        "page-1",
        "page-2",
    ]
    assert [call["maxResults"] for call in messages.list_calls] == [5, 5, 5]


def test_fetch_emails_filters_selected_utc_date_across_pages(monkeypatch):
    selected_date = datetime(2026, 10, 29, tzinfo=timezone.utc).date()
    outside_ids = [f"outside-{index}" for index in range(5)]
    matching_id = "matching"
    outside_timestamp = str(
        int(datetime(2026, 10, 28, 23, 59, tzinfo=timezone.utc).timestamp() * 1000)
    )
    matching_timestamp = str(
        int(datetime(2026, 10, 29, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    )
    messages = FakeMessages(
        list_requests=[
            FakeRequest(result={
                "messages": [{"id": message_id} for message_id in outside_ids],
                "nextPageToken": "page-2",
            }),
            FakeRequest(result={"messages": [{"id": matching_id}]}),
        ],
        message_requests={
            **{
                message_id: FakeRequest(result={
                    "id": message_id,
                    "internalDate": outside_timestamp,
                    "payload": {"headers": []},
                })
                for message_id in outside_ids
            },
            matching_id: FakeRequest(result={
                "id": matching_id,
                "internalDate": matching_timestamp,
                "payload": {"headers": []},
            }),
        },
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda: FakeService(messages),
    )

    emails = gmail_client.fetch_emails(
        max_results=1,
        received_on=selected_date,
    )

    assert [email.id for email in emails] == [matching_id]
    assert [call["pageToken"] for call in messages.list_calls] == [None, "page-2"]
    assert all(
        "after:2026/10/28" in call["q"]
        and "before:2026/10/31" in call["q"]
        for call in messages.list_calls
    )


@pytest.mark.parametrize("max_results", [0, -1, True, 1.5])
def test_fetch_emails_rejects_invalid_max_results(max_results):
    with pytest.raises(ValueError, match="positive integer"):
        gmail_client.fetch_emails(max_results=max_results)


def test_search_messages_returns_metadata_without_fetching_body(monkeypatch):
    messages = FakeMessages(
        list_request=FakeRequest(result={
            "messages": [{"id": "email-1"}],
            "nextPageToken": "next-page",
        }),
        message_requests={
            "email-1": FakeRequest(result={
                "id": "email-1",
                "internalDate": "1792050600000",
                "snippet": "Preview text",
                "payload": {
                    "headers": [
                        {"name": "From", "value": "Sender <sender@example.com>"},
                        {"name": "Subject", "value": "Project update"},
                    ],
                },
            })
        },
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda **kwargs: FakeService(messages),
    )

    results, has_more = gmail_client.search_messages(
        "project",
        after_date=datetime(2026, 10, 1).date(),
        before_date=datetime(2026, 10, 29).date(),
        max_results=1,
        access_token=SecretStr("request-scoped-token"),
    )

    assert len(results) == 1
    assert results[0].id == "email-1"
    assert results[0].snippet == "Preview text"
    assert results[0].body is None
    assert has_more is True
    assert messages.list_calls == [
        {
            "q": (
                "in:inbox -in:spam -in:trash project "
                "after:2026/10/01 before:2026/10/30"
            ),
            "maxResults": 1,
            "pageToken": None,
        }
    ]
    assert messages.get_calls == [
        {
            "id": "email-1",
            "format": "metadata",
            "metadataHeaders": ["From", "Subject"],
        }
    ]


def test_search_messages_fetches_body_only_when_requested(monkeypatch):
    messages = FakeMessages(
        list_request=FakeRequest(result={"messages": [{"id": "email-1"}]}),
        message_requests={
            "email-1": FakeRequest(result={
                "id": "email-1",
                "internalDate": "1792050600000",
                "snippet": "Preview text",
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [],
                    "body": {"data": "RnVsbCBib2R5"},
                },
            })
        },
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda **kwargs: FakeService(messages),
    )

    results, has_more = gmail_client.search_messages(
        "project",
        max_results=1,
        include_body=True,
    )

    assert results[0].body == "Full body"
    assert messages.get_calls == [{"id": "email-1", "format": "full"}]
    assert has_more is False


def test_search_messages_returns_empty_result_for_no_matches(monkeypatch):
    messages = FakeMessages(
        list_request=FakeRequest(result={"messages": []}),
        message_requests={},
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda **kwargs: FakeService(messages),
    )

    results, has_more = gmail_client.search_messages("missing")

    assert results == []
    assert has_more is False
    assert len(messages.list_calls) == 1


def test_search_messages_does_not_hide_gmail_failures(monkeypatch):
    failure = GoogleAuthError("sensitive transport detail")
    messages = FakeMessages(
        list_request=FakeRequest(error=failure),
        message_requests={},
    )
    monkeypatch.setattr(
        gmail_client,
        "get_gmail_service",
        lambda **kwargs: FakeService(messages),
    )

    with pytest.raises(GmailClientError, match="search messages") as exc_info:
        gmail_client.search_messages("project")

    assert exc_info.value.__cause__ is failure
