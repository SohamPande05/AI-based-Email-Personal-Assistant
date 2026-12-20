"""Streamlit OIDC session helpers for authenticated API requests."""

<<<<<<< HEAD
from collections.abc import Iterable, Mapping
=======
from collections.abc import Callable, Iterable, Mapping
from datetime import date
import json
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
import time
from typing import Any, Protocol
from urllib.parse import urlencode, urlparse

import requests

<<<<<<< HEAD
=======
from app.services.sse_protocol import validate_sse_event
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
from app.settings import AuthSettings


class StreamlitAuthError(ValueError):
    """Raised when the Streamlit OIDC session is missing required data."""


class StreamlitSessionExpired(StreamlitAuthError):
    """Raised when the current OIDC identity token has expired."""


<<<<<<< HEAD
=======
class ReportStreamError(RuntimeError):
    """Raised when the report stream fails or ends before completion."""


>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
_STREAMLIT_AUTH_SETTING_FIELDS = {
    "APP_ENV": "app_env",
    "AUTH_MODE": "auth_mode",
    "GMAIL_LOCAL_OAUTH_ENABLED": "gmail_local_oauth_enabled",
    "API_BASE_URL": "api_base_url",
    "API_TRUSTED_HOSTS": "api_trusted_hosts",
    "CLERK_ISSUER": "clerk_issuer",
    "CLERK_JWKS_URL": "clerk_jwks_url",
    "CLERK_AUDIENCE": "clerk_audience",
    "CLERK_AUTHORIZED_PARTIES": "clerk_authorized_parties",
    "CLERK_USER_PROFILE_URL": "clerk_user_profile_url",
    "CLERK_STREAMLIT_RETURN_URL": "clerk_streamlit_return_url",
}


def load_streamlit_auth_settings(
    secrets: Mapping[str, Any],
) -> AuthSettings:
    """Load app settings from Streamlit secrets, falling back to environment."""
    overrides = {
        field: secrets[key]
        for key, field in _STREAMLIT_AUTH_SETTING_FIELDS.items()
        if key in secrets
    }
    return AuthSettings(**overrides)


def get_oidc_profile(user: object) -> tuple[str | None, str | None]:
    """Return optional display name and email claims from the OIDC user."""
    name = getattr(user, "name", None)
    if not isinstance(name, str) or not name.strip():
        given_name = getattr(user, "given_name", None)
        family_name = getattr(user, "family_name", None)
        name_parts = [
            value.strip()
            for value in (given_name, family_name)
            if isinstance(value, str) and value.strip()
        ]
        name = " ".join(name_parts) or None
    else:
        name = name.strip()

    email = getattr(user, "email", None)
    if not isinstance(email, str) or not email.strip():
        email = None
    else:
        email = email.strip()

    return name, email


def validate_oidc_auth_configuration(auth_config: object) -> None:
    """Fail clearly when Streamlit OIDC secrets are missing or incomplete."""
    if not isinstance(auth_config, Mapping):
        raise StreamlitAuthError(
            "Streamlit OIDC is not configured. Copy "
            ".streamlit/secrets.toml.example to .streamlit/secrets.toml."
        )

    provider = auth_config.get("clerk")
    if not isinstance(provider, Mapping):
        raise StreamlitAuthError(
            "The [auth.clerk] settings are missing from .streamlit/secrets.toml."
        )

    required_provider_values = (
        provider.get("client_id"),
        provider.get("client_secret"),
        provider.get("server_metadata_url"),
    )
    if any(
        not isinstance(value, str)
        or not value.strip()
        or value.startswith("replace-with-")
        for value in required_provider_values
    ):
        raise StreamlitAuthError(
            "Set the Clerk OAuth client ID, client secret, and OIDC discovery "
            "URL in .streamlit/secrets.toml."
        )

    redirect_uri = auth_config.get("redirect_uri")
    cookie_secret = auth_config.get("cookie_secret")
    exposed_tokens = auth_config.get("expose_tokens")
    if (
        not isinstance(redirect_uri, str)
        or not redirect_uri.strip()
        or not isinstance(cookie_secret, str)
        or len(cookie_secret.encode("utf-8")) < 32
        or cookie_secret.startswith("replace-with-")
        or not isinstance(exposed_tokens, (list, tuple))
        or "id" not in exposed_tokens
    ):
        raise StreamlitAuthError(
            "Set the Streamlit redirect URI, a random cookie secret of at least "
            "32 bytes, and expose_tokens = [\"id\"] in .streamlit/secrets.toml."
        )


