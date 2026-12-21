'''Tests Pydantic email and analysis models for correct validation.'''
import json
import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app.authentication import InvalidBearerToken
from app.db.base import Base
from app.db.models import MailboxRecord, ProcessingAttemptRecord
from app.db.repository import EmailRepository
from app.main import app
from app.models.analysis import ActionItem, DateReference, EmailAnalysis
from app.models.email import Email
from app.services.ai_agent import EmailAnalysisError
from app.services.clerk_gmail import (
    GmailScopeNotGranted,
    GoogleAuthorizationRevoked,
    GoogleAccountNotConnected,
    GoogleOAuthCredential,
    GMAIL_READONLY_SCOPE,
)
from app.services.gmail_client import GmailClientError
from app.settings import AuthSettings
from app.services.sse_protocol import validate_sse_event
from app.workflows import email_report


client = TestClient(app)


class StubApiTokenVerifier:
    def verify(self, token: str) -> str:
        subjects = {
            "valid-test-token": "user_test_123",
            "valid-user-two-token": "user_test_456",
        }
        if token not in subjects:
            raise InvalidBearerToken
        return subjects[token]


class StubGoogleAccountClient:
    def __init__(self):
        self.credential = GoogleOAuthCredential(
            access_token=SecretStr("sensitive-google-token"),
            external_account_id="eac_google123",
            scopes=(GMAIL_READONLY_SCOPE,),
        )
        self.error: Exception | None = None
        self.disconnected_users = []
        self.credential_users = []

    async def get_google_credential(self, user_id, *, require_gmail_scope=True):
        self.credential_users.append(user_id)
        if self.error is not None:
            raise self.error
        if user_id == "user_test_123":
            return self.credential
        return GoogleOAuthCredential(
            access_token=SecretStr(f"token-for-{user_id}"),
            external_account_id="eac_google456",
            scopes=(GMAIL_READONLY_SCOPE,),
        )

    async def disconnect_google_account(self, user_id):
        self.disconnected_users.append(user_id)
        if self.error is not None:
            raise self.error
        return True


@pytest.fixture(autouse=True)
def isolated_sqlite_repository(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "development")
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    repository = EmailRepository(
        sessionmaker(bind=engine, expire_on_commit=False)
    )
    app.state.auth_settings = AuthSettings.model_validate({})
    monkeypatch.delattr(app.state, "clerk_token_verifier", raising=False)
    monkeypatch.delattr(app.state, "clerk_google_account_client", raising=False)
    monkeypatch.setattr(email_report, "create_repository_from_env", lambda: repository)
    monkeypatch.setattr(email_report, "mailbox_key_from_env", lambda: "test-mailbox")
    yield
    if hasattr(app.state, "auth_settings"):
        del app.state.auth_settings
    engine.dispose()


def set_clerk_auth_mode(monkeypatch):
    settings = AuthSettings.model_validate(
        {
            "auth_mode": "clerk",
            "clerk_issuer": "https://clerk.example.test",
            "clerk_jwks_url": "https://clerk.example.test/.well-known/jwks.json",
            "clerk_audience": "email-assistant-api",
            "clerk_publishable_key": None,
            "clerk_authorized_parties": ["https://app.example.test"],
            "clerk_user_profile_url": "https://accounts.example.test/user",
            "clerk_streamlit_return_url": "https://app.example.test/",
        }
    )
    google_account_client = StubGoogleAccountClient()
    monkeypatch.setattr(app.state, "auth_settings", settings, raising=False)
    monkeypatch.setattr(
        app.state,
        "clerk_token_verifier",
        StubApiTokenVerifier(),
        raising=False,
    )
    monkeypatch.setattr(
        app.state,
        "clerk_google_account_client",
        google_account_client,
        raising=False,
    )
    return google_account_client


