import logging
import uuid

from app.logging_config import LOG_FILE, configure_logging


def test_application_logs_are_appended_to_file():
    message = f"file-log-test-{uuid.uuid4()}"
    configure_logging()

    logging.getLogger("test.logging_config").info(message)

    for handler in logging.getLogger().handlers:
        handler.flush()

    assert LOG_FILE.exists()
    assert message in LOG_FILE.read_text(encoding="utf-8")
