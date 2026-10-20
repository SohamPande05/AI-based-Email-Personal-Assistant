import json

import pytest
from pydantic import ValidationError

from app.services.email_processor import EmailLoadError, load_emails


def test_load_emails_missing_file_reports_read_error(tmp_path):
    path = tmp_path / "missing.json"

    with pytest.raises(EmailLoadError, match="Unable to read email data file"):
        load_emails(str(path))


def test_load_emails_invalid_json_reports_location(tmp_path):
    path = tmp_path / "emails.json"
    path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(EmailLoadError, match="line 1, column 2") as exc_info:
        load_emails(str(path))

    assert isinstance(exc_info.value.__cause__, json.JSONDecodeError)


def test_load_emails_requires_json_array(tmp_path):
    path = tmp_path / "emails.json"
    path.write_text('{"id": "email-1"}', encoding="utf-8")

    with pytest.raises(EmailLoadError, match="must contain a JSON array"):
        load_emails(str(path))


def test_load_emails_reports_invalid_record_index(tmp_path):
    path = tmp_path / "emails.json"
    path.write_text('[{"id": "email-1"}]', encoding="utf-8")

    with pytest.raises(EmailLoadError, match="record at index 0") as exc_info:
        load_emails(str(path))

    assert isinstance(exc_info.value.__cause__, ValidationError)


def test_load_emails_reports_invalid_utf8(tmp_path):
    path = tmp_path / "emails.json"
    path.write_bytes(b"\xff")

    with pytest.raises(EmailLoadError, match="not valid UTF-8"):
        load_emails(str(path))
