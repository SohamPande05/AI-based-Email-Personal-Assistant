import pytest
from pydantic import ValidationError

from app.settings import LangfuseSettings, NvidiaNimSettings


def test_nvidia_nim_settings_read_environment_values(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-api-key")
    monkeypatch.setenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
    monkeypatch.setenv(
        "NVIDIA_BASE_URL",
        "https://integrate.api.nvidia.com/v1",
    )
    monkeypatch.setenv("NVIDIA_TIMEOUT", "45.5")

    settings = NvidiaNimSettings(_env_file=None)

    assert settings.required_api_key.get_secret_value() == "test-api-key"
    assert settings.model == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert str(settings.base_url) == "https://integrate.api.nvidia.com/v1"
    assert settings.timeout == 45.5


def test_nvidia_nim_settings_reject_missing_api_key(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)

    with pytest.raises(ValidationError):
        NvidiaNimSettings(_env_file=None)


def test_nvidia_nim_settings_reject_invalid_environment_values(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-api-key")
    monkeypatch.setenv("NVIDIA_TIMEOUT", "nan")

    with pytest.raises(ValidationError):
        NvidiaNimSettings(_env_file=None)


def test_nvidia_nim_settings_reject_insecure_remote_endpoint(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-api-key")
    monkeypatch.setenv("NVIDIA_BASE_URL", "http://nim.example.test/v1")

    with pytest.raises(ValidationError):
        NvidiaNimSettings(_env_file=None)


def test_nvidia_nim_settings_use_documented_default_model(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-api-key")
    monkeypatch.delenv("NVIDIA_MODEL", raising=False)

    settings = NvidiaNimSettings(_env_file=None)

    assert settings.model == "nvidia/nemotron-3.5-lightning-30b-a3b"


def test_langfuse_settings_default_to_disabled(monkeypatch):
    for name in (
        "LANGFUSE_ENABLED",
        "LANGFUSE_CAPTURE_SYNTHETIC_CONTENT",
        "LANGFUSE_CAPTURE_CONTENT_ON_FAILURE",
        "LANGFUSE_CONTENT_MAX_CHARS",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_PROJECT_ID",
        "LANGFUSE_BASE_URL",
        "LANGFUSE_SERVICE_NAME",
        "LANGFUSE_ENVIRONMENT",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = LangfuseSettings(_env_file=None)

    assert settings.enabled is False
    assert settings.capture_content_on_failure is False
    assert settings.content_max_chars == 8000
    assert settings.secret_key is None
    assert settings.project_id is None
    assert settings.otlp_traces_endpoint == (
        "https://cloud.langfuse.com/api/public/otel/v1/traces"
    )


def test_langfuse_settings_require_secret_key_and_project_id_when_enabled(
    monkeypatch,
):
    for name in ("LANGFUSE_SECRET_KEY", "LANGFUSE_PROJECT_ID"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError, match="LANGFUSE_SECRET_KEY"):
        LangfuseSettings(enabled=True, _env_file=None)

    with pytest.raises(ValidationError, match="LANGFUSE_SECRET_KEY"):
        LangfuseSettings(
            enabled=True,
            secret_key="   ",
            _env_file=None,
        )

    with pytest.raises(ValidationError, match="LANGFUSE_PROJECT_ID"):
        LangfuseSettings(
            enabled=True,
            secret_key="sk-lf-test",
            _env_file=None,
        )


def test_langfuse_synthetic_capture_requires_tracing_enabled(monkeypatch):
    monkeypatch.delenv("LANGFUSE_ENABLED", raising=False)
    with pytest.raises(ValidationError, match="LANGFUSE_ENABLED=true"):
        LangfuseSettings(
            capture_synthetic_content=True,
            _env_file=None,
        )


def test_langfuse_failure_capture_requires_tracing_and_non_production(monkeypatch):
    monkeypatch.delenv("LANGFUSE_ENABLED", raising=False)
    with pytest.raises(ValidationError, match="LANGFUSE_ENABLED=true"):
        LangfuseSettings(
            capture_content_on_failure=True,
            _env_file=None,
        )

    with pytest.raises(ValidationError, match="production"):
        LangfuseSettings(
            enabled=True,
            capture_content_on_failure=True,
            secret_key="sk-lf-test",
            project_id="project-test",
            environment="production",
            _env_file=None,
        )

def test_langfuse_settings_reject_insecure_or_parameterized_base_url():
    with pytest.raises(ValidationError, match="HTTPS"):
        LangfuseSettings(
            enabled=True,
            secret_key="sk-lf-test",
            project_id="project-test",
            base_url="http://langfuse.example.test",
            _env_file=None,
        )

    with pytest.raises(ValidationError, match="credentials, query, or fragment"):
        LangfuseSettings(
            enabled=True,
            secret_key="sk-lf-test",
            project_id="project-test",
            base_url="https://cloud.langfuse.com?token=secret",
            _env_file=None,
        )


def test_langfuse_settings_allow_local_http_and_build_bearer_auth_header():
    settings = LangfuseSettings(
        enabled=True,
        secret_key="sk-lf-test",
        project_id="project-test",
        base_url="http://localhost:3000/",
        _env_file=None,
    )

    assert settings.otlp_traces_endpoint == (
        "http://localhost:3000/api/public/otel/v1/traces"
    )
    assert settings.authorization_header() == "Bearer sk-lf-test"
    assert "sk-lf-test" not in repr(settings)
