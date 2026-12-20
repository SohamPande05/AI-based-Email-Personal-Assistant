import subprocess

import pytest

import run


class FakeProcess:
    def __init__(
        self,
        return_code: int | None = None,
        wait_error: bool = False,
    ) -> None:
        self.return_code = return_code
        self.wait_error = wait_error
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self.return_code

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout: float | None = None) -> int:
        if self.wait_error:
            self.wait_error = False
            raise subprocess.TimeoutExpired(
                cmd="application",
                timeout=timeout if timeout is not None else 0,
            )
        if self.return_code is None and (self.terminated or self.killed):
            self.return_code = 0
        return self.return_code if self.return_code is not None else 0

    def kill(self) -> None:
        self.killed = True


def test_run_services_starts_one_uvicorn_application(monkeypatch):
    application = FakeProcess(return_code=0)
    launched_commands = []

    def fake_popen(command):
        launched_commands.append(command)
        return application

    monkeypatch.setattr(run.subprocess, "Popen", fake_popen)

    assert run.run_services() == 0
    assert launched_commands == [[
        run.sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--reload",
    ]]
    assert not application.terminated


def test_run_services_stops_application_if_wait_is_interrupted(monkeypatch):
    application = FakeProcess()

    def interrupt_wait(timeout=None):
        if application.terminated:
            application.return_code = 0
            return 0
        raise KeyboardInterrupt

    application.wait = interrupt_wait
    monkeypatch.setattr(run.subprocess, "Popen", lambda command: application)

    with pytest.raises(KeyboardInterrupt):
        run.run_services()

    assert application.terminated


def test_stop_processes_kills_child_that_does_not_terminate():
    process = FakeProcess(wait_error=True)

    run.stop_processes([process])

    assert process.terminated
    assert process.killed