class ReportSessionState(Protocol):
    def keys(self) -> Iterable[Any]: ...

    def __delitem__(self, key: Any, /) -> None: ...


def get_oidc_id_token(
    user: object,
    *,
    now: float | None = None,
) -> str | None:
    """Return a live server-side OIDC ID token, or None when logged out."""
    if not getattr(user, "is_logged_in", False):
        return None

    expiration = getattr(user, "exp", None)
    if (
        isinstance(expiration, bool)
        or not isinstance(expiration, (int, float))
    ):
        raise StreamlitAuthError(
            "The identity provider did not provide a valid token expiration."
        )
    if expiration <= (time.time() if now is None else now):
        raise StreamlitSessionExpired("The sign-in session has expired.")

    tokens = getattr(user, "tokens", None)
    if not isinstance(tokens, Mapping):
        raise StreamlitAuthError(
            "The OIDC ID token is unavailable; configure expose_tokens = [\"id\"]."
        )

    id_token = tokens.get("id")
    if not isinstance(id_token, str) or not id_token.strip():
        raise StreamlitAuthError(
            "The OIDC ID token is unavailable; configure expose_tokens = [\"id\"]."
        )
    return id_token


def report_api_headers(
    id_token: str | None,
    *,
    accept: str = "text/event-stream",
) -> dict[str, str]:
    """Build headers for the server-side report stream request."""
    headers = {"Accept": accept}
    if id_token is not None:
        headers["Authorization"] = f"Bearer {id_token}"
    return headers


<<<<<<< HEAD
=======
def trigger_daily_report(
    api_base_url: str,
    id_token: str | None,
    report_date: date,
    *,
    on_event: Callable[[dict], None] | None = None,
) -> dict[str, int | str]:
    """Fetch and analyze Gmail for one date, consuming the report SSE stream."""
    completed_event = None
    with requests.get(
        f"{api_base_url.rstrip('/')}/daily-report/stream",
        params={"date": report_date.isoformat()},
        headers=report_api_headers(id_token),
        timeout=(10, 30),
        stream=True,
    ) as response:
        response.raise_for_status()
        for raw_line in response.iter_lines(decode_unicode=True):
            if isinstance(raw_line, bytes):
                line = raw_line.decode("utf-8")
            else:
                line = raw_line
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue

            try:
                event = validate_sse_event(json.loads(line[5:].strip()))
            except json.JSONDecodeError as exc:
                raise ReportStreamError(
                    "The report stream returned invalid event data."
                ) from exc

            if on_event is not None:
                on_event(event)
            if event["type"] == "error":
                raise ReportStreamError(event["message"])
            if event["type"] == "completed":
                completed_event = event

    if completed_event is None:
        raise ReportStreamError("The report stream ended before completion.")

    return {
        "status": completed_event["status"],
        "successful": completed_event["successful"],
        "failed": completed_event["failed"],
    }


>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
def fetch_gmail_authorization_status(
    api_base_url: str,
    id_token: str,
    *,
    timeout: int = 10,
) -> dict[str, object]:
    """Fetch sanitized Gmail authorization status from the authenticated API."""
    response = requests.get(
        f"{api_base_url.rstrip('/')}/gmail/authorization",
        headers=report_api_headers(id_token, accept="application/json"),
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("connected"), bool)
        or not isinstance(payload.get("requires_reconnect"), bool)
        or not isinstance(payload.get("granted_scopes"), list)
        or any(not isinstance(scope, str) for scope in payload["granted_scopes"])
        or not isinstance(payload.get("required_scopes"), list)
        or any(not isinstance(scope, str) for scope in payload["required_scopes"])
    ):
        raise StreamlitAuthError("The API returned an invalid Gmail authorization status.")

    return payload


