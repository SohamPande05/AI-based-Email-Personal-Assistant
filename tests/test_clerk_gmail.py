"""Tests for Clerk-managed Google Gmail authorization lifecycle."""

import asyncio
from typing import TypedDict

import httpx
import pytest
from pydantic import SecretStr

from app.db.base import Base
from app.db.models import MailboxRecord
from app.services.clerk_gmail import (
    ClerkGoogleAccountClient,
    ClerkGoogleAccountConfigurationError,
    ClerkGoogleAccountError,
    ClerkGoogleAccountUnavailable,
    GmailScopeNotGranted,
    GoogleAuthorizationRevoked,
    GoogleAccountNotConnected,
    GMAIL_READONLY_SCOPE,
)


SECRET_KEY = "dummy"
GOOGLE_TOKEN = "google-access-token-never-log-this"


class TokenResponseItem(TypedDict, total=False):
    object: str
    external_account_id: str
    provider: str
    token: str
    scopes: list[str]


class TokenResponse(TypedDict):
    data: list[TokenResponseItem]
    totalCount: int


def token_response(
    *,
    token: str = GOOGLE_TOKEN,
    scopes: list[str] | None = None,
) -> TokenResponse:
    return {
        "data": [
            {
                "object": "oauth_access_token",
                "external_account_id": "eac_google123",
                "provider": "google",
                "token": token,
                "scopes": scopes or [GMAIL_READONLY_SCOPE],
            }
        ],
        "totalCount": 1,
    }


def make_client(handler):
    transport = httpx.MockTransport(handler)
    return ClerkGoogleAccountClient(SecretStr(SECRET_KEY), transport=transport)


def test_get_google_credential_uses_verified_user_and_google_provider():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=token_response())

    client = make_client(handler)
    credential = asyncio.run(client.get_google_credential("user_123"))

    assert credential.access_token.get_secret_value() == GOOGLE_TOKEN
    assert credential.external_account_id == "eac_google123"
    assert credential.scopes == (GMAIL_READONLY_SCOPE,)
    assert requests[0].method == "GET"
    assert requests[0].url.path == (
        "/v1/users/user_123/oauth_access_tokens/google"
    )
    assert requests[0].headers["Authorization"] == f"Bearer {SECRET_KEY}"
    assert GOOGLE_TOKEN not in repr(credential)


def test_token_lookup_is_repeated_so_clerk_can_refresh_and_rotate_tokens():
    tokens = iter(["old-access-token", "new-access-token"])
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=token_response(token=next(tokens)))

    client = make_client(handler)
    first = asyncio.run(client.get_google_credential("user_123"))
    second = asyncio.run(client.get_google_credential("user_123"))

    assert first.access_token.get_secret_value() == "old-access-token"
    assert second.access_token.get_secret_value() == "new-access-token"
    assert len(calls) == 2


def test_credentials_are_fetched_for_each_subject_without_local_token_cache():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        user_id = request.url.path.split("/")[3]
        return httpx.Response(
            200,
            json=token_response(token=f"token-for-{user_id}"),
        )

    client = make_client(handler)
    first_user_credential = asyncio.run(
        client.get_google_credential("user_first")
    )
    second_user_credential = asyncio.run(
        client.get_google_credential("user_second")
    )

    assert first_user_credential.access_token.get_secret_value() == (
        "token-for-user_first"
    )
    assert second_user_credential.access_token.get_secret_value() == (
        "token-for-user_second"
    )
    assert [request.url.path for request in requests] == [
        "/v1/users/user_first/oauth_access_tokens/google",
        "/v1/users/user_second/oauth_access_tokens/google",
    ]
    assert "token-for-user_first" not in repr(client)
    assert "token-for-user_second" not in repr(client)


def test_google_oauth_tokens_are_not_persisted_in_application_schema():
    assert MailboxRecord.__tablename__ in Base.metadata.tables
    assert "google_credentials" not in Base.metadata.tables
    assert not {
        "access_token",
        "refresh_token",
        "token_ciphertext",
    }.intersection(
        column.name
        for table in Base.metadata.tables.values()
        for column in table.columns
    )


def test_google_token_without_gmail_readonly_scope_requires_reconnect():
    client = make_client(
        lambda request: httpx.Response(
            200,
            json=token_response(scopes=["openid", "email"]),
        )
    )

    with pytest.raises(GmailScopeNotGranted) as exc_info:
        asyncio.run(client.get_google_credential("user_123"))

    assert exc_info.value.scopes == ("openid", "email")
    assert GOOGLE_TOKEN not in str(exc_info.value)


