"""Tests for Streamlit OIDC token handoff to the API."""

from collections import UserDict
from collections.abc import Mapping
<<<<<<< HEAD
from datetime import datetime, timedelta, timezone
=======
from datetime import date, datetime, timedelta, timezone
import json
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
from types import SimpleNamespace
from typing import Any

import pytest
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.authentication import SigningKeyProvider, create_verified_subject_dependency
from app.settings import AuthSettings
from UI.auth import (
    StreamlitAuthError,
    StreamlitSessionExpired,
    build_account_portal_url,
    clear_report_state,
    disconnect_gmail_account,
    fetch_gmail_authorization_status,
    get_oidc_id_token,
    get_oidc_profile,
    load_streamlit_auth_settings,
    report_api_headers,
<<<<<<< HEAD
=======
    ReportStreamError,
    trigger_daily_report,
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
    validate_oidc_auth_configuration,
    validate_streamlit_deployment_security,
)


_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PUBLIC_KEY = _PRIVATE_KEY.public_key()


class StubJwksClient(SigningKeyProvider):
    last_token: str | None = None

    def get_signing_key_from_jwt(self, token: str) -> Any:
        self.last_token = token
        return SimpleNamespace(key=_PUBLIC_KEY)


class StubUser:
    def __init__(
        self,
        *,
        is_logged_in: bool,
        exp: int | None = None,
        tokens: Mapping[str, str] | None = None,
    ):
        self.is_logged_in = is_logged_in
        self.exp = exp
        self.tokens = tokens


def test_oidc_configuration_rejects_missing_auth_section():
    with pytest.raises(StreamlitAuthError, match="secrets.toml.example"):
        validate_oidc_auth_configuration(None)


def test_oidc_configuration_rejects_missing_clerk_provider():
    with pytest.raises(StreamlitAuthError, match=r"\[auth\.clerk\]"):
        validate_oidc_auth_configuration({})


def test_oidc_configuration_accepts_complete_local_settings():
    validate_oidc_auth_configuration(
        {
            "redirect_uri": "http://localhost:8501/oauth2callback",
            "cookie_secret": "a" * 40,
            "expose_tokens": ["id"],
            "clerk": {
                "client_id": "client-id",
                "client_secret": "client-secret",
                "server_metadata_url": (
                    "https://clerk.example.test/.well-known/openid-configuration"
                ),
            },
        }
    )


def test_streamlit_auth_settings_load_from_top_level_secrets():
    settings = load_streamlit_auth_settings(
        {
            "APP_ENV": "production",
            "AUTH_MODE": "clerk",
            "API_BASE_URL": "https://email-assistant.vercel.app",
            "API_TRUSTED_HOSTS": ["email-assistant.vercel.app"],
            "CLERK_ISSUER": "https://clerk.example.test",
            "CLERK_JWKS_URL": "https://clerk.example.test/.well-known/jwks.json",
            "CLERK_AUDIENCE": "clerk-client-id",
            "CLERK_AUTHORIZED_PARTIES": [
                "https://email-personal-assistant.streamlit.app"
            ],
            "CLERK_USER_PROFILE_URL": "https://clerk.example.test/user",
            "CLERK_STREAMLIT_RETURN_URL": (
                "https://email-personal-assistant.streamlit.app"
            ),
        }
    )

    assert settings.app_env == "production"
    assert settings.auth_mode == "clerk"
    assert str(settings.api_base_url) == "https://email-assistant.vercel.app/"
    assert settings.api_trusted_hosts == ["email-assistant.vercel.app"]
    assert str(settings.clerk_streamlit_return_url) == (
        "https://email-personal-assistant.streamlit.app/"
    )


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        (
            SimpleNamespace(name="Ada Lovelace", email="ada@example.test"),
            ("Ada Lovelace", "ada@example.test"),
        ),
        (
            SimpleNamespace(
                name=" ",
                given_name="Ada",
                family_name="Lovelace",
                email=" ada@example.test ",
            ),
            ("Ada Lovelace", "ada@example.test"),
        ),
        (
            SimpleNamespace(name=None, email=None),
            (None, None),
        ),
        (
            SimpleNamespace(
                name=42,
                given_name=object(),
                family_name="Lovelace",
                email=[],
            ),
            ("Lovelace", None),
        ),
    ],
)
def test_oidc_profile_uses_only_available_string_claims(user, expected):
    assert get_oidc_profile(user) == expected


