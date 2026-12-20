import pytest
from pydantic import ValidationError

<<<<<<< HEAD
from app.settings import AIProviderSettings, NvidiaNimSettings, OllamaSettings


def test_ollama_settings_use_documented_defaults(monkeypatch):
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("OLLAMA_TIMEOUT", raising=False)

    settings = OllamaSettings(_env_file=None)

    assert settings.model == "llama3.1:8b"
    assert str(settings.host) == "http://localhost:11434/"
    assert settings.timeout == 120


def test_ollama_settings_read_supported_environment_values(monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "custom-model:latest")
    monkeypatch.setenv("OLLAMA_HOST", "https://ollama.example.test/api")
    monkeypatch.setenv("OLLAMA_TIMEOUT", "45.5")

    settings = OllamaSettings(_env_file=None)

    assert settings.model == "custom-model:latest"
    assert str(settings.host) == "https://ollama.example.test/api"
    assert settings.timeout == 45.5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OLLAMA_MODEL", ""),
        ("OLLAMA_MODEL", "model with spaces"),
        ("OLLAMA_HOST", "not-a-url"),
        ("OLLAMA_TIMEOUT", "0"),
        ("OLLAMA_TIMEOUT", "nan"),
    ],
)
def test_ollama_settings_reject_invalid_environment_values(
    monkeypatch,
    name,
    value,
):
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        OllamaSettings(_env_file=None)
=======
from app.settings import NvidiaNimSettings
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)


def test_nvidia_nim_settings_read_environment_values(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-api-key")
<<<<<<< HEAD
    monkeypatch.setenv("NVIDIA_MODEL", "moonshotai/kimi-k3.1-pro")
=======
    monkeypatch.setenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
    monkeypatch.setenv(
        "NVIDIA_BASE_URL",
        "https://integrate.api.nvidia.com/v1",
    )
    monkeypatch.setenv("NVIDIA_TIMEOUT", "45.5")

    settings = NvidiaNimSettings(_env_file=None)

    assert settings.required_api_key.get_secret_value() == "test-api-key"
<<<<<<< HEAD
    assert settings.model == "moonshotai/kimi-k3.1-pro"
=======
    assert settings.model == "nvidia/nemotron-3.5-lightning-30b-a3b"
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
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


<<<<<<< HEAD
def test_ai_provider_settings_default_to_ollama_and_allow_nvidia(monkeypatch):
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    assert AIProviderSettings(_env_file=None).provider == "ollama"

    monkeypatch.setenv("AI_PROVIDER", "nvidia")
    assert AIProviderSettings(_env_file=None).provider == "nvidia"


def test_ai_provider_settings_reject_unknown_provider(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "unknown")

    with pytest.raises(ValidationError):
        AIProviderSettings(_env_file=None)
=======
def test_nvidia_nim_settings_use_documented_default_model(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-api-key")
    monkeypatch.delenv("NVIDIA_MODEL", raising=False)

    settings = NvidiaNimSettings(_env_file=None)

    assert settings.model == "nvidia/nemotron-3.5-lightning-30b-a3b"
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
