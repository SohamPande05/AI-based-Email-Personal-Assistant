from datetime import date

from pydantic import SecretStr

from app.models.email import Email
from app.services.gmail_client import fetch_emails


class EmailLoadError(ValueError):
    """Raised when loading source emails fails."""


def load_emails(
    selected_date: date | None = None,
    *,
    access_token: SecretStr | None = None,
    allow_local_oauth: bool = False,
) -> list[Email]:
    return fetch_emails(
        received_on=selected_date,
        access_token=access_token,
        allow_local_oauth=allow_local_oauth,
    )
