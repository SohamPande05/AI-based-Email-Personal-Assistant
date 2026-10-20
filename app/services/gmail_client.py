import base64
import binascii
import logging
import time
from datetime import datetime, timezone
from email.header import decode_header, make_header
from pathlib import Path

from bs4 import BeautifulSoup
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error
from pydantic import ValidationError
from app.models.email import Email


PROJECT_ROOT = Path(__file__).resolve().parents[2]

CREDENTIALS_FILE = PROJECT_ROOT / "credentials.json"
TOKEN_FILE = PROJECT_ROOT / "token.json"

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly"
]

logger = logging.getLogger(__name__)
MAX_REQUEST_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 0.5


class GmailClientError(RuntimeError):
    """Raised when Gmail authorization, retrieval, or message parsing fails."""


def _execute_request(request, action: str) -> dict:
    response = None
    for attempt in range(1, MAX_REQUEST_ATTEMPTS + 1):
        try:
            response = request.execute()
        except HttpError as exc:
            status = getattr(exc.resp, "status", None)
            is_transient = status == 429 or (
                isinstance(status, int) and status >= 500
            )
            if is_transient and attempt < MAX_REQUEST_ATTEMPTS:
                logger.warning(
                    "gmail_request_retry action=%s status=%s attempt=%d/%d",
                    action,
                    status,
                    attempt,
                    MAX_REQUEST_ATTEMPTS,
                )
                time.sleep(RETRY_BACKOFF_SECONDS * 2 ** (attempt - 1))
                continue
            raise GmailClientError(f"Unable to {action} from Gmail.") from exc
        except (HttpLib2Error, OSError) as exc:
            if attempt < MAX_REQUEST_ATTEMPTS:
                logger.warning(
                    "gmail_request_retry action=%s error=%s attempt=%d/%d",
                    action,
                    type(exc).__name__,
                    attempt,
                    MAX_REQUEST_ATTEMPTS,
                )
                time.sleep(RETRY_BACKOFF_SECONDS * 2 ** (attempt - 1))
                continue
            raise GmailClientError(f"Unable to {action} from Gmail.") from exc
        except GoogleAuthError as exc:
            raise GmailClientError(f"Unable to {action} from Gmail.") from exc
        break

    if not isinstance(response, dict):
        raise GmailClientError(f"Gmail returned an invalid response while trying to {action}.")

    return response


def get_gmail_service():
    creds = None

    if TOKEN_FILE.exists():
        try:
            creds = Credentials.from_authorized_user_file(
                str(TOKEN_FILE),
                SCOPES,
            )
        except (OSError, ValueError) as exc:
            raise GmailClientError(
                "Unable to read the saved Gmail token. Reauthorize Gmail."
            ) from exc

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except (GoogleAuthError, OSError) as exc:
            raise GmailClientError(
                "Unable to refresh Gmail authorization. Reauthorize Gmail."
            ) from exc

    if not creds or not creds.valid:
        if not CREDENTIALS_FILE.exists():
            raise GmailClientError(
                "Gmail OAuth credentials were not found. Add credentials.json "
                "to the project root and authorize Gmail."
            )

        try:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(CREDENTIALS_FILE),
                SCOPES,
            )
            creds = flow.run_local_server(port=0)
        except (GoogleAuthError, OSError, ValueError) as exc:
            raise GmailClientError(
                "Gmail authorization failed. Verify credentials.json and "
                "complete the browser sign-in."
            ) from exc

    try:
        TOKEN_FILE.write_text(
            creds.to_json(),
            encoding="utf-8",
        )
    except OSError as exc:
        raise GmailClientError(
            "Gmail authorization succeeded, but the token could not be saved."
        ) from exc

    try:
        return build(
            "gmail",
            "v1",
            credentials=creds,
        )
    except (GoogleAuthError, HttpError, HttpLib2Error, OSError, ValueError) as exc:
        raise GmailClientError("Unable to initialize the Gmail API client.") from exc


def decode_header_value(value: str) -> str:
    if not value:
        return ""

    return str(make_header(decode_header(value)))


def decode_body(data: str) -> str:
    decoded = base64.urlsafe_b64decode(data + "===")

    return decoded.decode(
        "utf-8",
        errors="replace",
    )


def extract_body(payload: dict) -> str:
    if not isinstance(payload, dict):
        raise ValueError("Gmail message payload must be an object.")

    mime_type = payload.get("mimeType", "")

    body = payload.get("body", {})
    if not isinstance(body, dict):
        raise ValueError("Gmail message body must be an object.")
    body_data = body.get("data")

    # Plain text email
    if mime_type == "text/plain" and body_data:
        return decode_body(body_data)

    # Multipart email
    parts = payload.get("parts", [])
    if not isinstance(parts, list):
        raise ValueError("Gmail message parts must be an array.")

    for part in parts:
        text = extract_body(part)

        if text:
            return text

    # HTML email
    if mime_type == "text/html" and body_data:
        html = decode_body(body_data)

        return BeautifulSoup(
            html,
            "html.parser",
        ).get_text(
            separator=" ",
            strip=True,
        )

    return ""


def fetch_emails(
    query: str = "in:anywhere",
    max_results: int = 4,
) -> list[Email]:

    service = get_gmail_service()

    response = _execute_request(
        service.users()
        .messages()
        .list(
            userId="me",
            q=query,
            maxResults=max_results,
        ),
        "list messages",
    )

    message_refs = response.get("messages", [])
    if not isinstance(message_refs, list):
        raise GmailClientError("Gmail returned an invalid list of messages.")

    emails = []

    for index, message_ref in enumerate(message_refs):
        if (
            not isinstance(message_ref, dict)
            or not isinstance(message_ref.get("id"), str)
            or not message_ref["id"]
        ):
            raise GmailClientError(
                f"Gmail returned an invalid message reference at index {index}."
            )

        message = _execute_request(
            service.users()
            .messages()
            .get(
                userId="me",
                id=message_ref["id"],
                format="full",
            ),
            f"retrieve message {message_ref['id']!r}",
        )

        try:
            message_id = message.get("id")
            if not isinstance(message_id, str) or not message_id:
                raise ValueError("Gmail message is missing its ID.")

            payload = message.get("payload", {})
            if not isinstance(payload, dict):
                raise ValueError("Gmail message payload must be an object.")

            raw_headers = payload.get("headers", [])
            if not isinstance(raw_headers, list):
                raise ValueError("Gmail message headers must be an array.")

            headers = {}
            for header in raw_headers:
                if not isinstance(header, dict):
                    raise ValueError("Gmail message header must be an object.")
                name = header.get("name")
                value = header.get("value")
                if not isinstance(name, str) or not isinstance(value, str):
                    raise ValueError("Gmail message header is missing its name or value.")
                headers[name.lower()] = value

            timestamp_ms = int(message["internalDate"])
            received_at = datetime.fromtimestamp(
                timestamp_ms / 1000,
                tz=timezone.utc,
            )

            email = Email(
                id=message_id,
                sender=decode_header_value(headers.get("from", "")),
                subject=decode_header_value(headers.get("subject", "")),
                received_at=received_at,
                body=extract_body(payload),
            )
        except (
            binascii.Error,
            KeyError,
            LookupError,
            OverflowError,
            OSError,
            TypeError,
            UnicodeError,
            ValueError,
            ValidationError,
        ) as exc:
            raise GmailClientError(
                f"Gmail returned an invalid message at index {index}."
            ) from exc

        emails.append(email)

    return emails
        