def test_missing_scope_field_is_treated_as_not_granted():
    item = token_response()["data"][0]
    del item["scopes"]
    client = make_client(
        lambda request: httpx.Response(
            200,
            json={"data": [item], "totalCount": 1},
        )
    )

    with pytest.raises(GmailScopeNotGranted) as exc_info:
        asyncio.run(client.get_google_credential("user_123"))

    assert exc_info.value.scopes == ()


def test_no_google_account_is_reported_as_not_connected():
    client = make_client(
        lambda request: httpx.Response(404, json={"errors": []})
    )

    with pytest.raises(GoogleAccountNotConnected):
        asyncio.run(client.get_google_credential("user_123"))


def test_clerk_indicating_revoked_grant_requires_reconnect():
    client = make_client(
        lambda request: httpx.Response(410, json={"errors": []})
    )

    with pytest.raises(GoogleAuthorizationRevoked):
        asyncio.run(client.get_google_credential("user_123"))


def test_disconnect_deletes_only_the_verified_users_google_account():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=token_response())
        return httpx.Response(200, json={"deleted": True})

    client = make_client(handler)
    disconnected = asyncio.run(client.disconnect_google_account("user_123"))

    assert disconnected is True
    assert [request.method for request in requests] == ["GET", "DELETE"]
    assert requests[1].url.path == (
        "/v1/users/user_123/external_accounts/eac_google123"
    )
    assert SECRET_KEY not in str(requests[1].url)
    assert GOOGLE_TOKEN not in str(requests[1].url)


def test_disconnect_is_idempotent_when_account_was_already_removed():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(404, json={"errors": []})

    client = make_client(handler)

    assert asyncio.run(client.disconnect_google_account("user_123")) is False
    assert len(requests) == 1


def test_disconnect_is_idempotent_if_clerk_removes_account_during_request():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=token_response())
        return httpx.Response(404, json={"errors": []})

    client = make_client(handler)

    assert asyncio.run(client.disconnect_google_account("user_123")) is False
    assert [request.method for request in requests] == ["GET", "DELETE"]


def test_timeout_is_mapped_to_safe_provider_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("sensitive network detail")

    client = make_client(handler)

    with pytest.raises(ClerkGoogleAccountUnavailable) as exc_info:
        asyncio.run(client.get_google_credential("user_123"))

    assert "sensitive network detail" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__


def test_clerk_rate_limit_is_mapped_to_provider_unavailable():
    client = make_client(
        lambda request: httpx.Response(429, json={"errors": []})
    )

    with pytest.raises(ClerkGoogleAccountUnavailable):
        asyncio.run(client.get_google_credential("user_123"))


def test_clerk_rejecting_server_secret_is_mapped_to_configuration_error():
    client = make_client(
        lambda request: httpx.Response(401, json={"errors": []})
    )

    with pytest.raises(ClerkGoogleAccountConfigurationError):
        asyncio.run(client.get_google_credential("user_123"))


@pytest.mark.parametrize(
    "payload",
    [
        {"token": GOOGLE_TOKEN},
        [{"token": GOOGLE_TOKEN, "provider": "facebook"}],
        [
            {
                "token": GOOGLE_TOKEN,
                "provider": "google",
                "external_account_id": "eac_google_123",
                "scopes": "not-a-list",
            }
        ],
        {
            "data": [
                token_response()["data"][0],
                {
                    **token_response(token="second-account-token")["data"][0],
                    "external_account_id": "eac_google456",
                },
            ],
            "totalCount": 2,
        },
    ],
)
def test_invalid_or_ambiguous_clerk_token_response_fails_closed(payload: object):
    client = make_client(
        lambda request: httpx.Response(200, json=payload)
    )

    with pytest.raises(ClerkGoogleAccountError):
        asyncio.run(
            client.get_google_credential(
                "user_123",
                require_gmail_scope=False,
            )
        )


def test_untrusted_or_malformed_user_id_is_rejected_before_request():
    calls = []
    client = make_client(
        lambda request: calls.append(request) or httpx.Response(200, json=[])
    )

    with pytest.raises(ValueError, match="verified Clerk user ID"):
        asyncio.run(client.get_google_credential("user_123/../other"))

    assert calls == []
