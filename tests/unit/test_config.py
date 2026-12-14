"""Settings: defaults are the safe ones, and invalid values are rejected."""

import pytest
from pydantic import ValidationError

from lease_rag.config import Settings


def test_defaults_are_safe() -> None:
    settings = Settings()
    assert settings.environment == "production"
    assert settings.cors_allowed_origins == ()
    assert settings.enable_openapi is False
    assert settings.hsts_enabled is False


def test_values_come_from_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEASE_ENVIRONMENT", "development")
    monkeypatch.setenv("LEASE_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("LEASE_CORS_ALLOWED_ORIGINS", '["http://localhost:5173"]')
    monkeypatch.setenv("LEASE_UNKNOWN_SETTING", "ignored")
    settings = Settings()
    assert settings.environment == "development"
    assert settings.log_level == "DEBUG"
    assert settings.cors_allowed_origins == ("http://localhost:5173",)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LEASE_ENVIRONMENT", "staging"),
        ("LEASE_LOG_LEVEL", "verbose"),
        ("LEASE_HSTS_MAX_AGE_SECONDS", "-1"),
        ("LEASE_HSTS_ENABLED", "maybe"),
        ("LEASE_CORS_ALLOWED_ORIGINS", '["*"]'),
        ("LEASE_CORS_ALLOWED_ORIGINS", '["https://*.example"]'),
        ("LEASE_CORS_ALLOWED_ORIGINS", '["https://ui.example/path"]'),
        ("LEASE_CORS_ALLOWED_ORIGINS", '["ftp://ui.example"]'),
        ("LEASE_CORS_ALLOWED_ORIGINS", '["https://user:pw@ui.example"]'),
        ("LEASE_CORS_ALLOWED_ORIGINS", '["http://ui.example"]'),  # http in production
        ("LEASE_ENABLE_OPENAPI", "true"),  # not allowed in production
    ],
)
def test_invalid_values_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()


def test_settings_are_immutable() -> None:
    settings = Settings()
    with pytest.raises(ValidationError):
        settings.environment = "development"  # type: ignore[misc]
