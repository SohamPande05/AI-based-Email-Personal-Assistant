"""Start and supervise the FastAPI application and web frontend."""

import subprocess
import logging
import sys
from typing import Protocol

from app.logging_config import configure_logging

logger = logging.getLogger(__name__)

SHUTDOWN_TIMEOUT = 5


class ManagedProcess(Protocol):
    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...

    def kill(self) -> None: ...


def stop_processes(processes: list[ManagedProcess]) -> None:
    for process in processes:
        if process.poll() is not None:
            continue

        process.terminate()
        try:
            process.wait(timeout=SHUTDOWN_TIMEOUT)
        except subprocess.TimeoutExpired:
            # Ensure shutdown cannot leave a child process running indefinitely.
            process.kill()
            process.wait()


def run_services() -> int:
    application = subprocess.Popen([
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--reload",
    ])
    try:
        return application.wait()
    finally:
        stop_processes([application])


def main() -> int:
    configure_logging()
    try:
        return run_services()
    except KeyboardInterrupt:
        logger.info("Stopping the application server...")
        return 130
    except (OSError, RuntimeError) as exc:
        logger.error(
            "Unable to start or supervise the services; error_type=%s.",
            type(exc).__name__,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