def test_gmail_authorization_status_exposes_state_not_access_token(
    monkeypatch,
    caplog,
):
    set_clerk_auth_mode(monkeypatch)

    response = client.get(
        "/gmail/authorization",
        headers={"Authorization": "Bearer valid-test-token"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "connected": True,
        "requires_reconnect": False,
        "granted_scopes": [GMAIL_READONLY_SCOPE],
        "required_scopes": [GMAIL_READONLY_SCOPE],
    }
    assert "sensitive-google-token" not in response.text
    assert "sensitive-google-token" not in caplog.text


def test_gmail_authorization_status_reports_not_connected(monkeypatch):
    account_client = set_clerk_auth_mode(monkeypatch)
    account_client.error = GoogleAccountNotConnected()

    response = client.get(
        "/gmail/authorization",
        headers={"Authorization": "Bearer valid-test-token"},
    )

    assert response.status_code == 200
    assert response.json()["connected"] is False
    assert response.json()["requires_reconnect"] is False


def test_gmail_authorization_status_reports_missing_scope_as_reconnect(
    monkeypatch,
):
    account_client = set_clerk_auth_mode(monkeypatch)
    account_client.error = GmailScopeNotGranted(("openid", "email"))

    response = client.get(
        "/gmail/authorization",
        headers={"Authorization": "Bearer valid-test-token"},
    )

    assert response.status_code == 200
    assert response.json()["connected"] is False
    assert response.json()["requires_reconnect"] is True
    assert response.json()["granted_scopes"] == ["openid", "email"]


def test_gmail_authorization_status_reports_revoked_grant_as_reconnect(
    monkeypatch,
):
    account_client = set_clerk_auth_mode(monkeypatch)
    account_client.error = GoogleAuthorizationRevoked()

    response = client.get(
        "/gmail/authorization",
        headers={"Authorization": "Bearer valid-test-token"},
    )

    assert response.status_code == 200
    assert response.json()["connected"] is False
    assert response.json()["requires_reconnect"] is True


def test_gmail_account_can_be_disconnected_by_verified_owner(monkeypatch):
    account_client = set_clerk_auth_mode(monkeypatch)

    response = client.delete(
        "/gmail/authorization",
        headers={"Authorization": "Bearer valid-test-token"},
    )

    assert response.status_code == 200
    assert response.json() == {"disconnected": True}
    assert account_client.disconnected_users == ["user_test_123"]


def test_gmail_authorization_routes_reject_anonymous_users(monkeypatch):
    set_clerk_auth_mode(monkeypatch)
    response = client.get("/gmail/authorization")

    assert response.status_code == 401


def test_root():
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>Email Personal Assistant — Your inbox, understood</title>" in response.text
    assert "Your inbox," in response.text
    assert 'id="google-sign-in"' in response.text
    assert 'id="email-sign-up"' in response.text
    assert "What it does" in response.text
    assert "Action required" in response.text
    assert 'id="landing-navigation"' in response.text
    assert 'id="workspace-sidebar-toggle"' in response.text
    assert 'aria-expanded="true"' in response.text
    assert 'id="workspace-sidebar"' in response.text
    assert 'id="gmail-settings"' in response.text


def test_frontend_assets_are_served_from_static_path():
    response = client.get("/static/app.js")

    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    assert "initializeFrontend" in response.text


def test_frontend_config_returns_development_mode_without_secrets():
    response = client.get("/frontend-config")

    assert response.status_code == 200
    assert response.json() == {
        "auth_mode": "development",
        "gmail_local_oauth_enabled": False,
    }


def test_frontend_config_returns_public_clerk_settings_only(monkeypatch):
    settings = AuthSettings.model_validate(
        {
            "auth_mode": "clerk",
            "clerk_issuer": "https://clerk.example.test",
            "clerk_jwks_url": "https://clerk.example.test/.well-known/jwks.json",
            "clerk_audience": "email-assistant-api",
            "clerk_publishable_key": "pk_test_public",
            "clerk_jwt_template": "email-assistant-api",
            "clerk_authorized_parties": ["https://app.example.test"],
            "clerk_user_profile_url": "https://accounts.example.test/user",
            "clerk_streamlit_return_url": "https://app.example.test/",
        }
    )
    monkeypatch.setattr(app.state, "auth_settings", settings, raising=False)

    response = client.get("/frontend-config")

    assert response.status_code == 200
    assert response.json() == {
        "auth_mode": "clerk",
        "gmail_local_oauth_enabled": False,
        "clerk": {
            "publishable_key": "pk_test_public",
            "jwt_template": "email-assistant-api",
            "user_profile_url": "https://accounts.example.test/user",
            "authorized_parties": ["https://app.example.test"],
        },
    }
    assert "secret" not in response.text.lower()


def test_frontend_config_fails_explicitly_when_clerk_key_is_missing(monkeypatch):
    set_clerk_auth_mode(monkeypatch)

    response = client.get("/frontend-config")

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Clerk frontend sign-in is not configured."
    )


def test_api_rejects_untrusted_host_header():
    response = client.get(
        "/",
        headers={"Host": "attacker.example.test"},
    )

    assert response.status_code == 400


def test_api_accepts_configured_trusted_host(monkeypatch):
    settings = AuthSettings.model_validate(
        {"api_trusted_hosts": ["api.example.test"]}
    )
    monkeypatch.setattr(app.state, "auth_settings", settings, raising=False)

    response = client.get(
        "/",
        headers={"Host": "api.example.test"},
    )

    assert response.status_code == 200


