"""Shared console and file logging configuration for the application."""

import logging
import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOG_FILE = PROJECT_ROOT / "logs" / "email_assistant.log"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class AccessLogQueryRedactionFilter(logging.Filter):
    """Keep query-string credentials out of Uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if (
            record.name == "uvicorn.access"
            and isinstance(record.args, tuple)
            and len(record.args) > 2
            and isinstance(record.args[2], str)
        ):
            arguments = list(record.args)
            arguments[2] = arguments[2].split("?", 1)[0]
            record.args = tuple(arguments)
        return True


def configure_logging() -> Path:
    """Configure console logging and append a file log outside Vercel."""
    root_logger = logging.getLogger()
    root_logger.setLevel(min(root_logger.level or logging.WARNING, logging.INFO))

    if os.getenv("VERCEL"):
        if not any(
            getattr(handler, "_email_assistant_console_handler", False)
            for handler in root_logger.handlers
        ):
            console_handler = logging.StreamHandler()
            console_handler.setFormatter(logging.Formatter(LOG_FORMAT))
            setattr(console_handler, "_email_assistant_console_handler", True)
            root_logger.addHandler(console_handler)
        logging.getLogger(__name__).info("Application logging configured.")
        return LOG_FILE

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    file_handler = next(
        (
            handler
            for handler in root_logger.handlers
            if getattr(handler, "_email_assistant_file_path", None) == str(LOG_FILE)
        ),
        None,
    )
    if file_handler is None:
        file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
        setattr(file_handler, "_email_assistant_file_path", str(LOG_FILE))
        root_logger.addHandler(file_handler)

    if not any(
        getattr(handler, "_email_assistant_console_handler", False)
        for handler in root_logger.handlers
    ):
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(logging.Formatter(LOG_FORMAT))
        setattr(console_handler, "_email_assistant_console_handler", True)
        root_logger.addHandler(console_handler)

    access_logger = logging.getLogger("uvicorn.access")
    if not any(
        isinstance(log_filter, AccessLogQueryRedactionFilter)
        for log_filter in access_logger.filters
    ):
        access_logger.addFilter(AccessLogQueryRedactionFilter())

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "streamlit"):
        framework_logger = logging.getLogger(logger_name)
        if not framework_logger.propagate and file_handler not in framework_logger.handlers:
            framework_logger.addHandler(file_handler)

    logging.getLogger(__name__).info("Application logging configured.")
    return LOG_FILE