def test_oidc_configuration_rejects_unfilled_example_values():
    with pytest.raises(StreamlitAuthError, match="OIDC discovery URL"):
        validate_oidc_auth_configuration(
            {
                "redirect_uri": "http://localhost:8501/oauth2callback",
                "cookie_secret": "a" * 40,
                "expose_tokens": ["id"],
                "clerk": {
                    "client_id": "replace-with-clerk-oauth-client-id",
                    "client_secret": "client-secret",
                    "server_metadata_url": "https://clerk.example.test/discovery",
                },
            }
        )


def test_oidc_token_is_returned_for_live_session():
    user = StubUser(
        is_logged_in=True,
        exp=200,
        tokens={"id": "signed-id-token"},
    )

    assert get_oidc_id_token(user, now=100) == "signed-id-token"


def test_logged_out_user_has_no_api_token():
    user = StubUser(is_logged_in=False)

    assert get_oidc_id_token(user, now=100) is None


def test_expired_session_is_rejected_before_api_request():
    user = StubUser(
        is_logged_in=True,
        exp=100,
        tokens={"id": "expired-token"},
    )

    with pytest.raises(StreamlitSessionExpired):
        get_oidc_id_token(user, now=100)


@pytest.mark.parametrize(
    "user",
    [
        StubUser(is_logged_in=True, exp=200, tokens={}),
        StubUser(is_logged_in=True, exp=200, tokens=None),
        StubUser(is_logged_in=True, exp=None, tokens={"id": "signed-id-token"}),
    ],
)
def test_missing_oidc_token_configuration_fails_closed(user):
    with pytest.raises(StreamlitAuthError):
        get_oidc_id_token(user, now=100)


def test_streamlit_token_proxy_is_supported():
    user = StubUser(
        is_logged_in=True,
        exp=200,
        tokens=UserDict({"id": "signed-id-token"}),
    )

    assert get_oidc_id_token(user, now=100) == "signed-id-token"


def test_api_headers_include_bearer_token_only_when_available():
    assert report_api_headers(None) == {"Accept": "text/event-stream"}
    assert report_api_headers("signed-id-token") == {
        "Accept": "text/event-stream",
        "Authorization": "Bearer signed-id-token",
    }


def test_gmail_status_request_uses_bearer_token_and_validates_response(
    monkeypatch,
):
    observed = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "connected": True,
                "requires_reconnect": False,
                "granted_scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
                "required_scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
            }

    def fake_get(url, *, headers, timeout):
        observed.update(url=url, headers=headers, timeout=timeout)
        return Response()

    monkeypatch.setattr("UI.auth.requests.get", fake_get)

    status = fetch_gmail_authorization_status(
        "https://api.example.test/",
        "signed-id-token",
    )

    assert status["connected"] is True
    assert observed == {
        "url": "https://api.example.test/gmail/authorization",
        "headers": {
            "Accept": "application/json",
            "Authorization": "Bearer signed-id-token",
        },
        "timeout": 10,
    }


