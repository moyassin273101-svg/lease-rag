"""Typed application settings.

Values come from environment variables with the ``LEASE_`` prefix only; no ``.env`` file is read by
the application. No setting holds a secret yet; when one is added it must not have a default.
"""

from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Runtime configuration of the API process."""

    model_config = SettingsConfigDict(env_prefix="LEASE_", extra="ignore", frozen=True)

    environment: Environment = "production"
    log_level: LogLevel = "INFO"

    # CORS is off by default: the UI is served from the same origin as the API (ADR-0011).
    # An origin listed here is allowed explicitly; "*" is never accepted.
    cors_allowed_origins: tuple[str, ...] = ()

    # Serves /openapi.json. Allowed in development only.
    enable_openapi: bool = False

    # Strict-Transport-Security is sent only when the deployment terminates TLS in front of the API.
    hsts_enabled: bool = False
    hsts_max_age_seconds: int = Field(default=31_536_000, ge=0, le=63_072_000)

    @field_validator("cors_allowed_origins")
    @classmethod
    def _check_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        for origin in origins:
            parts = urlsplit(origin)
            is_plain_origin = (
                parts.scheme in ("http", "https")
                and bool(parts.hostname)
                and "*" not in origin
                and parts.username is None
                and parts.password is None
                and parts.path == ""
                and parts.query == ""
                and parts.fragment == ""
            )
            if not is_plain_origin:
                msg = "a CORS origin must look like https://host[:port], without path or wildcard"
                raise ValueError(msg)
        return origins

    @model_validator(mode="after")
    def _check_environment_rules(self) -> Self:
        if self.enable_openapi and self.environment != "development":
            msg = "enable_openapi is allowed only when environment is 'development'"
            raise ValueError(msg)
        if self.environment == "production" and any(
            not origin.startswith("https://") for origin in self.cors_allowed_origins
        ):
            msg = "CORS origins must use https in production"
            raise ValueError(msg)
        return self
