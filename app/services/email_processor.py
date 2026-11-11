import os
from datetime import date

from pydantic import SecretStr

from app.models.email import Email
from app.services.gmail_client import DEFAULT_MAX_RESULTS, fetch_emails


class EmailLoadError(ValueError):
    """Raised when Gmail retrieval configuration is invalid."""


def load_emails(
    selected_date: date | None = None,
    *,
    access_token: SecretStr | None = None,
    allow_local_oauth: bool = False,
) -> list[Email]:
    raw_max_results = os.getenv(
        "GMAIL_MAX_RESULTS",
        str(DEFAULT_MAX_RESULTS),
    )
    try:
        max_results = int(raw_max_results)
    except ValueError as exc:
        raise EmailLoadError(
            "GMAIL_MAX_RESULTS must be a positive integer."
        ) from exc
    if max_results < 1:
        raise EmailLoadError("GMAIL_MAX_RESULTS must be a positive integer.")

    return fetch_emails(
        max_results=max_results,
        received_on=selected_date,
        access_token=access_token,
        allow_local_oauth=allow_local_oauth,
    )