def test_api_does_not_enable_cross_origin_browser_access():
    response = client.get(
        "/",
        headers={"Origin": "https://attacker.example.test"},
    )

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_app_lifespan_creates_and_closes_model_runtime(monkeypatch):
    monkeypatch.delenv("GMAIL_LOCAL_OAUTH_ENABLED", raising=False)
    lifecycle = []
    runtime = object()
    observed_runtimes = []

    @asynccontextmanager
    async def fake_open_runtime():
        lifecycle.append("created")
        try:
            yield runtime
        finally:
            lifecycle.append("closed")

    async def fake_generate_report(
        selected_date=None,
        *,
        analysis_runtime=None,
        gmail_access_token=None,
        allow_local_gmail_oauth=False,
        owner_subject=None,
    ):
        observed_runtimes.append(
            (
                analysis_runtime,
                gmail_access_token,
                allow_local_gmail_oauth,
                owner_subject,
            )
        )
        return {"ready": True}

    monkeypatch.setattr(main_module, "open_email_analysis_runtime", fake_open_runtime)
    monkeypatch.setattr(email_report, "generate_report", fake_generate_report)

    with TestClient(app) as lifespan_client:
        assert app.state.email_analysis_runtime is runtime
        assert not hasattr(app.state, "email_polling_task")
        response = lifespan_client.get("/daily-report")
        assert response.status_code == 200
        assert response.json() == {"ready": True}
        assert observed_runtimes == [(runtime, None, False, None)]
        assert lifecycle == ["created"]

    assert lifecycle == ["created", "closed"]
    assert not hasattr(app.state, "email_analysis_runtime")


def test_app_lifespan_runs_local_worker_only_when_local_oauth_enabled(
    monkeypatch,
):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "development")
    monkeypatch.setenv("GMAIL_LOCAL_OAUTH_ENABLED", "true")
    runtime = object()
    lifecycle = []

    @asynccontextmanager
    async def fake_open_runtime():
        yield runtime

    async def fake_worker(analysis_runtime):
        assert analysis_runtime is runtime
        lifecycle.append("started")
        try:
            await asyncio.Event().wait()
        finally:
            lifecycle.append("stopped")

    monkeypatch.setattr(main_module, "open_email_analysis_runtime", fake_open_runtime)
    monkeypatch.setattr(main_module, "run_local_email_polling_worker", fake_worker)

    with TestClient(app) as lifespan_client:
        assert lifespan_client.get("/").status_code == 200
        assert lifecycle == ["started"]
        assert app.state.email_polling_task is not None

    assert lifecycle == ["started", "stopped"]
    assert not hasattr(app.state, "email_polling_task")


def test_clerk_lifespan_configures_and_clears_token_verifier(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "clerk")
    monkeypatch.setenv("CLERK_ISSUER", "https://example.clerk.accounts.dev")
    monkeypatch.setenv(
        "CLERK_JWKS_URL",
        "https://example.clerk.accounts.dev/.well-known/jwks.json",
    )
    monkeypatch.setenv("CLERK_AUDIENCE", "email-assistant-api")
    monkeypatch.setenv(
        "CLERK_AUTHORIZED_PARTIES",
        '["https://email.example.com"]',
    )
    monkeypatch.setenv(
        "CLERK_USER_PROFILE_URL",
        "https://accounts.example.clerk.accounts.dev/user",
    )
    monkeypatch.setenv(
        "CLERK_STREAMLIT_RETURN_URL",
        "https://email.example.com/",
    )
    monkeypatch.setenv("CLERK_SECRET_KEY", "sk_test_example")

    @asynccontextmanager
    async def fake_open_runtime():
        yield object()

    monkeypatch.setattr(main_module, "open_email_analysis_runtime", fake_open_runtime)

    with TestClient(app) as lifespan_client:
        assert app.state.auth_settings.auth_mode == "clerk"
        assert app.state.clerk_token_verifier is not None
        assert app.state.clerk_google_account_client is not None
        response = lifespan_client.get("/daily-report")
        assert response.status_code == 401

    assert not hasattr(app.state, "auth_settings")
    assert not hasattr(app.state, "clerk_token_verifier")
    assert not hasattr(app.state, "clerk_google_account_client")


def make_email(email_id: str) -> Email:
    return Email(
        id=email_id,
        sender="sender@example.com",
        subject=f"Subject {email_id}",
        received_at=datetime(2026, 10, 15, 7, 30),
        body="Test email body.",
    )


