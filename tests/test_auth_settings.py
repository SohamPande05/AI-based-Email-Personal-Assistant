import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient

from app.main import app
from app.settings import AuthSettings, ClerkBackendSettings


AUTH_ENV_VARS = (
    "APP_ENV",
    "AUTH_MODE",
    "GMAIL_LOCAL_OAUTH_ENABLED",
    "API_BASE_URL",
    "API_TRUSTED_HOSTS",
    "CLERK_ISSUER",
    "CLERK_JWKS_URL",
    "CLERK_AUDIENCE",
    "CLERK_AUTHORIZED_PARTIES",
    "CLERK_SECRET_KEY",
    "CLERK_USER_PROFILE_URL",
    "CLERK_STREAMLIT_RETURN_URL",
)


def _clear_auth_environment(monkeypatch):
    for name in AUTH_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _auth_settings_without_dotenv() -> AuthSettings:
    return AuthSettings(_env_file=None)  # type: ignore[call-arg]


def _backend_settings_without_dotenv() -> ClerkBackendSettings:
    return ClerkBackendSettings(_env_file=None)  # type: ignore[call-arg]


def test_auth_settings_default_to_local_development(monkeypatch):
    _clear_auth_environment(monkeypatch)

    settings = _auth_settings_without_dotenv()

    assert settings.app_env == "development"
    assert settings.auth_mode == "development"
    assert settings.clerk_issuer is None
    assert settings.clerk_jwks_url is None
    assert settings.clerk_authorized_parties == []
    assert settings.gmail_local_oauth_enabled is False
    assert str(settings.api_base_url) == "http://127.0.0.1:8000/"
    assert settings.effective_api_trusted_hosts == [
        "localhost",
        "127.0.0.1",
        "testserver",
    ]


def test_local_gmail_oauth_requires_explicit_development_configuration():
    settings = AuthSettings.model_validate(
        {
            "app_env": "development",
            "auth_mode": "development",
            "gmail_local_oauth_enabled": True,
        }
    )

    assert settings.gmail_local_oauth_enabled is True


def test_local_gmail_oauth_configuration_loads_from_environment(monkeypatch):
    _clear_auth_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "development")
    monkeypatch.setenv("GMAIL_LOCAL_OAUTH_ENABLED", "true")

    assert _auth_settings_without_dotenv().gmail_local_oauth_enabled is True


@pytest.mark.parametrize(
    ("app_env", "auth_mode"),
    [
        ("production", "clerk"),
        ("development", "clerk"),
    ],
)
def test_local_gmail_oauth_is_rejected_outside_unauthenticated_development(
    app_env,
    auth_mode,
):
    with pytest.raises(ValidationError, match="GMAIL_LOCAL_OAUTH_ENABLED"):
        AuthSettings.model_validate(
            {
                "app_env": app_env,
                "auth_mode": auth_mode,
                "gmail_local_oauth_enabled": True,
            }
        )


def test_clerk_auth_settings_load_verification_configuration(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "clerk")
    monkeypatch.setenv("CLERK_ISSUER", "https://example.clerk.accounts.dev")
    monkeypatch.setenv(
        "CLERK_JWKS_URL",
        "https://example.clerk.accounts.dev/.well-known/jwks.json",
    )
    monkeypatch.setenv("CLERK_AUDIENCE", "email-assistant-api")
    monkeypatch.setenv(
        "CLERK_AUTHORIZED_PARTIES",
        '["https://email.example.com", "https://ui.example.com"]',
    )
    monkeypatch.setenv(
        "CLERK_USER_PROFILE_URL",
        "https://accounts.example.clerk.accounts.dev/user",
    )
    monkeypatch.setenv(
        "CLERK_STREAMLIT_RETURN_URL",
        "https://email.example.com/",
    )

    settings = _auth_settings_without_dotenv()

    assert str(settings.clerk_issuer) == "https://example.clerk.accounts.dev/"
    assert str(settings.clerk_jwks_url) == (
        "https://example.clerk.accounts.dev/.well-known/jwks.json"
    )
    assert settings.clerk_audience == "email-assistant-api"
    assert [str(origin) for origin in settings.clerk_authorized_parties] == [
        "https://email.example.com/",
        "https://ui.example.com/",
    ]
    assert str(settings.clerk_user_profile_url) == (
        "https://accounts.example.clerk.accounts.dev/user"
    )
    assert str(settings.clerk_streamlit_return_url) == (
        "https://email.example.com/"
    )


