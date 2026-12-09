"""Clerk bearer-token verification and trusted subject dependency."""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Protocol

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWKClientError

from app.settings import AuthSettings


bearer_scheme = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)
JWT_CLOCK_SKEW_SECONDS = 30


class SigningKeyProvider(Protocol):
    def get_signing_key_from_jwt(self, token: str) -> Any: ...


class InvalidBearerToken(Exception):
    """Raised when a bearer token cannot be authenticated."""


class IdentityProviderUnavailable(Exception):
    """Raised when Clerk signing keys cannot be retrieved."""


class ClerkTokenVerifier:
    """Verify Clerk session JWTs and return their signed subject claim."""

    def __init__(
        self,
        settings: AuthSettings,
        jwks_client: SigningKeyProvider | None = None,
    ) -> None:
        if settings.auth_mode != "clerk":
            raise ValueError("ClerkTokenVerifier requires AUTH_MODE=clerk.")

        self._settings = settings
        self._jwks_client = jwks_client or PyJWKClient(
            str(settings.clerk_jwks_url),
            timeout=5,
        )

    def verify(self, token: str) -> str:
        try:
            signing_key = self._jwks_client.get_signing_key_from_jwt(token)
        except PyJWKClientConnectionError as exc:
            raise IdentityProviderUnavailable from exc
        except (PyJWKClientError, jwt.PyJWTError) as exc:
            logger.warning(
                "Clerk signing-key lookup rejected bearer token; error_type=%s.",
                type(exc).__name__,
            )
            raise InvalidBearerToken from exc

        try:
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                issuer=str(self._settings.clerk_issuer).rstrip("/"),
                audience=self._settings.clerk_audience,
                leeway=JWT_CLOCK_SKEW_SECONDS,
                options={
                    "require": ["aud", "exp", "iss", "sub"],
                },
            )
        except jwt.PyJWTError as exc:
            logger.warning(
                "Clerk JWT validation rejected bearer token; error_type=%s.",
                type(exc).__name__,
            )
            raise InvalidBearerToken from exc

        subject = claims.get("sub")
        if (
            not isinstance(subject, str)
            or not subject
            or subject != subject.strip()
        ):
            logger.warning("Clerk JWT validation rejected invalid subject claim.")
            raise InvalidBearerToken

        authorized_party = claims.get("azp")
        allowed_parties = {
            str(party).rstrip("/")
            for party in self._settings.clerk_authorized_parties
        }
        if "azp" in claims:
            if (
                not isinstance(authorized_party, str)
                or (
                    authorized_party.rstrip("/") not in allowed_parties
                    and authorized_party != self._settings.clerk_audience
                )
            ):
                logger.warning(
                    "Clerk JWT validation rejected authorized-party claim."
                )
                raise InvalidBearerToken
        elif isinstance(claims["aud"], list) and len(claims["aud"]) > 1:
            logger.warning(
                "Clerk JWT validation rejected ambiguous audience without "
                "authorized-party claim."
            )
            raise InvalidBearerToken

        return subject


def _authenticate_credentials(
    credentials: HTTPAuthorizationCredentials | None,
    verifier: ClerkTokenVerifier,
) -> str:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer authentication is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        return verifier.verify(credentials.credentials)
    except InvalidBearerToken as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except IdentityProviderUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Identity provider is temporarily unavailable.",
        ) from exc


async def get_report_subject(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> str | None:
    """Require a verified Clerk subject in Clerk mode; allow local development."""
    settings: AuthSettings | None = getattr(
        request.app.state,
        "auth_settings",
        None,
    )
    if settings is None:
        settings = AuthSettings()

    if settings.auth_mode == "development":
        return None

    verifier: ClerkTokenVerifier | None = getattr(
        request.app.state,
        "clerk_token_verifier",
        None,
    )
    if verifier is None:
        verifier = ClerkTokenVerifier(settings)
        request.app.state.clerk_token_verifier = verifier

    return _authenticate_credentials(credentials, verifier)


def create_verified_subject_dependency(
    settings: AuthSettings,
    jwks_client: SigningKeyProvider | None = None,
) -> Callable[..., Awaitable[str]]:
    """Create a FastAPI dependency that returns only a verified Clerk subject."""
    verifier = ClerkTokenVerifier(settings, jwks_client)

    async def get_verified_subject(
        credentials: Annotated[
            HTTPAuthorizationCredentials | None,
            Depends(bearer_scheme),
        ],
    ) -> str:
        return _authenticate_credentials(credentials, verifier)

    return get_verified_subject
