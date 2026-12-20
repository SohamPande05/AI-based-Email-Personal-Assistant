import pytest
from pydantic import ValidationError

from app.settings import NvidiaNimSettings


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