def test_production_requires_clerk_authentication(monkeypatch):
    _clear_auth_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")

    with pytest.raises(ValidationError, match="Production requires AUTH_MODE=clerk"):
        _auth_settings_without_dotenv()


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("API_TRUSTED_HOSTS", None, "API_TRUSTED_HOSTS"),
        ("API_BASE_URL", "http://api.example.com", "API_BASE_URL must use HTTPS"),
        (
            "API_BASE_URL",
            "https://api.example.com/reports",
            "API_BASE_URL must be an origin",
        ),
        (
            "API_TRUSTED_HOSTS",
            '["*"]',
            "exact hostnames",
        ),
        (
            "API_TRUSTED_HOSTS",
            '["api.example.com:8000"]',
            "exact hostnames",
        ),
    ],
)
def test_production_api_deployment_settings_fail_closed(
    monkeypatch,
    name,
    value,
    message,
):
    _clear_auth_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_MODE", "clerk")
    monkeypatch.setenv("API_BASE_URL", "https://api.example.com")
    monkeypatch.setenv("API_TRUSTED_HOSTS", '["api.example.com"]')
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError, match=message):
        _auth_settings_without_dotenv()


def test_production_api_deployment_settings_accept_exact_https_origins(
    monkeypatch,
):
    _clear_auth_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_MODE", "clerk")
    monkeypatch.setenv("API_BASE_URL", "https://api.example.com")
    monkeypatch.setenv(
        "API_TRUSTED_HOSTS",
        '["api.example.com", "internal-api"]',
    )
    monkeypatch.setenv("CLERK_ISSUER", "https://clerk.example.test")
    monkeypatch.setenv("CLERK_JWKS_URL", "https://clerk.example.test/jwks")
    monkeypatch.setenv("CLERK_AUDIENCE", "email-assistant-api")
    monkeypatch.setenv(
        "CLERK_AUTHORIZED_PARTIES",
        '["https://app.example.com"]',
    )
    monkeypatch.setenv(
        "CLERK_USER_PROFILE_URL",
        "https://accounts.example.test/user",
    )
    monkeypatch.setenv(
        "CLERK_STREAMLIT_RETURN_URL",
        "https://app.example.com/",
    )

    settings = _auth_settings_without_dotenv()

    assert str(settings.api_base_url) == "https://api.example.com/"
    assert settings.effective_api_trusted_hosts == [
        "api.example.com",
        "internal-api",
    ]


def test_clerk_mode_rejects_non_local_http_api_url():
    with pytest.raises(ValidationError, match="API_BASE_URL must use HTTPS"):
        AuthSettings.model_validate(
            {
                "auth_mode": "clerk",
                "api_base_url": "http://api.example.test",
                "clerk_issuer": "https://clerk.example.test",
                "clerk_jwks_url": "https://clerk.example.test/jwks",
                "clerk_audience": "email-assistant-api",
                "clerk_authorized_parties": ["https://app.example.test"],
                "clerk_user_profile_url": "https://accounts.example.test/user",
                "clerk_streamlit_return_url": "https://app.example.test/",
            }
        )


def test_application_startup_fails_closed_for_invalid_production_config(
    monkeypatch,
):
    _clear_auth_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_MODE", "development")

    with pytest.raises(ValidationError, match="Production requires AUTH_MODE=clerk"):
        with TestClient(app):
            pass


