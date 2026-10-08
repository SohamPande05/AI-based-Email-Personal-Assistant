import base64
from datetime import datetime, timezone
from email.header import decode_header, make_header
from pathlib import Path
from bs4 import BeautifulSoup
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from app.models.email import Email


PROJECT_ROOT = Path(__file__).resolve().parents[2]

CREDENTIALS_FILE = PROJECT_ROOT / "credentials.json"
TOKEN_FILE = PROJECT_ROOT / "token.json"

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly"
]


def get_gmail_service():
    creds = None

    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(
            str(TOKEN_FILE),
            SCOPES,
        )

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())

    if not creds or not creds.valid:
        if not CREDENTIALS_FILE.exists():
            raise FileNotFoundError(
                "credentials.json was not found in the project root."
            )

        flow = InstalledAppFlow.from_client_secrets_file(
            str(CREDENTIALS_FILE),
            SCOPES,
        )

        creds = flow.run_local_server(port=0)

    TOKEN_FILE.write_text(
        creds.to_json(),
        encoding="utf-8",
    )

    return build(
        "gmail",
        "v1",
        credentials=creds,
    )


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
    mime_type = payload.get("mimeType", "")

    body_data = payload.get(
        "body",
        {}
    ).get("data")

    # Plain text email
    if mime_type == "text/plain" and body_data:
        return decode_body(body_data)

    # Multipart email
    for part in payload.get("parts", []):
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
    max_results: int = 2,
) -> list[Email]:

    service = get_gmail_service()

    response = (
        service.users()
        .messages()
        .list(
            userId="me",
            q=query,
            maxResults=max_results,
        )
        .execute()
    )

    emails = []

    for message_ref in response.get("messages", []):
        
        message = (
            service.users()
            .messages()
            .get(
                userId="me",
                id=message_ref["id"],
                format="full",
            )
            .execute()
        )

        payload = message.get(
            "payload",
            {}
        )

        headers = {
            item["name"].lower(): item["value"]
            for item in payload.get("headers", [])
        }

        timestamp_ms = int(
            message.get(
                "internalDate",
                "0",
            )
        )

        received_at = datetime.fromtimestamp(
            timestamp_ms / 1000,
            tz=timezone.utc,
        )

        email = Email(
            id=message["id"],
            sender=decode_header_value(
                headers.get("from", "")
            ),
            subject=decode_header_value(
                headers.get("subject", "")
            ),
            received_at=received_at,
            body=extract_body(payload),
        )

        emails.append(email)

    return emails




        