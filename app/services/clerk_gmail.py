"""Server-side lifecycle operations for Clerk-managed Google accounts."""

from dataclasses import dataclass
import re
from urllib.parse import quote

import httpx
from pydantic import SecretStr


CLERK_API_BASE_URL = "https://api.clerk.com/v1"
GOOGLE_PROVIDER = "google"
GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
REQUEST_TIMEOUT_SECONDS = 5.0
CLERK_USER_ID_PATTERN = re.compile(r"user_[A-Za-z0-9]+")
CLERK_EXTERNAL_ACCOUNT_ID_PATTERN = re.compile(r"eac_[A-Za-z0-9]+")


class ClerkGoogleAccountError(RuntimeError):
    """Raised when a Clerk-managed Google account operation fails."""


class GoogleAccountNotConnected(ClerkGoogleAccountError):
    """Raised when the user has not linked a Google account in Clerk."""


class GoogleAuthorizationRevoked(GoogleAccountNotConnected):
    """Raised when the linked Google grant can no longer be refreshed."""


class GmailScopeNotGranted(ClerkGoogleAccountError):
    """Raised when the linked Google account lacks Gmail read permission."""

    def __init__(self, scopes: tuple[str, ...]):
        super().__init__("The connected Google account lacks Gmail read access.")
        self.scopes = scopes


class ClerkGoogleAccountUnavailable(ClerkGoogleAccountError):
    """Raised when Clerk cannot serve the account operation."""


class ClerkGoogleAccountConfigurationError(ClerkGoogleAccountError):
    """Raised when the Clerk backend configuration is rejected."""


@dataclass(frozen=True)
class GoogleOAuthCredential:
    """Transient server-side Google credential returned by Clerk."""

    access_token: SecretStr
    external_account_id: str
    scopes: tuple[str, ...]


class ClerkGoogleAccountClient:
    """Retrieve fresh Google credentials and disconnect linked accounts."""

    def __init__(
        self,
        secret_key: SecretStr,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._secret_key = secret_key
        self._transport = transport

    async def _request(
        self,
        method: str,
        path: str,
    ) -> httpx.Response:
        try:
            async with httpx.AsyncClient(
                base_url=CLERK_API_BASE_URL,
                headers={
                    "Authorization": (
                        f"Bearer {self._secret_key.get_secret_value()}"
                    ),
                    "Accept": "application/json",
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
                transport=self._transport,
            ) as client:
                response = await client.request(method, path)
        except httpx.TransportError:
            raise ClerkGoogleAccountUnavailable from None

        if response.status_code == 404:
            raise GoogleAccountNotConnected
        if (
            response.status_code in (400, 410)
            and method == "GET"
            and "/oauth_access_tokens/" in path
        ):
            raise GoogleAuthorizationRevoked
        if response.status_code in (401, 403):
            raise ClerkGoogleAccountConfigurationError
        if response.status_code == 429 or response.status_code >= 500:
            raise ClerkGoogleAccountUnavailable
        if not response.is_success:
            raise ClerkGoogleAccountError(
                "Clerk rejected the Google account operation."
            )
        return response

    async def get_google_credential(
        self,
        user_id: str,
        *,
        require_gmail_scope: bool = True,
    ) -> GoogleOAuthCredential:
        if (
            not isinstance(user_id, str)
            or CLERK_USER_ID_PATTERN.fullmatch(user_id) is None
        ):
            raise ValueError("A verified Clerk user ID is required.")

        response = await self._request(
            "GET",
            f"/users/{quote(user_id, safe='')}/oauth_access_tokens/{GOOGLE_PROVIDER}",
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ClerkGoogleAccountError(
                "Clerk returned an invalid Google authorization response."
            ) from exc

        if isinstance(payload, dict):
            payload = payload.get("data")
        if not isinstance(payload, list) or not payload:
            raise GoogleAccountNotConnected

        credentials = [
            self._credential_from_item(item)
            for item in payload
        ]
        if len(credentials) != 1:
            raise ClerkGoogleAccountError(
                "Select a single Google account in the Clerk profile before continuing."
            )

        credential = credentials[0]
        if (
            require_gmail_scope
            and GMAIL_READONLY_SCOPE not in credential.scopes
        ):
            raise GmailScopeNotGranted(credential.scopes)
        return credential

    async def disconnect_google_account(self, user_id: str) -> bool:
        try:
            credential = await self.get_google_credential(
                user_id,
                require_gmail_scope=False,
            )
        except GoogleAccountNotConnected:
            return False

        external_account_id = quote(
            credential.external_account_id,
            safe="",
        )
        try:
            await self._request(
                "DELETE",
                (
                    f"/users/{quote(user_id, safe='')}/external_accounts/"
                    f"{external_account_id}"
                ),
            )
        except GoogleAccountNotConnected:
            return False
        return True

    @staticmethod
    def _credential_from_item(item: object) -> GoogleOAuthCredential:
        if not isinstance(item, dict):
            raise ClerkGoogleAccountError(
                "Clerk returned an invalid Google authorization response."
            )

        token = item.get("token")
        external_account_id = item.get("external_account_id")
        scopes = item.get("scopes", [])
        provider = item.get("provider")
        if (
            not isinstance(token, str)
            or not token
            or not isinstance(external_account_id, str)
            or CLERK_EXTERNAL_ACCOUNT_ID_PATTERN.fullmatch(
                external_account_id
            ) is None
            or not isinstance(scopes, list)
            or any(not isinstance(scope, str) for scope in scopes)
            or provider not in (GOOGLE_PROVIDER, "oauth_google")
        ):
            raise ClerkGoogleAccountError(
                "Clerk returned an invalid Google authorization response."
            )

        return GoogleOAuthCredential(
            access_token=SecretStr(token),
            external_account_id=external_account_id,
            scopes=tuple(scopes),
        )