def build_account_portal_url(
    profile_url: str,
    return_url: str,
    authorized_parties: Iterable[str],
) -> str:
    """Build the Clerk-hosted profile URL using only validated app settings."""
    parsed_profile = urlparse(profile_url)
    parsed_return = urlparse(return_url)
    if (
        parsed_profile.scheme != "https"
        or not parsed_profile.netloc
        or parsed_profile.path.rstrip("/") != "/user"
        or parsed_profile.query
        or parsed_profile.fragment
        or parsed_profile.username is not None
        or parsed_profile.password is not None
        or (
            parsed_return.scheme != "https"
            and not (
                parsed_return.scheme == "http"
                and parsed_return.hostname in {"localhost", "127.0.0.1"}
            )
        )
        or not parsed_return.netloc
        or parsed_return.path not in ("", "/")
        or parsed_return.query
        or parsed_return.fragment
        or parsed_return.username is not None
        or parsed_return.password is not None
        or (
            parsed_return.scheme,
            parsed_return.netloc,
        )
        not in {
            (parsed.scheme, parsed.netloc)
            for party in authorized_parties
            if (parsed := urlparse(party)).scheme and parsed.netloc
        }
    ):
        raise StreamlitAuthError("Clerk Account Portal redirect configuration is invalid.")
    return (
        f"{profile_url}?"
        + urlencode({"redirect_url": return_url})
    )


def validate_streamlit_deployment_security(
    *,
    public_origin: str,
    allowed_origins: object,
    allowed_hosts: object,
    redirect_uri: object,
    cookie_secret: object,
) -> None:
    """Fail production startup unless the UI origin and OIDC cookie are hardened."""
    parsed_origin = urlparse(public_origin)
    if (
        parsed_origin.scheme != "https"
        or not parsed_origin.netloc
        or parsed_origin.path not in ("", "/")
        or parsed_origin.query
        or parsed_origin.fragment
    ):
        raise StreamlitAuthError("The production Streamlit origin must use HTTPS.")
    if (
        not isinstance(allowed_origins, (list, tuple))
        or public_origin.rstrip("/") not in allowed_origins
    ):
        raise StreamlitAuthError(
            "The production Streamlit origin must be in the exact CORS allowlist."
        )
    if (
        not isinstance(allowed_hosts, (list, tuple))
        or parsed_origin.hostname not in allowed_hosts
    ):
        raise StreamlitAuthError(
            "The production Streamlit hostname must be in the host allowlist."
        )
    if redirect_uri != f"{public_origin.rstrip('/')}/oauth2callback":
        raise StreamlitAuthError(
            "The production OIDC redirect URI must match the public callback URL."
        )
    if (
        not isinstance(cookie_secret, str)
        or len(cookie_secret.encode("utf-8")) < 32
        or "replace-with" in cookie_secret.lower()
    ):
        raise StreamlitAuthError(
            "A persistent, high-entropy Streamlit OIDC cookie secret is required."
        )


def disconnect_gmail_account(
    api_base_url: str,
    id_token: str,
    *,
    timeout: int = 10,
) -> bool:
    """Ask the authenticated API to disconnect the caller's Google account."""
    response = requests.delete(
        f"{api_base_url.rstrip('/')}/gmail/authorization",
        headers=report_api_headers(id_token, accept="application/json"),
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(
        payload.get("disconnected"),
        bool,
    ):
        raise StreamlitAuthError("The API returned an invalid disconnect response.")
    return payload["disconnected"]


def clear_report_state(session_state: ReportSessionState) -> None:
    """Remove report data and user-specific UI state before sign-out."""
    for key in list(session_state.keys()):
        if (
            key in {
                "daily_report",
                "report_error",
                "processing_inbox_results",
<<<<<<< HEAD
=======
                "report_refresh_result",
                "run_gmail_refresh",
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
            }
            or isinstance(key, str) and key.startswith("task_done_")
        ):
            del session_state[key]