def make_analysis(email_id: str) -> EmailAnalysis:
    return EmailAnalysis(
        email_id=email_id,
        summary="A test email.",
        category="work",
        is_important=False,
        priority="low",
    )


def parse_sse_events(response_text: str) -> list[dict]:
    return [
        json.loads(line.removeprefix("data: "))
        for line in response_text.splitlines()
        if line.startswith("data: ")
    ]


async def _async_value(value):
    return value


async def _record_async_call(calls, kwargs):
    calls.append(kwargs)
    return []


def test_daily_report_hides_internal_error_details(monkeypatch):
    async def fail_to_load(selected_date=None, **kwargs):
        raise OSError("sensitive local path")

    monkeypatch.setattr(email_report, "load_emails", fail_to_load)

    response = client.get("/daily-report")

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Daily report could not be generated. Check the server logs."
    )
    assert "sensitive local path" not in response.text


def test_daily_report_sanitizes_and_logs_unexpected_failure_once(
    monkeypatch,
    caplog,
):
    failure = RuntimeError("sensitive internal details")
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_value([]),
    )

    def fail_to_generate(analyses):
        raise failure

    monkeypatch.setattr(email_report, "generate_daily_report", fail_to_generate)

    response = client.get("/daily-report")

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Daily report could not be generated. Check the server logs."
    )
    assert caplog.text.count("Unexpected daily report failure;") == 1
    assert "error_type=RuntimeError" in caplog.text
    assert "sensitive internal details" not in caplog.text


def test_daily_report_returns_generated_report(monkeypatch):
    emails = [make_email("email-1"), make_email("email-2")]
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_value(emails),
    )

    async def analyze(email):
        return EmailAnalysis(
            email_id=email.id,
            summary="A test email.",
            category="work",
            is_important=True,
            priority="high",
            action_items=[
                ActionItem(
                    task="Send the report",
                    deadline="tomorrow",
                    structured_deadline=DateReference(
                        original_phrase="tomorrow",
                        normalized_date=date(2026, 10, 16),
                        evidence="Please send the report tomorrow.",
                        resolution_status="resolved",
                    ),
                )
            ],
            deadlines=["tomorrow"],
            structured_deadlines=[
                DateReference(
                    original_phrase="tomorrow",
                    normalized_date=date(2026, 10, 16),
                    evidence="Please send the report tomorrow.",
                    resolution_status="resolved",
                )
            ],
        )

    monkeypatch.setattr(email_report, "analyze_email", analyze)

    response = client.get("/daily-report")

    assert response.status_code == 200
    assert response.json()["total_emails"] == 2
    report = response.json()
    assert len(report["action_items"]) == 2
    assert report["action_items"][0]["deadline"] == "tomorrow"
    assert report["action_items"][0]["structured_deadline"]["normalized_date"] == (
        "2026-10-16"
    )
    assert report["deadlines"][0]["deadline"] == "tomorrow"
    assert report["deadlines"][0]["date_details"]["evidence"] == (
        "Please send the report tomorrow."
    )


def test_daily_report_returns_empty_report_for_empty_inbox(monkeypatch):
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_value([]),
    )

    response = client.get("/daily-report")

    assert response.status_code == 200
    assert response.json() == {
        "total_emails": 0,
        "important_updates": [],
        "action_items": [],
        "deadlines": [],
        "events": [],
        "priority_emails": [],
    }


@pytest.mark.parametrize("path", ["/daily-report", "/daily-report/stream"])
def test_report_routes_require_bearer_authentication_in_clerk_mode(
    monkeypatch,
    path,
):
    set_clerk_auth_mode(monkeypatch)

    response = client.get(path)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_authenticated_clerk_user_can_access_daily_report(monkeypatch):
    set_clerk_auth_mode(monkeypatch)
    report_calls = []

    async def generate_report(
        selected_date=None,
        *,
        analysis_runtime=None,
        gmail_access_token=None,
        allow_local_gmail_oauth=False,
        owner_subject=None,
    ):
        report_calls.append(
            (
                selected_date,
                analysis_runtime,
                gmail_access_token,
                allow_local_gmail_oauth,
                owner_subject,
            )
        )
        return {"subject": "from verified user"}

    monkeypatch.setattr(email_report, "generate_report", generate_report)
    google_client = app.state.clerk_google_account_client

    response = client.get(
        "/daily-report",
        headers={"Authorization": "Bearer valid-test-token"},
    )

    assert response.status_code == 200
    assert response.json() == {"subject": "from verified user"}
    assert report_calls == [
        (None, None, google_client.credential.access_token, False, "user_test_123")
    ]
    assert google_client.credential_users == ["user_test_123"]


