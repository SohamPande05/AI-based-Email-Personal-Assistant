"""Tests for Clerk token verification and trusted identity extraction."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jwt import PyJWKClientConnectionError

from app.authentication import create_verified_subject_dependency
from app.settings import AuthSettings


_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PUBLIC_KEY = _PRIVATE_KEY.public_key()
_OTHER_PRIVATE_KEY = rsa.generate_private_key(
    public_exponent=65537,
    key_size=2048,
)


class StubJwksClient:
    def __init__(self, key: Any = _PUBLIC_KEY, error: Exception | None = None):
        self._key = key
        self._error = error
        self.last_token: str | None = None

    def get_signing_key_from_jwt(self, token: str) -> Any:
        self.last_token = token
        if self._error is not None:
            raise self._error
        return SimpleNamespace(key=self._key)


def make_settings() -> AuthSettings:
    return AuthSettings.model_validate(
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


def make_claims(**overrides: Any) -> dict[str, Any]:
    claims: dict[str, Any] = {
        "iss": "https://clerk.example.test",
        "sub": "user_123",
        "aud": "email-assistant-api",
        "azp": "https://app.example.test",
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    claims.update(overrides)
    return claims


def encode_token(
    claims: dict[str, Any],
    signing_key: Any = _PRIVATE_KEY,
) -> str:
    return jwt.encode(claims, signing_key, algorithm="RS256")


def make_test_client(
    jwks_client: StubJwksClient | None = None,
) -> tuple[TestClient, Callable[..., Any]]:
    dependency = create_verified_subject_dependency(
        make_settings(),
        jwks_client or StubJwksClient(),
    )
    test_app = FastAPI()

    @test_app.get("/whoami")
    async def whoami(subject: str = Depends(dependency)) -> dict[str, str]:
        return {"subject": subject}

    return TestClient(test_app), dependency


def test_valid_token_returns_only_verified_subject():
    client, _ = make_test_client()
    token = encode_token(make_claims())

    response = client.get(
        "/whoami",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json() == {"subject": "user_123"}


def test_oidc_token_without_azp_is_accepted_for_single_audience():
    client, _ = make_test_client()
    claims = make_claims()
    del claims["azp"]

    response = client.get(
        "/whoami",
        headers={"Authorization": f"Bearer {encode_token(claims)}"},
    )

    assert response.status_code == 200
    assert response.json() == {"subject": "user_123"}


def test_oidc_client_id_azp_is_accepted():
    client, _ = make_test_client()
    token = encode_token(make_claims(azp="email-assistant-api"))

    response = client.get(
        "/whoami",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json() == {"subject": "user_123"}


def test_token_with_small_future_issued_at_clock_skew_is_accepted():
    client, _ = make_test_client()
    claims = make_claims(iat=datetime.now(timezone.utc) + timedelta(seconds=10))

    response = client.get(
        "/whoami",
        headers={"Authorization": f"Bearer {encode_token(claims)}"},
    )

    assert response.status_code == 200
    assert response.json() == {"subject": "user_123"}


@pytest.mark.parametrize(
    "claims",
    [
        make_claims(iss="https://attacker.example.test"),
        make_claims(exp=datetime.now(timezone.utc) - timedelta(minutes=1)),
        make_claims(aud="different-api"),
        make_claims(iat=datetime.now(timezone.utc) + timedelta(minutes=1)),
        make_claims(azp="https://attacker.example.test"),
        make_claims(azp=None),
        make_claims(sub=""),
        make_claims(sub=" user_123 "),
        {key: value for key, value in make_claims().items() if key != "sub"},
        {key: value for key, value in make_claims().items() if key != "exp"},
        {key: value for key, value in make_claims().items() if key != "aud"},
    ],
)
def test_invalid_or_incomplete_claims_are_rejected(
    claims: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
):
    client, _ = make_test_client()

    response = client.get(
        "/whoami",
        headers={"Authorization": f"Bearer {encode_token(claims)}"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert "rejected" in caplog.text
    assert encode_token(claims) not in caplog.text


def test_invalid_signature_is_rejected():
    client, _ = make_test_client()
    token = encode_token(make_claims(), _OTHER_PRIVATE_KEY)

    response = client.get(
        "/whoami",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("headers", "path"),
    [
        ({}, "/whoami"),
        ({"Authorization": "Basic not-a-bearer-token"}, "/whoami"),
        (
            {
                "Authorization": f"Bearer {encode_token(make_claims())}",
                "X-User-Id": "attacker",
                "X-User": "attacker",
            },
            "/whoami?subject=attacker&user_id=attacker",
        ),
    ],
)
def test_client_supplied_identity_cannot_replace_verified_subject(
    headers: dict[str, str],
    path: str,
):
    client, _ = make_test_client()

    response = client.get(path, headers=headers)

    if "Authorization" not in headers or headers["Authorization"].startswith("Basic"):
        assert response.status_code == 401
    else:
        assert response.status_code == 200
        assert response.json() == {"subject": "user_123"}


def test_jwks_connection_failure_returns_service_unavailable():
    client, _ = make_test_client(
        StubJwksClient(error=PyJWKClientConnectionError("upstream unavailable"))
    )
    token = encode_token(make_claims())

    response = client.get(
        "/whoami",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Identity provider is temporarily unavailable."
    }


def test_dependency_cannot_be_created_in_development_mode():
    with pytest.raises(ValueError, match="requires AUTH_MODE=clerk"):
        create_verified_subject_dependency(
            AuthSettings.model_validate({}),
            StubJwksClient(),
        )
