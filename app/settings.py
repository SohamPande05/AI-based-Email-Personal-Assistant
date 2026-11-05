"""Validated environment-backed application settings."""

from pathlib import Path

from pydantic import AnyHttpUrl, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class OllamaSettings(BaseSettings):
    """Ollama connection settings used by the email analysis service."""

    model_config = SettingsConfigDict(
        env_prefix="OLLAMA_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        validate_default=True,
    )

    model: str = Field(default="llama3.1:8b", min_length=1, pattern=r"^\S+$")
    host: AnyHttpUrl = AnyHttpUrl("http://localhost:11434")
    timeout: float = Field(default=120.0, gt=0, allow_inf_nan=False)