def test_email_assistant_passes_clerk_credentials_only_to_agent_tool(monkeypatch):
    account_client = set_clerk_auth_mode(monkeypatch)
    runtime = object()
    monkeypatch.setattr(app.state, "email_analysis_runtime", runtime, raising=False)
    observed = []

    async def answer_question(
        passed_runtime,
        question,
        *,
        access_token=None,
        allow_local_oauth=False,
    ):
        observed.append(
            (passed_runtime, question, access_token, allow_local_oauth)
        )
        return "I found one matching email."

    monkeypatch.setattr(main_module, "answer_email_question", answer_question)

    response = client.post(
        "/email-assistant",
        headers={
            "Authorization": "Bearer valid-test-token",
            "Host": "localhost",
        },
        json={"question": "Find the project update."},
    )

    assert response.status_code == 200
    assert response.json() == {"answer": "I found one matching email."}
    assert "sensitive-google-token" not in response.text
    assert observed == [
        (
            runtime,
            "Find the project update.",
            account_client.credential.access_token,
            False,
        )
    ]
    assert account_client.credential_users == ["user_test_123"]


def test_email_assistant_rejects_missing_auth_and_invalid_questions(monkeypatch):
    set_clerk_auth_mode(monkeypatch)

    unauthorized = client.post(
        "/email-assistant",
        headers={"Host": "localhost"},
        json={"question": "Find the project update."},
    )
    invalid_token = client.post(
        "/email-assistant",
        headers={
            "Authorization": "Bearer invalid-test-token",
            "Host": "localhost",
        },
        json={"question": "Find the project update."},
    )
    invalid_question = client.post(
        "/email-assistant",
        headers={
            "Authorization": "Bearer valid-test-token",
            "Host": "localhost",
        },
        json={"question": "   "},
    )

    assert unauthorized.status_code == 401
    assert invalid_token.status_code == 401
    assert invalid_question.status_code == 422


def test_email_assistant_does_not_report_gmail_failure_as_no_matches(
    monkeypatch,
    caplog,
):
    runtime = object()
    monkeypatch.setattr(app.state, "email_analysis_runtime", runtime, raising=False)

    async def fail_search(*args, **kwargs):
        raise GmailClientError("sensitive Gmail response detail")

    monkeypatch.setattr(main_module, "answer_email_question", fail_search)

    response = client.post(
        "/email-assistant",
        headers={"Host": "localhost"},
        json={"question": "Find the project update."},
    )

    assert response.status_code == 502
    assert response.json() == {"detail": "Gmail search could not be completed."}
    assert "sensitive Gmail response detail" not in response.text
    assert "sensitive Gmail response detail" not in caplog.text


def test_report_routes_reject_invalid_clerk_token(monkeypatch):
    set_clerk_auth_mode(monkeypatch)

    for path in ("/daily-report/stream", "/daily-report/analyses"):
        response = client.get(
            path,
            headers={"Authorization": "Bearer invalid-test-token"},
        )

        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"


