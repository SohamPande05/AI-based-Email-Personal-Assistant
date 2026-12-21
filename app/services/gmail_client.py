'''handles Gmail authorization, message retrieval, and conversion of Gmail messages into the app’s Email model'''

import base64
import binascii
import logging
import time
from datetime import date, datetime, timedelta, timezone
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
from pydantic import SecretStr, ValidationError
from app.models.email import Email, GmailMessage
from app.settings import AuthSettings


PROJECT_ROOT = Path(__file__).resolve().parents[2]

CREDENTIALS_FILE = PROJECT_ROOT / "credentials.json"
TOKEN_FILE = PROJECT_ROOT / "token.json"

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly" 
]

logger = logging.getLogger(__name__)
MAX_REQUEST_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 0.5
# Search the Inbox only; exclude messages in spam and trash.
DEFAULT_GMAIL_QUERY = "in:inbox -in:spam -in:trash"
# Messages requested per Gmail API call.
GMAIL_PAGE_SIZE = 5
MAX_GMAIL_SEARCH_RESULTS = 10
MAX_GMAIL_SEARCH_PAGES = 5


class GmailClientError(RuntimeError):
    """Raised when Gmail authorization, retrieval, or message parsing fails."""


def _execute_request(request, action: str) -> dict:
    # Retry only transient network failures and Gmail rate-limit/server errors.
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


def get_gmail_service(
    *,
    access_token: SecretStr | None = None,
    allow_local_oauth: bool = False,
):
    if access_token is not None:
        token = access_token.get_secret_value()
        if not token:
            raise GmailClientError("The Gmail access token is empty.")
        creds = Credentials(token=token, scopes=SCOPES)
    elif allow_local_oauth:
        try:
            settings = AuthSettings()
        except ValidationError as exc:
            raise GmailClientError(
                "Local Gmail OAuth requires valid development settings."
            ) from exc
        if not settings.gmail_local_oauth_enabled:
            raise GmailClientError(
                "Set GMAIL_LOCAL_OAUTH_ENABLED=true for local Gmail OAuth."
            )
        creds = _get_local_gmail_credentials()
    else:
        raise GmailClientError(
            "Gmail authorization is required. Local OAuth is disabled."
        )

    try:
        return build(
            "gmail",
            "v1",
            credentials=creds,
        )
    except (GoogleAuthError, HttpError, HttpLib2Error, OSError, ValueError) as exc:
        raise GmailClientError("Unable to initialize the Gmail API client.") from exc


def _get_local_gmail_credentials():
    """Load or acquire credentials only for explicitly enabled local development."""
    creds = None
    # Reuse a saved authorization when available; refresh it if it has expired.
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

    # Persist refreshed or newly authorized credentials for the next run.
    try:
        TOKEN_FILE.write_text(
            creds.to_json(),
            encoding="utf-8",
        )
    except OSError as exc:
        raise GmailClientError(
            "Gmail authorization succeeded, but the token could not be saved."
        ) from exc
    return creds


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

    # Prefer readable plain text when the message contains it.
    if mime_type == "text/plain" and body_data:
        return decode_body(body_data)

    # Multipart messages may nest the text body in child parts.
    parts = payload.get("parts", [])
    if not isinstance(parts, list):
        raise ValueError("Gmail message parts must be an array.")

    for part in parts:
        text = extract_body(part)

        if text:
            return text

    # Fall back to stripped text when the message is HTML-only.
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