def test_clerk_authentication_requires_verifier_and_portal_settings(monkeypatch):
    _clear_auth_environment(monkeypatch)
    monkeypatch.setenv("AUTH_MODE", "clerk")

    with pytest.raises(
        ValidationError,
        match=(
            "CLERK_ISSUER, CLERK_JWKS_URL, CLERK_AUDIENCE, "
            "CLERK_USER_PROFILE_URL, CLERK_STREAMLIT_RETURN_URL, "
            "CLERK_AUTHORIZED_PARTIES"
        ),
    ):
        _auth_settings_without_dotenv()


def test_streamlit_clerk_settings_do_not_require_backend_secret(monkeypatch):
    _clear_auth_environment(monkeypatch)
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

    settings = _auth_settings_without_dotenv()

    assert settings.auth_mode == "clerk"


def test_backend_clerk_settings_load_secret_separately(monkeypatch):
    _clear_auth_environment(monkeypatch)
    monkeypatch.setenv("CLERK_SECRET_KEY", "sk_test_example")

    settings = _backend_settings_without_dotenv()

    assert settings.clerk_secret_key.get_secret_value() == "sk_test_example"


def test_localhost_http_origin_is_allowed_only_for_development_clerk_mode():
    settings = AuthSettings.model_validate(
        {
            "auth_mode": "clerk",
            "clerk_issuer": "https://example.clerk.accounts.dev",
            "clerk_jwks_url": "https://example.clerk.accounts.dev/.well-known/jwks.json",
            "clerk_audience": "email-assistant-api",
            "clerk_authorized_parties": ["http://localhost:8501"],
            "clerk_user_profile_url": (
                "https://accounts.example.clerk.accounts.dev/user"
            ),
            "clerk_streamlit_return_url": "http://localhost:8501/",
        }
    )

    assert str(settings.clerk_streamlit_return_url) == "http://localhost:8501/"


def test_api_startup_requires_clerk_backend_secret_key(monkeypatch):
    _clear_auth_environment(monkeypatch)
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
    monkeypatch.setenv("CLERK_SECRET_KEY", "")

    with pytest.raises(ValidationError, match="clerk_secret_key"):
        with TestClient(app):
            pass


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CLERK_ISSUER", "http://clerk.example.test"),
        ("CLERK_JWKS_URL", "http://clerk.example.test/jwks"),
        (
            "CLERK_AUTHORIZED_PARTIES",
            '["http://app.example.test"]',
        ),
        (
            "CLERK_AUTHORIZED_PARTIES",
            '["https://app.example.test/untrusted-path"]',
        ),
        (
            "CLERK_USER_PROFILE_URL",
            "https://accounts.example.test/user?redirect_url=https://attacker.test",
        ),
        (
            "CLERK_USER_PROFILE_URL",
            "https://accounts.example.test/sign-in",
        ),
        (
            "CLERK_STREAMLIT_RETURN_URL",
            "https://attacker.example.test/",
        ),
        (
            "CLERK_STREAMLIT_RETURN_URL",
            "https://app.example.test/?redirect=https://attacker.test",
        ),
    ],
)
def test_clerk_auth_settings_reject_insecure_or_non_origin_urls(
    monkeypatch,
    name,
    value,
):
    monkeypatch.setenv("AUTH_MODE", "clerk")
    monkeypatch.setenv("CLERK_ISSUER", "https://clerk.example.test")
    monkeypatch.setenv("CLERK_JWKS_URL", "https://clerk.example.test/jwks")
    monkeypatch.setenv("CLERK_AUDIENCE", "email-assistant-api")
    monkeypatch.setenv(
        "CLERK_AUTHORIZED_PARTIES",
        '["https://app.example.test"]',
    )
    monkeypatch.setenv("CLERK_SECRET_KEY", "sk_test_example")
    monkeypatch.setenv(
        "CLERK_USER_PROFILE_URL",
        "https://accounts.example.test/user",
    )
    monkeypatch.setenv(
        "CLERK_STREAMLIT_RETURN_URL",
        "https://app.example.test/",
    )
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        _auth_settings_without_dotenv()