def test_authenticated_clerk_user_can_access_report_stream(monkeypatch):
    account_client = set_clerk_auth_mode(monkeypatch)
    observed_credentials = []

    async def load_emails(
        *,
        selected_date,
        access_token,
        allow_local_oauth,
        runtime,
    ):
        observed_credentials.append(
            (selected_date, access_token, allow_local_oauth)
        )
        return []

    monkeypatch.setattr(email_report, "load_emails", load_emails)

    response = client.get(
        "/daily-report/stream",
        headers={"Authorization": "Bearer valid-test-token"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert parse_sse_events(response.text)[-1]["type"] == "completed"
    assert "sensitive-google-token" not in response.text
    assert observed_credentials == [
        (None, account_client.credential.access_token, False)
    ]
    assert account_client.credential_users == ["user_test_123"]


@pytest.mark.parametrize(
    "error",
    [GoogleAccountNotConnected(), GoogleAuthorizationRevoked()],
)
def test_report_rejects_missing_or_revoked_gmail_grant_without_fallback(
    monkeypatch,
    error,
):
    account_client = set_clerk_auth_mode(monkeypatch)
    account_client.error = error
    load_calls = []
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda **kwargs: _record_async_call(load_calls, kwargs),
    )

    response = client.get(
        "/daily-report",
        headers={"Authorization": "Bearer valid-test-token"},
    )

    assert response.status_code == 403
    assert load_calls == []


def test_clerk_users_get_isolated_report_persistence_and_ignore_legacy_default(
    monkeypatch,
):
    set_clerk_auth_mode(monkeypatch)
    monkeypatch.setenv("MAILBOX_KEY", "default")
    repository = email_report.create_repository_from_env()

    legacy_email = make_email("same-gmail-message")
    legacy_run_id, legacy_records = repository.start_run(
        "default",
        [legacy_email],
    )
    legacy_record = legacy_records[legacy_email.id]
    legacy_attempt_id = repository.mark_processing(
        legacy_run_id,
        legacy_record.id,
    )
    assert legacy_attempt_id is not None
    repository.mark_processed(
        legacy_run_id,
        legacy_record.id,
        legacy_attempt_id,
        make_analysis(legacy_email.id).model_copy(
            update={"summary": "legacy default mailbox analysis"}
        ),
    )
    repository.finish_run(legacy_run_id)

    async def load_for_user(
        *, selected_date, access_token, allow_local_oauth, runtime
    ):
        body = access_token.get_secret_value()
        return [
            Email(
                id="same-gmail-message",
                sender="sender@example.com",
                subject="Private user message",
                received_at=datetime(2026, 10, 15, 7, 30),
                body=body,
            )
        ]

    analysis_calls = []

    async def analyze(email):
        analysis_calls.append(email.body)
        return EmailAnalysis(
            email_id=email.id,
            summary=f"Private analysis for {email.body}",
            category="work",
            is_important=True,
            priority="high",
        )

    monkeypatch.setattr(email_report, "load_emails", load_for_user)
    monkeypatch.setattr(email_report, "analyze_email", analyze)

    first_user_headers = {"Authorization": "Bearer valid-test-token"}
    second_user_headers = {"Authorization": "Bearer valid-user-two-token"}
    first_user_report = client.get(
        "/daily-report",
        headers=first_user_headers,
    ).json()
    second_user_report = client.get(
        "/daily-report",
        headers=second_user_headers,
    ).json()
    first_user_reused_report = client.get(
        "/daily-report",
        headers=first_user_headers,
    ).json()
    second_user_reused_report = client.get(
        "/daily-report",
        headers=second_user_headers,
    ).json()

    assert first_user_report["important_updates"][0]["summary"] == (
        "Private analysis for sensitive-google-token"
    )
    assert second_user_report["important_updates"][0]["summary"] == (
        "Private analysis for token-for-user_test_456"
    )
    assert first_user_reused_report == first_user_report
    assert second_user_reused_report == second_user_report
    assert analysis_calls == [
        "sensitive-google-token",
        "token-for-user_test_456",
    ]

    with repository.session_factory() as session:
        mailbox_keys = set(
            session.scalars(
                select(MailboxRecord.account_key)
            ).all()
        )
    assert mailbox_keys == {
        "default",
        "clerk:user_test_123",
        "clerk:user_test_456",
    }


def test_daily_report_fails_fast_when_an_email_analysis_fails(monkeypatch, caplog):
    emails = [
        make_email("email-1"),
        make_email("email-2"),
        make_email("email-3"),
    ]
    analyzed = []
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_value(emails),
    )

    async def analyze(email):
        analyzed.append(email.id)
        if email.id == "email-2":
            raise EmailAnalysisError("model unavailable")
        return make_analysis(email.id)

    monkeypatch.setattr(email_report, "analyze_email", analyze)

    response = client.get("/daily-report")

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Daily report could not be generated. Check the server logs."
    )
    assert analyzed == ["email-1", "email-2", "email-3"]
    assert caplog.text.count("Failed while analyzing emails.") == 1
    assert "model unavailable" not in caplog.text


def test_daily_report_passes_selected_date_to_loader(monkeypatch):
    selected_dates = []

    async def load_for_date(*, selected_date, **kwargs):
        selected_dates.append(
            (selected_date, {key: value for key, value in kwargs.items() if key != "runtime"})
        )
        return []

    monkeypatch.setattr(email_report, "load_emails", load_for_date)

    response = client.get("/daily-report?date=2026-10-29")

    assert response.status_code == 200
    assert selected_dates == [
        (
            date(2026, 10, 29),
            {"access_token": None, "allow_local_oauth": False},
        )
    ]


def test_daily_report_rejects_invalid_date():
    response = client.get("/daily-report?date=not-a-date")

    assert response.status_code == 422


