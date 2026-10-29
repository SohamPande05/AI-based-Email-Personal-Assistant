"""Start and supervise the FastAPI backend and Streamlit frontend."""

import subprocess
import logging
import sys
import time
from typing import Protocol
from urllib.error import URLError
from urllib.request import urlopen

from app.logging_config import configure_logging

logger = logging.getLogger(__name__)

BACKEND_URL = "http://127.0.0.1:8000/"
STARTUP_TIMEOUT = 30
POLL_INTERVAL = 0.25
SHUTDOWN_TIMEOUT = 5


class ManagedProcess(Protocol):
    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...

    def kill(self) -> None: ...


def wait_for_backend(backend: ManagedProcess) -> None:
    # Poll both the HTTP endpoint and process so startup failures fail promptly.
    deadline = time.monotonic() + STARTUP_TIMEOUT
    last_error = None

    while time.monotonic() < deadline:
        return_code = backend.poll()
        if return_code is not None:
            raise RuntimeError(
                f"FastAPI backend exited before becoming ready (exit code {return_code})."
            )

        try:
            with urlopen(BACKEND_URL, timeout=1) as response:
                if 200 <= response.status < 300:
                    return
                last_error = RuntimeError(
                    f"FastAPI backend readiness check returned HTTP {response.status}."
                )
        except (OSError, URLError, TimeoutError) as exc:
            last_error = exc

        time.sleep(POLL_INTERVAL)

    raise RuntimeError(
        f"FastAPI backend did not become ready within {STARTUP_TIMEOUT} seconds."
    ) from last_error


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
    processes: list[ManagedProcess] = []

    try:
        backend = subprocess.Popen([
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--reload",
        ])
        processes.append(backend)
        wait_for_backend(backend)

        # Do not start the frontend until the API can accept requests.
        frontend = subprocess.Popen([
            sys.executable,
            "-m",
            "streamlit",
            "run",
            "UI\\streamlit_app.py",
        ])
        processes.append(frontend)

        while True:
            for process in processes:
                return_code = process.poll()
                if return_code is not None:
                    if return_code != 0:
                        logger.error("A service exited with code %s.", return_code)
                    return return_code
            time.sleep(POLL_INTERVAL)
    finally:
        # Also clean up the backend if readiness or frontend startup fails.
        stop_processes(processes)


def main() -> int:
    configure_logging()
    try:
        return run_services()
    except KeyboardInterrupt:
        logger.info("Stopping both servers...")
        return 130
    except (OSError, RuntimeError) as exc:
        logger.error(
            "Unable to start or supervise the services; error_type=%s.",
            type(exc).__name__,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
