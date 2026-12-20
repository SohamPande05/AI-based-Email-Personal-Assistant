"""Validated environment-backed application settings."""

from pathlib import Path
import re

from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[1]


<<<<<<< HEAD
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


=======
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
class NvidiaNimSettings(BaseSettings):
    """NVIDIA NIM connection settings used by the email analysis service."""

    model_config = SettingsConfigDict(
        env_prefix="NVIDIA_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        validate_default=True,
    )

    api_key: SecretStr | None = None
    model: str = Field(
<<<<<<< HEAD
        default="moonshotai/kimi-k3.1-pro",
=======
        default="nvidia/nemotron-3.5-lightning-30b-a3b",
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
        min_length=1,
        pattern=r"^\S+$",
    )
    base_url: AnyHttpUrl = AnyHttpUrl("https://integrate.api.nvidia.com/v1")
    timeout: float = Field(default=120.0, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_api_key(self) -> "NvidiaNimSettings":
        if self.api_key is None or not self.api_key.get_secret_value():
            raise ValueError("NVIDIA_API_KEY must be configured.")
        return self

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if (
            url.scheme != "https"
            and url.host not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError(
                "NVIDIA_BASE_URL must use HTTPS except for a local endpoint."
            )
        return url

    @property
    def required_api_key(self) -> SecretStr:
        if self.api_key is None:
            raise RuntimeError("NVIDIA_API_KEY must be configured.")
        return self.api_key


<<<<<<< HEAD
class AIProviderSettings(BaseSettings):
    """Select the configured email-analysis provider."""

    model_config = SettingsConfigDict(
        env_prefix="AI_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        validate_default=True,
    )

    provider: Literal["ollama", "nvidia"] = "ollama"


=======
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
class AuthSettings(BaseSettings):
    """Authentication mode and Clerk token-verification configuration."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        validate_default=True,
    )

    app_env: Literal["development", "production"] = "development"
    auth_mode: Literal["development", "clerk"] = "development"
    gmail_local_oauth_enabled: bool = False
    api_base_url: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:8000")
    api_trusted_hosts: list[str] = Field(default_factory=list)
    clerk_issuer: AnyHttpUrl | None = None
    clerk_jwks_url: AnyHttpUrl | None = None
    clerk_audience: str | None = Field(default=None, min_length=1)
    clerk_authorized_parties: list[AnyHttpUrl] = Field(default_factory=list)
    clerk_user_profile_url: AnyHttpUrl | None = None
    clerk_streamlit_return_url: AnyHttpUrl | None = None

    @field_validator("api_trusted_hosts")
    @classmethod
    def validate_api_trusted_hosts(cls, hosts: list[str]) -> list[str]:
        normalized = [host.strip().lower() for host in hosts]
        if any(
            not host
            or original != original.strip()
            or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
            or len(host) > 253
            for original, host in zip(hosts, normalized)
        ):
            raise ValueError(
                "API_TRUSTED_HOSTS must contain exact hostnames without schemes, "
                "ports, paths, or wildcards."
            )
        return normalized

    @model_validator(mode="after")
    def validate_auth_configuration(self) -> "AuthSettings":
        if (
            self.api_base_url.path not in ("", "/")
            or self.api_base_url.query
            or self.api_base_url.fragment
            or self.api_base_url.username is not None
            or self.api_base_url.password is not None
        ):
            raise ValueError(
                "API_BASE_URL must be an origin without credentials, path, "
                "query, or fragment."
            )
        if self.app_env == "production" and self.auth_mode != "clerk":
            raise ValueError("Production requires AUTH_MODE=clerk.")
        if self.gmail_local_oauth_enabled and (
            self.app_env != "development"
            or self.auth_mode != "development"
        ):
            raise ValueError(
                "GMAIL_LOCAL_OAUTH_ENABLED may only be enabled when "
                "APP_ENV=development and AUTH_MODE=development."
            )
        if self.app_env == "production":
            if not self.api_trusted_hosts:
                raise ValueError(
                    "Production requires API_TRUSTED_HOSTS to be configured."
                )
            if self.api_base_url.scheme != "https":
                raise ValueError("Production API_BASE_URL must use HTTPS.")
        elif (
            self.auth_mode == "clerk"
            and self.api_base_url.scheme != "https"
            and not self._is_local_development_url(self.api_base_url)
        ):
            raise ValueError(
                "API_BASE_URL must use HTTPS except for localhost in development."
            )
        if self.auth_mode == "clerk":
            missing = [
                name
                for name, value in (
                    ("CLERK_ISSUER", self.clerk_issuer),
                    ("CLERK_JWKS_URL", self.clerk_jwks_url),
                    ("CLERK_AUDIENCE", self.clerk_audience),
                    ("CLERK_USER_PROFILE_URL", self.clerk_user_profile_url),
                    ("CLERK_STREAMLIT_RETURN_URL", self.clerk_streamlit_return_url),
                )
                if value is None
            ]
            if not self.clerk_authorized_parties:
                missing.append("CLERK_AUTHORIZED_PARTIES")
            if missing:
                raise ValueError(
                    "Clerk authentication requires " + ", ".join(missing) + "."
                )

        if self.app_env == "production" or self.auth_mode == "clerk":
            urls = [
                ("CLERK_ISSUER", self.clerk_issuer),
                ("CLERK_JWKS_URL", self.clerk_jwks_url),
                ("CLERK_USER_PROFILE_URL", self.clerk_user_profile_url),
                ("CLERK_STREAMLIT_RETURN_URL", self.clerk_streamlit_return_url),
                *[
                    (f"CLERK_AUTHORIZED_PARTIES[{index}]", url)
                    for index, url in enumerate(self.clerk_authorized_parties)
                ],
            ]
            for name, url in urls:
                if (
                    url is not None
                    and url.scheme != "https"
                    and not self._is_local_development_url(url)
                ):
                    raise ValueError(f"{name} must use HTTPS.")

            for index, party in enumerate(self.clerk_authorized_parties):
                if (
                    party.path not in ("", "/")
                    or party.query
                    or party.fragment
                    or party.username is not None
                    or party.password is not None
                ):
                    raise ValueError(
                        f"CLERK_AUTHORIZED_PARTIES[{index}] must be an origin."
                    )

            profile_url = self.clerk_user_profile_url
            if profile_url is not None and (
                profile_url.scheme != "https"
                or (profile_url.path or "").rstrip("/") != "/user"
                or profile_url.query
                or profile_url.fragment
                or profile_url.username is not None
                or profile_url.password is not None
            ):
                raise ValueError(
                    "CLERK_USER_PROFILE_URL must be a secure hosted /user profile URL."
                )

            return_url = self.clerk_streamlit_return_url
            if return_url is not None:
                if (
                    return_url.path not in ("", "/")
                    or return_url.query
                    or return_url.fragment
                    or return_url.username is not None
                    or return_url.password is not None
                ):
                    raise ValueError(
                        "CLERK_STREAMLIT_RETURN_URL must be a root URL without "
                        "query or fragment."
                    )

                allowed_origins = {
                    (party.scheme, party.host, party.port)
                    for party in self.clerk_authorized_parties
                }
                if (
                    return_url.scheme,
                    return_url.host,
                    return_url.port,
                ) not in allowed_origins:
                    raise ValueError(
                        "CLERK_STREAMLIT_RETURN_URL must use an authorized party origin."
                    )

        if self.clerk_audience is not None and not self.clerk_audience.strip():
            raise ValueError("CLERK_AUDIENCE must not be empty.")

        return self

    @property
    def effective_api_trusted_hosts(self) -> list[str]:
        if self.api_trusted_hosts:
            return self.api_trusted_hosts
        return ["localhost", "127.0.0.1", "testserver"]

    def _is_local_development_url(self, url: AnyHttpUrl) -> bool:
        return (
            self.app_env == "development"
            and url.scheme == "http"
            and url.host in {"localhost", "127.0.0.1"}
        )


class ClerkBackendSettings(BaseSettings):
    """Backend-only Clerk credentials; do not instantiate in the Streamlit app."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        validate_default=True,
    )

    clerk_secret_key: SecretStr = Field(min_length=1)
