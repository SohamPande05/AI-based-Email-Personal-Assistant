import logging
import uuid

from app.logging_config import (
    LOG_FILE,
    AccessLogQueryRedactionFilter,
    configure_logging,
)


def test_application_logs_are_appended_to_file():
    message = f"file-log-test-{uuid.uuid4()}"
    configure_logging()

    logging.getLogger("test.logging_config").info(message)

    for handler in logging.getLogger().handlers:
        handler.flush()

    assert LOG_FILE.exists()
    assert message in LOG_FILE.read_text(encoding="utf-8")


def test_uvicorn_access_logs_redact_query_strings():
    log_filter = AccessLogQueryRedactionFilter()
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:12345", "GET", "/?token=sensitive-value", "1.1", 200),
        None,
    )

    assert log_filter.filter(record)
    assert "sensitive-value" not in record.getMessage()
    assert 'GET / HTTP/1.1' in record.getMessage()