<<<<<<< HEAD
=======
def test_trigger_daily_report_uses_authenticated_sse_and_reports_completion(
    monkeypatch,
):
    observed = {}
    events = [
        {
            "type": "started",
            "total": 1,
            "message": "Loaded 1 emails.",
        },
        {
            "type": "progress",
            "current": 1,
            "total": 1,
            "subject": "Project update",
            "message": "Analyzing email 1 of 1.",
        },
        {
            "type": "completed",
            "status": "success",
            "successful": 1,
            "failed": 0,
            "report": {
                "total_emails": 1,
                "important_updates": [],
                "action_items": [],
                "deadlines": [],
                "events": [],
                "priority_emails": [],
            },
        },
    ]

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_lines(self, *, decode_unicode):
            assert decode_unicode is True
            return iter(
                [
                    f"data: {json.dumps(event)}"
                    for event in events
                ]
            )

    def fake_get(url, **kwargs):
        observed.update(url=url, **kwargs)
        return Response()

    monkeypatch.setattr("UI.auth.requests.get", fake_get)
    received_events = []

    result = trigger_daily_report(
        "https://api.example.test/",
        "signed-id-token",
        date(2026, 12, 20),
        on_event=received_events.append,
    )

    assert result == {"status": "success", "successful": 1, "failed": 0}
    assert [event["type"] for event in received_events] == [
        "started",
        "progress",
        "completed",
    ]
    assert observed == {
        "url": "https://api.example.test/daily-report/stream",
        "params": {"date": "2026-12-20"},
        "headers": {
            "Accept": "text/event-stream",
            "Authorization": "Bearer signed-id-token",
        },
        "timeout": (10, 30),
        "stream": True,
    }


def test_trigger_daily_report_rejects_stream_error_and_incomplete_stream(
    monkeypatch,
):
    class Response:
        def __init__(self, events):
            self.events = events

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_lines(self, *, decode_unicode):
            return iter(
                f"data: {json.dumps(event)}"
                for event in self.events
            )

    monkeypatch.setattr(
        "UI.auth.requests.get",
        lambda *args, **kwargs: Response([
            {"type": "error", "message": "Report failed."},
        ]),
    )
    with pytest.raises(ReportStreamError, match="Report failed"):
        trigger_daily_report(
            "https://api.example.test",
            "signed-id-token",
            date(2026, 12, 20),
        )

    monkeypatch.setattr(
        "UI.auth.requests.get",
        lambda *args, **kwargs: Response([
            {"type": "started", "total": 0, "message": "Loaded 0 emails."},
        ]),
    )
    with pytest.raises(ReportStreamError, match="ended before completion"):
        trigger_daily_report(
            "https://api.example.test",
            "signed-id-token",
            date(2026, 12, 20),
        )


>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
def test_account_portal_link_uses_fixed_validated_return_url():
    assert build_account_portal_url(
        "https://accounts.example.test/user",
        "https://app.example.test/",
        ["https://app.example.test/"],
    ) == (
        "https://accounts.example.test/user?"
        "redirect_url=https%3A%2F%2Fapp.example.test%2F"
    )


def test_account_portal_link_allows_http_localhost_for_development():
    assert build_account_portal_url(
        "https://accounts.example.test/user",
        "http://localhost:8501/",
        ["http://localhost:8501/"],
    ) == (
        "https://accounts.example.test/user?"
        "redirect_url=http%3A%2F%2Flocalhost%3A8501%2F"
    )


def test_production_streamlit_security_accepts_exact_secure_configuration():
    validate_streamlit_deployment_security(
        public_origin="https://app.example.test",
        allowed_origins=["https://app.example.test"],
        allowed_hosts=["app.example.test"],
        redirect_uri="https://app.example.test/oauth2callback",
        cookie_secret="a" * 64,
    )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("public_origin", "http://app.example.test", "must use HTTPS"),
        (
            "allowed_origins",
            ["https://other.example.test"],
            "exact CORS allowlist",
        ),
        ("allowed_hosts", ["other.example.test"], "host allowlist"),
        (
            "redirect_uri",
            "http://localhost:8501/oauth2callback",
            "must match the public callback URL",
        ),
        ("cookie_secret", "replace-with-a-secret", "cookie secret is required"),
    ],
)
def test_production_streamlit_security_rejects_weak_configuration(
    field,
    value,
    message,
):
    kwargs = {
        "public_origin": "https://app.example.test",
        "allowed_origins": ["https://app.example.test"],
        "allowed_hosts": ["app.example.test"],
        "redirect_uri": "https://app.example.test/oauth2callback",
        "cookie_secret": "a" * 64,
    }
    kwargs[field] = value

    with pytest.raises(StreamlitAuthError, match=message):
        validate_streamlit_deployment_security(**kwargs)


