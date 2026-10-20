'''This service will read the JSON file and convert each email into a validated Pydantic Email object.'''

import json
from pathlib import Path
from pydantic import ValidationError
from app.models.email import Email
from app.services.gmail_client import fetch_emails


class EmailLoadError(ValueError):
    """Raised when email data cannot be read or validated."""


def load_emails(file_path: str = "data/sample_emails.json") -> list[Email]:

    path = Path(file_path)

    try:
        with path.open("r", encoding="utf-8") as file:
            raw_emails = json.load(file)


    except OSError as exc:
        reason = exc.strerror or "file access failed"
        raise EmailLoadError(
            f"Unable to read email data file '{path.name}': {reason}."
        ) from exc
    except json.JSONDecodeError as exc:
        raise EmailLoadError(
            f"Email data file '{path.name}' contains invalid JSON "
            f"at line {exc.lineno}, column {exc.colno}."
        ) from exc
    except UnicodeDecodeError as exc:
        raise EmailLoadError(
            f"Email data file '{path.name}' is not valid UTF-8."
        ) from exc

    if not isinstance(raw_emails, list):
        raise EmailLoadError(
            f"Email data file '{path.name}' must contain a JSON array."
        )

    emails = []
    for index, item in enumerate(raw_emails):
        try:
            emails.append(Email.model_validate(item))
        except ValidationError as exc:
            raise EmailLoadError(
                f"Invalid email record at index {index} in '{path.name}'."
            ) from exc

    return emails