def _email_from_message(message: dict, index: int) -> Email:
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

        # Gmail internalDate is milliseconds since epoch; store it as UTC.
        timestamp_ms = int(message["internalDate"])
        received_at = datetime.fromtimestamp(
            timestamp_ms / 1000,
            tz=timezone.utc,
        )

        return Email(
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


def fetch_emails(
    query: str = DEFAULT_GMAIL_QUERY,
    max_results: int | None = None,
    received_on: date | None = None,
    *,
    access_token: SecretStr | None = None,
    allow_local_oauth: bool = False,
) -> list[Email]:
    if max_results is not None and (
        isinstance(max_results, bool)
        or not isinstance(max_results, int)
        or max_results < 1
    ):
        raise ValueError("max_results must be a positive integer.")

    if access_token is not None:
        service = get_gmail_service(access_token=access_token)
    elif allow_local_oauth:
        service = get_gmail_service(allow_local_oauth=True)
    else:
        service = get_gmail_service()
    emails = []
    # Gmail returns a continuation token when more results are available.
    page_token = None
    message_index = 0
    search_query = query
    if received_on is not None:
        # Search broadly around the UTC day, then filter exact timestamps below.
        search_start = received_on - timedelta(days=1)
        search_end = received_on + timedelta(days=2)
        search_query = (
            f"{query} after:{search_start:%Y/%m/%d} "
            f"before:{search_end:%Y/%m/%d}"
        )

    while max_results is None or len(emails) < max_results:
        remaining = (
            max_results - len(emails)
            if max_results is not None
            else None
        )
        list_params = {
            "userId": "me",
            "q": search_query,
            # Date searches fetch full pages because some results may be filtered out.
            "maxResults": (
                GMAIL_PAGE_SIZE
                if received_on is not None or remaining is None
                else min(GMAIL_PAGE_SIZE, remaining)
            ),
        }
        if page_token is not None:
            # Continue from Gmail's previous page until enough matches are found.
            list_params["pageToken"] = page_token

        response = _execute_request(
            service.users().messages().list(**list_params),
            "list messages",
        )
        page_refs = response.get("messages", [])
        if not isinstance(page_refs, list):
            raise GmailClientError("Gmail returned an invalid list of messages.")
        for message_ref in page_refs:
            if (
                not isinstance(message_ref, dict)
                or not isinstance(message_ref.get("id"), str)
                or not message_ref["id"]
            ):
                raise GmailClientError(
                    f"Gmail returned an invalid message reference at index {message_index}."
                )

            message = _execute_request(
                service.users()
                .messages()
                .get(
                    userId="me",
                    id=message_ref["id"],
                    format="full",
                ),
                "retrieve message",
            )
            email = _email_from_message(message, message_index)
            message_index += 1

            if (
                received_on is None
                or email.received_at.astimezone(timezone.utc).date() == received_on
            ):
                emails.append(email)
                if max_results is not None and len(emails) == max_results:
                    break

        # Stop at an explicit limit or when Gmail has no further page.
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return emails


def _gmail_message_from_api(
    message: dict,
    index: int,
    *,
    include_body: bool,
) -> GmailMessage:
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
        snippet = message.get("snippet")
        if not isinstance(snippet, str):
            raise ValueError("Gmail message is missing its snippet.")

        body = extract_body(payload) if include_body else None
        return GmailMessage(
            id=message_id,
            sender=decode_header_value(headers.get("from", "")),
            subject=decode_header_value(headers.get("subject", "")),
            received_at=received_at,
            snippet=snippet,
            body=body,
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


def search_messages(
    query: str,
    *,
    after_date: date | None = None,
    before_date: date | None = None,
    max_results: int = 5,
    include_body: bool = False,
    access_token: SecretStr | None = None,
    allow_local_oauth: bool = False,
) -> tuple[list[GmailMessage], bool]:
    """Search the inbox and return bounded metadata, fetching bodies on request."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must not be empty.")
    if isinstance(max_results, bool) or not isinstance(max_results, int):
        raise ValueError("max_results must be an integer.")
    if not 1 <= max_results <= MAX_GMAIL_SEARCH_RESULTS:
        raise ValueError(
            f"max_results must be between 1 and {MAX_GMAIL_SEARCH_RESULTS}."
        )
    if not isinstance(include_body, bool):
        raise ValueError("include_body must be a boolean.")
    if (
        after_date is not None
        and before_date is not None
        and after_date > before_date
    ):
        raise ValueError("after_date must be on or before before_date.")
    if before_date == date.max:
        raise ValueError("before_date is outside the supported search range.")

    search_query = f"{DEFAULT_GMAIL_QUERY} {query.strip()}"
    if after_date is not None:
        search_query += f" after:{after_date:%Y/%m/%d}"
    if before_date is not None:
        inclusive_end = before_date + timedelta(days=1)
        search_query += f" before:{inclusive_end:%Y/%m/%d}"

    if access_token is not None:
        service = get_gmail_service(access_token=access_token)
    elif allow_local_oauth:
        service = get_gmail_service(allow_local_oauth=True)
    else:
        service = get_gmail_service()

    messages = []
    page_token = None
    has_more = False
    message_index = 0
    for _ in range(MAX_GMAIL_SEARCH_PAGES):
        remaining = max_results - len(messages)
        if remaining <= 0:
            has_more = True
            break

        list_params = {
            "userId": "me",
            "q": search_query,
            "maxResults": min(GMAIL_PAGE_SIZE, remaining),
        }
        if page_token is not None:
            list_params["pageToken"] = page_token

        response = _execute_request(
            service.users().messages().list(**list_params),
            "search messages",
        )
        page_refs = response.get("messages", [])
        if not isinstance(page_refs, list):
            raise GmailClientError("Gmail returned an invalid list of messages.")

        for message_ref in page_refs:
            if (
                not isinstance(message_ref, dict)
                or not isinstance(message_ref.get("id"), str)
                or not message_ref["id"]
            ):
                raise GmailClientError(
                    "Gmail returned an invalid message reference."
                )

            get_params = {
                "userId": "me",
                "id": message_ref["id"],
                "format": "full" if include_body else "metadata",
            }
            if not include_body:
                get_params["metadataHeaders"] = ["From", "Subject"]
            message = _execute_request(
                service.users().messages().get(**get_params),
                "retrieve message",
            )
            messages.append(
                _gmail_message_from_api(
                    message,
                    message_index,
                    include_body=include_body,
                )
            )
            message_index += 1
            if len(messages) == max_results:
                break

        page_token = response.get("nextPageToken")
        if page_token is not None and (
            not isinstance(page_token, str) or not page_token
        ):
            raise GmailClientError("Gmail returned an invalid page token.")
        if not page_token:
            break
        if len(messages) >= max_results:
            has_more = True
            break
    else:
        has_more = bool(page_token)

    return messages, has_more
        