def test_daily_history_endpoints_return_saved_reports_for_the_owner():
    repository = email_report.create_repository_from_env()
    report_date = datetime.now(timezone.utc).date()
    repository.start_run("test-mailbox", [])
    repository.save_daily_history(
        "test-mailbox",
        report_date,
        "partial",
        1,
        {
            "important_updates": [{"email_id": "mail-1", "summary": "Update"}],
            "priority_emails": [],
            "action_items": [{"email_id": "mail-1", "task": "Review"}],
            "deadlines": [],
            "events": [],
        },
    )

    list_response = client.get("/daily-report/history")
    detail_response = client.get(
        f"/daily-report/history/{report_date.isoformat()}"
    )

    assert list_response.status_code == 200
    assert list_response.json() == {
        "reports": [
            {
                "date": report_date.isoformat(),
                "status": "partial",
                "total_emails": 1,
            }
        ]
    }
    assert detail_response.status_code == 200
    assert detail_response.json()["report"]["action_items"] == [
        {"email_id": "mail-1", "task": "Review"}
    ]
    assert client.get(
        f"/daily-report/history/{(report_date - timedelta(days=1)).isoformat()}"
    ).status_code == 404


def test_saved_daily_analyses_endpoint_reads_database_without_processing(
    monkeypatch,
):
    repository = email_report.create_repository_from_env()
    email = make_email("saved-message")
    run_id, records = repository.start_run("test-mailbox", [email])
    record = records[email.id]
    attempt_id = repository.mark_processing(run_id, record.id)
    assert attempt_id is not None
    repository.mark_processed(
        run_id,
        record.id,
        attempt_id,
        make_analysis(email.id),
    )
    repository.finish_run(run_id)

    def unexpected_processing(*args, **kwargs):
        raise AssertionError("The saved-analyses endpoint must not process Gmail.")

    monkeypatch.setattr(email_report, "load_emails", unexpected_processing)
    monkeypatch.setattr(email_report, "analyze_email", unexpected_processing)

    response = client.get("/daily-report/analyses?date=2026-10-15")

    assert response.status_code == 200
    assert response.json()["date"] == "2026-10-15"
    assert response.json()["total_emails"] == 1
    assert response.json()["emails"][0]["email"]["subject"] == (
        "Subject saved-message"
    )
    assert response.json()["emails"][0]["analysis"]["summary"] == "A test email."
    assert response.json()["report"]["total_emails"] == 1


def test_clerk_history_endpoints_are_isolated_by_mailbox(monkeypatch):
    set_clerk_auth_mode(monkeypatch)
    repository = email_report.create_repository_from_env()
    first_date = datetime.now(timezone.utc).date()
    second_date = first_date - timedelta(days=1)
    report_data = {
        "important_updates": [],
        "priority_emails": [],
        "action_items": [],
        "deadlines": [],
        "events": [],
    }
    for mailbox_key, report_date in (
        ("clerk:user_test_123", first_date),
        ("clerk:user_test_456", second_date),
    ):
        repository.start_run(mailbox_key, [])
        repository.save_daily_history(
            mailbox_key,
            report_date,
            "completed",
            0,
            report_data,
        )

    headers = {"Authorization": "Bearer valid-test-token"}
    list_response = client.get("/daily-report/history", headers=headers)
    other_user_report = client.get(
        f"/daily-report/history/{second_date.isoformat()}",
        headers=headers,
    )

    assert list_response.status_code == 200
    assert list_response.json()["reports"] == [
        {
            "date": first_date.isoformat(),
            "status": "completed",
            "total_emails": 0,
        }
    ]
    assert other_user_report.status_code == 404


def test_daily_report_reuses_saved_analysis_on_next_request(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    repository = EmailRepository(
        sessionmaker(bind=engine, expire_on_commit=False)
    )
    emails = [make_email("persisted-email")]
    calls = []

    async def analyze(email):
        calls.append(email.id)
        return make_analysis(email.id)

    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_value(emails),
    )
    monkeypatch.setattr(email_report, "analyze_email", analyze)
    monkeypatch.setattr(email_report, "create_repository_from_env", lambda: repository)
    monkeypatch.setattr(email_report, "mailbox_key_from_env", lambda: "test-mailbox")

    first_response = client.get("/daily-report")
    second_response = client.get("/daily-report")

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert first_response.json() == second_response.json()
    assert calls == ["persisted-email"]
    with sessionmaker(bind=engine)() as session:
        attempts = session.scalars(select(ProcessingAttemptRecord)).all()
        assert len(attempts) == 1
        assert attempts[0].status == "succeeded"
    engine.dispose()


def test_stream_hides_report_setup_error(monkeypatch):
    async def fail_to_load(selected_date=None, **kwargs):
        raise OSError("sensitive local path")

    monkeypatch.setattr(email_report, "load_emails", fail_to_load)

    response = client.get("/daily-report/stream")
    events = parse_sse_events(response.text)

    assert events[-1] == {
        "type": "error",
        "message": "Daily report could not be generated. Check the server logs.",
    }
    assert "sensitive local path" not in response.text