@pytest.mark.parametrize(
    ("profile_url", "return_url"),
    [
        ("http://accounts.example.test/user", "https://app.example.test/"),
        (
            "https://accounts.example.test/user?redirect_url=https://attacker.test",
            "https://app.example.test/",
        ),
        ("https://accounts.example.test/user", "https://app.example.test/?next=x"),
        (
            "https://accounts.example.test/user",
            "https://attacker.example.test/",
        ),
    ],
)
def test_account_portal_link_rejects_unsafe_redirect_settings(
    profile_url,
    return_url,
):
    with pytest.raises(StreamlitAuthError):
        build_account_portal_url(
            profile_url,
            return_url,
            ["https://app.example.test/"],
        )


def test_disconnect_request_is_authenticated_and_returns_disconnected_state(
    monkeypatch,
):
    observed = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"disconnected": True}

    def fake_delete(url, *, headers, timeout):
        observed.update(url=url, headers=headers, timeout=timeout)
        return Response()

    monkeypatch.setattr("UI.auth.requests.delete", fake_delete)

    assert disconnect_gmail_account(
        "https://api.example.test",
        "signed-id-token",
    )
    assert observed["url"] == "https://api.example.test/gmail/authorization"
    assert observed["headers"]["Authorization"] == "Bearer signed-id-token"


def test_streamlit_oidc_token_handoff_is_accepted_by_report_api():
    settings = AuthSettings.model_validate(
        {
            "auth_mode": "clerk",
            "clerk_issuer": "https://clerk.example.test",
            "clerk_jwks_url": "https://clerk.example.test/.well-known/jwks.json",
            "clerk_audience": "email-assistant-api",
            "clerk_authorized_parties": ["https://app.example.test"],
            "clerk_user_profile_url": "https://accounts.example.test/user",
            "clerk_streamlit_return_url": "https://app.example.test/",
        }
    )
    claims = {
        "iss": "https://clerk.example.test",
        "sub": "user_123",
        "aud": "email-assistant-api",
        "azp": "email-assistant-api",
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    id_token = jwt.encode(claims, _PRIVATE_KEY, algorithm="RS256")
    user = StubUser(
        is_logged_in=True,
        exp=int(claims["exp"].timestamp()),
        tokens={"id": id_token},
    )
    bearer_token = get_oidc_id_token(user)
    assert bearer_token is not None

    api = FastAPI()
    get_subject = create_verified_subject_dependency(
        settings,
        StubJwksClient(),
    )

    @api.get("/daily-report")
    async def daily_report(
        subject: str = Depends(get_subject),
    ) -> dict[str, str]:
        return {"subject": subject}

    response = TestClient(api).get(
        "/daily-report",
        headers=report_api_headers(bearer_token),
    )

    assert response.status_code == 200
    assert response.json() == {"subject": "user_123"}


def test_sign_out_clears_user_specific_report_state():
    state = {
        "daily_report": {"emails": ["private report"]},
        "report_error": "old error",
        "processing_inbox_results": ["old results"],
<<<<<<< HEAD
=======
        "report_refresh_result": {"status": "success"},
        "run_gmail_refresh": True,
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
        "task_done_0": True,
        "dark_mode": True,
        "selected_date": "2026-11-07",
    }

    clear_report_state(state)

    assert state == {
        "dark_mode": True,
        "selected_date": "2026-11-07",
    }
