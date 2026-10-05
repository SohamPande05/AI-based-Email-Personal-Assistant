'''This service will read the JSON file and convert each email into a validated Pydantic Email object.'''

import json
from pathlib import Path
from app.models.email import Email


def load_emails(file_path: str = "data/sample_emails.json") -> list[Email]:
    path = Path(file_path)

    with path.open("r", encoding="utf-8") as file:
        raw_emails = json.load(file)

    return [Email.model_validate(item) for item in raw_emails]

