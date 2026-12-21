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


DATABASE = {
    "db_host": "db.internal.example",
    "db_app_password": "synthetic-not-a-real-password",
    "auth_hmac_key": "k" * 32,
}


def test_database_and_session_defaults_are_the_strict_ones() -> None:
    settings = Settings(**DATABASE)
    assert settings.database_configured
    assert settings.db_app_user == "lease_app"
    assert settings.db_sslmode == "verify-full"
    assert settings.dev_auth is False
    assert settings.session_cookie_secure is True
    assert settings.session_cookie_path == "/api"
    assert settings.session_absolute_seconds == 8 * 3600
    assert settings.session_idle_seconds == 30 * 60
    assert settings.trusted_origins == ()
    assert (settings.login_max_failures, settings.login_failure_window_seconds) == (5, 900)
    assert settings.auto_city_assignment is False
    assert "synthetic-not-a-real-password" not in repr(settings)
    assert "k" * 32 not in repr(settings)
    assert Settings().database_configured is False


@pytest.mark.parametrize("environment", ["production", "test"])
def test_development_login_is_refused_outside_development(environment: str) -> None:
    """The process does not start: the settings object cannot be built."""
    with pytest.raises(ValidationError, match="dev_auth is allowed only"):
        Settings(environment=environment, dev_auth=True, **DATABASE)


def test_development_login_is_refused_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEASE_DEV_AUTH", "true")
    monkeypatch.setenv("LEASE_DB_HOST", DATABASE["db_host"])
    monkeypatch.setenv("LEASE_DB_APP_PASSWORD", DATABASE["db_app_password"])
    monkeypatch.setenv("LEASE_AUTH_HMAC_KEY", DATABASE["auth_hmac_key"])
    with pytest.raises(ValidationError, match="dev_auth is allowed only"):
        Settings()
    monkeypatch.setenv("LEASE_ENVIRONMENT", "development")
    monkeypatch.setenv("LEASE_DB_SSLMODE", "disable")
    assert Settings().dev_auth is True


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"environment": "development", "dev_auth": True, "db_host": None}, "dev_auth needs"),
        ({"session_cookie_secure": False}, "session_cookie_secure"),
        ({"environment": "test", "session_cookie_secure": False}, "session_cookie_secure"),
        ({"session_idle_seconds": 7200, "session_absolute_seconds": 3600}, "session_idle_seconds"),
        # T27: automatic city assignment cannot be switched on.
        ({"auto_city_assignment": True}, "auto_city_assignment"),
        ({"environment": "development", "auto_city_assignment": True}, "auto_city_assignment"),
        ({"db_app_password": None}, "db_app_password is required"),
        ({"auth_hmac_key": None}, "auth_hmac_key"),
        ({"auth_hmac_key": "short"}, "auth_hmac_key"),
        ({"db_sslmode": "disable"}, "verify-full"),
        ({"db_sslmode": "require"}, "verify-full"),
        ({"db_pool_min_size": 5, "db_pool_max_size": 2}, "db_pool_min_size"),
        ({"trusted_origins": ("http://ui.example",)}, "https"),
        ({"trusted_origins": ("https://ui.example/path",)}, "origin"),
        ({"trusted_origins": ("*",)}, "origin"),
        ({"session_cookie_path": "api"}, "session_cookie_path"),
        ({"session_cookie_path": "/api; Domain=evil.example"}, "session_cookie_path"),
        ({"db_sslmode": "prefer"}, "db_sslmode"),
        ({"rate_limit_api_per_minute": 0}, "rate_limit_api_per_minute"),
        ({"login_max_failures": 0}, "login_max_failures"),
    ],
)
def test_unsafe_combinations_are_rejected(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(**{**DATABASE, **overrides})


def test_development_may_relax_transport_settings_only() -> None:
    settings = Settings(
        environment="development",
        dev_auth=True,
        db_sslmode="disable",
        session_cookie_secure=False,
        trusted_origins=("http://localhost:5173",),
        **DATABASE,
    )
    assert settings.dev_auth
    assert settings.session_cookie_secure is False


def test_a_chat_limit_above_ten_only_in_development_and_test() -> None:
    # F-134: the e2e and eval stacks raise the limit; a deployed API keeps 10 a minute or less.
    for environment in ("development", "test"):
        assert Settings(environment=environment, rate_limit_chat_per_minute=60)
    assert Settings(environment="production", rate_limit_chat_per_minute=10)
    with pytest.raises(ValueError, match="rate_limit_chat_per_minute"):
        Settings(environment="production", rate_limit_chat_per_minute=11)
