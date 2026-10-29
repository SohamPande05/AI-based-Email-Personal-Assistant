import subprocess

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
                cmd="service",
                timeout=timeout if timeout is not None else 0,
            )
        if self.return_code is None and (self.terminated or self.killed):
            self.return_code = 0
        return self.return_code if self.return_code is not None else 0

    def kill(self) -> None:
        self.killed = True


def assert_backend_ready(backend: FakeProcess) -> None:
    assert backend.poll() is None


def test_run_services_cleans_backend_if_frontend_start_fails(monkeypatch, caplog):
    backend = FakeProcess()
    launches = iter([backend, OSError("frontend unavailable")])

    def fake_popen(command):
        assert command[0] == run.sys.executable
        result = next(launches)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(run.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(run, "wait_for_backend", assert_backend_ready)

    assert run.main() == 1
    assert backend.terminated
    assert "error_type=OSError" in caplog.text
    assert "frontend unavailable" not in caplog.text


def test_run_services_stops_other_service_when_one_exits(monkeypatch, caplog):
    backend = FakeProcess()
    frontend = FakeProcess(return_code=3)
    processes = iter([backend, frontend])

    def fake_popen(command):
        assert command[0] == run.sys.executable
        return next(processes)

    monkeypatch.setattr(run.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(run, "wait_for_backend", assert_backend_ready)

    def fake_sleep(seconds):
        assert seconds == run.POLL_INTERVAL

    monkeypatch.setattr(run.time, "sleep", fake_sleep)

    assert run.run_services() == 3
    assert backend.terminated
    assert "exited with code 3" in caplog.text


def test_stop_processes_kills_child_that_does_not_terminate():
    process = FakeProcess(
        wait_error=True
    )

    run.stop_processes([process])

    assert process.terminated
    assert process.killed


def test_wait_for_backend_rejects_process_that_exits():
    backend = FakeProcess(return_code=2)

    try:
        run.wait_for_backend(backend)
    except RuntimeError as exc:
        assert "exited before becoming ready" in str(exc)
    else:
        raise AssertionError("Expected backend startup failure.")


def test_wait_for_backend_returns_after_successful_health_check(monkeypatch):
    backend = FakeProcess()

    class ReadyResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            assert len(args) == 3
            return False

    def fake_urlopen(url, timeout):
        assert url == run.BACKEND_URL
        assert timeout == 1
        return ReadyResponse()

    monkeypatch.setattr(run, "urlopen", fake_urlopen)

    run.wait_for_backend(backend)