def test_stream_reports_partial_completion(monkeypatch, caplog):
    emails = [
        make_email("email-1"),
        make_email("email-2"),
        make_email("email-3"),
    ]
    analyzed = []

    async def analyze(email):
        analyzed.append(email.id)
        if email.id == "email-2":
            raise EmailAnalysisError("sensitive model error")
        return make_analysis(email.id)

    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_value(emails),
    )
    monkeypatch.setattr(email_report, "analyze_email", analyze)

    with caplog.at_level("INFO"):
        response = client.get("/daily-report/stream")
    events = parse_sse_events(response.text)

    assert all(validate_sse_event(event) for event in events)

    email_error = next(event for event in events if event["type"] == "email_error")
    completed = next(event for event in events if event["type"] == "completed")

    assert email_error["message"] == (
        "Email analysis failed. Check the server logs."
    )
    assert "sensitive model error" not in response.text
    assert completed["status"] == "partial"
    assert completed["successful"] == 2
    assert completed["failed"] == 1
    assert completed["report"]["total_emails"] == 2
    assert analyzed == ["email-1", "email-2", "email-3"]
    successful_email_ids = [
        event["analysis"]["email_id"]
        for event in events
        if event["type"] == "email_completed"
    ]
    assert successful_email_ids == ["email-1", "email-3"]

    logged_messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "Email source loaded count=3" in logged_messages
    assert "Email processing completed index=1 total=3" in logged_messages
    assert "Email processing failed index=2 total=3" in logged_messages
    assert "Email processing completed index=3 total=3" in logged_messages
    assert "Subject email-1" not in logged_messages
    assert "Subject email-2" not in logged_messages
    assert "sensitive model error" not in logged_messages
    assert logged_messages.count("Email processing failed index=2 total=3") == 1
    assert "Report generated duration_seconds=" in logged_messages


def test_stream_does_not_convert_unexpected_exception_to_partial_result(
    monkeypatch,
    caplog,
):
    emails = [make_email("email-1"), make_email("email-2")]
    analyzed = []
    monkeypatch.setattr(
        email_report,
        "load_emails",
        lambda selected_date=None, **kwargs: _async_value(emails),
    )

    async def analyze(email):
        analyzed.append(email.id)
        if email.id == "email-1":
            raise RuntimeError("unexpected programming failure")
        return make_analysis(email.id)

    monkeypatch.setattr(email_report, "analyze_email", analyze)

    response = client.get("/daily-report/stream")
    events = parse_sse_events(response.text)

    assert analyzed == ["email-1", "email-2"]
    assert events[0]["type"] == "started"
    assert events[-1] == {
        "type": "error",
        "message": "Daily report could not be generated. Check the server logs.",
    }
    assert all(event["type"] != "email_error" for event in events)
    assert "unexpected programming failure" not in response.text
    assert caplog.text.count("Daily report stream failed;") == 1
    assert "error_type=RuntimeError" in caplog.text
    assert "unexpected programming failure" not in caplog.text


def test_stream_logs_workflow_stage_and_underlying_error_type(
    monkeypatch,
    caplog,
):
    async def fail_loading_emails(*, selected_date=None, **kwargs):
        raise email_report.EmailLoadError("private Gmail failure details")

    monkeypatch.setattr(email_report, "load_emails", fail_loading_emails)

    response = client.get("/daily-report/stream")
    events = parse_sse_events(response.text)

    assert events[-1] == {
        "type": "error",
        "message": "Daily report could not be generated. Check the server logs.",
    }
    assert "Daily report stream failed; stage=loading emails" in caplog.text
    assert "error_type=EmailLoadError" in caplog.text
    assert "private Gmail failure details" not in response.text
    assert "private Gmail failure details" not in caplog.text


def test_stream_passes_selected_date_to_loader(monkeypatch):
    selected_dates = []

    async def load_for_date(*, selected_date, **kwargs):
        selected_dates.append(
            (selected_date, kwargs.get("access_token"), kwargs.get("allow_local_oauth"))
        )
        return []

    monkeypatch.setattr(email_report, "load_emails", load_for_date)

    response = client.get("/daily-report/stream?date=2026-10-29")
    events = parse_sse_events(response.text)

    assert selected_dates == [(date(2026, 10, 29), None, False)]
    assert events[0]["type"] == "started"
    assert events[-1]["type"] == "completed"
    assert events[-1]["status"] == "success"
    assert events[-1]["successful"] == 0
    assert events[-1]["failed"] == 0
    assert events[-1]["report"]["total_emails"] == 0