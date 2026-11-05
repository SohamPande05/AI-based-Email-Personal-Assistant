import pytest
from pydantic import ValidationError

from app.settings import OllamaSettings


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
