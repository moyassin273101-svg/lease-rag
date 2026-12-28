"""Typed application settings.

Values come from environment variables with the ``LEASE_`` prefix only; no ``.env`` file is read by
the application. Secrets (the ``lease_app`` password, the HMAC key) have no default and are held
as ``SecretStr``, so they do not appear in ``repr`` output or logs. This class has no field for
the owner, migrator, maintenance, or superuser credentials: the API process never has them.
"""

from ipaddress import IPv4Network, IPv6Network
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
SslMode = Literal["disable", "require", "verify-full"]


def _is_plain_origin(origin: str) -> bool:
    parts = urlsplit(origin)
    return (
        parts.scheme in ("http", "https")
        and bool(parts.hostname)
        and "*" not in origin
        and parts.username is None
        and parts.password is None
        and parts.path == ""
        and parts.query == ""
        and parts.fragment == ""
    )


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

    # --- Database (runtime role lease_app only). Unset host: the API runs without a database
    # and serves the health endpoints only.
    db_host: str | None = None
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = "lease_rag"
    db_app_user: str = "lease_app"
    db_app_password: SecretStr | None = None
    db_sslmode: SslMode = "verify-full"
    db_pool_min_size: int = Field(default=1, ge=0, le=50)
    db_pool_max_size: int = Field(default=10, ge=1, le=50)

    # --- Authentication and sessions (ADR-0010, ADR-0012)
    # Development login: choose a seeded user, no password. Development environment only.
    dev_auth: bool = False
    # Interim username and password login (P-18, ADR-0012 addendum). When on, the development
    # login is not offered even in development. Entra ID stays required before real data.
    password_login: bool = False
    # argon2 operations at the same time (about 64 MiB each), and how long a request waits for a
    # free slot before a neutral 503. The check is never skipped.
    password_hash_concurrency: int = Field(default=4, ge=1, le=64)
    password_hash_wait_seconds: float = Field(default=2.0, gt=0, le=30)
    # Server-side key for HMAC of login subjects in the failed-login counter.
    auth_hmac_key: SecretStr | None = None
    session_absolute_seconds: int = Field(default=8 * 3600, ge=60, le=86400)
    session_idle_seconds: int = Field(default=30 * 60, ge=60, le=86400)
    # The session cookie is "Secure" unless a development environment turns it off (no TLS on
    # a developer machine).
    session_cookie_secure: bool = True
    # The browser path under which the reverse proxy forwards to the API (ADR-0011).
    session_cookie_path: str = Field(default="/api", pattern=r"^/[A-Za-z0-9/_-]*$")
    # Origins from which a state-changing request is accepted (CSRF check). Empty: none.
    trusted_origins: tuple[str, ...] = ()

    # --- Rate limits (ADR-0010). Values are settings, reviewed after the first month of use.
    login_max_failures: int = Field(default=5, ge=1, le=100)
    # At most 15 minutes: the purge keeps failure rows for 15 to 30 minutes (migration 0018), so
    # a longer window would count fewer failures than it claims.
    login_failure_window_seconds: int = Field(default=15 * 60, ge=60, le=900)
    # Failed logins from one source address (the same window).
    login_source_max_failures: int = Field(default=20, ge=1, le=100)
    # Global circuit: more than this many failures in one fixed window answers 429 to failing
    # logins for the rest of it and the next window. Two windows must fit in the retained rows.
    login_circuit_threshold: int = Field(default=50, ge=1, le=10_000)
    login_circuit_window_seconds: int = Field(default=300, ge=60, le=450)
    # Proxies whose X-Forwarded-For is believed (addresses or networks). Empty: the header is
    # ignored and the socket peer is the source.
    trusted_proxies: tuple[IPv4Network | IPv6Network, ...] = ()
    rate_limit_api_per_minute: int = Field(default=120, ge=1, le=10_000)
    # Searches per user and minute (Architect decision of 2026-12-15, within ADR-0010).
    rate_limit_search_per_minute: int = Field(default=30, ge=1, le=1_000)
    # Hybrid search (P-16, ADR-0013, phase6-plan.md 5). Chosen on the spike's questions: keyword
    # weight 1.0, vector weight 0.7, k = 60. The keyword arm ranks at most
    # search_keyword_candidates chunks by their text (F-108); each arm gives the fusion
    # search_depth chunks; search_ef_search is the HNSW candidate list of the vector arm.
    search_rrf_k: int = Field(default=60, ge=1, le=1_000)
    search_keyword_weight: float = Field(default=1.0, ge=0, le=10)
    search_vector_weight: float = Field(default=0.7, ge=0, le=10)
    search_keyword_candidates: int = Field(default=200, ge=20, le=5_000)
    search_depth: int = Field(default=50, ge=20, le=500)
    search_ef_search: int = Field(default=100, ge=20, le=1_000)
    # The query embedding runs inside the user's open transaction; it must end well before the
    # runtime role's idle-in-transaction limit (10 s), else the keyword fallback fails too.
    search_embed_timeout_seconds: float = Field(default=2.0, gt=0, le=5)
    # Chat model (P-17, ADR-0014): none, fake (development and tests) or openai_compatible (one
    # hosted endpoint; its settings are read by providers.chat_model). Hosted: synthetic data only
    # until OPEN-7 is approved in writing.
    # fake_tools (P-19): the tool-calling double of the e2e stack, read by providers.chat_model.
    llm_provider: Literal["none", "fake", "fake_tools", "openai_compatible"] = "none"
    # Chat limits (ADR-0010): 10 requests per minute, 2 answers at a time and about 200,000
    # model tokens per day per user; the passages given to the model; the total time of one
    # answer (the model's own timeout is LEASE_LLM_TIMEOUT_SECONDS).
    rate_limit_chat_per_minute: int = Field(default=10, ge=1, le=1_000)
    chat_max_in_flight: int = Field(default=2, ge=1, le=10)
    chat_daily_token_budget: int = Field(default=200_000, ge=1_000, le=10_000_000)
    chat_passages: int = Field(default=4, ge=1, le=10)
    chat_answer_timeout_seconds: float = Field(default=60.0, gt=0, le=60)
    chat_history_turns: int = Field(default=4, ge=0, le=9)

    # Uploads (P-23, docs/design/p23-uploads-design.md). The quarantine is a volume of its own;
    # without it the upload route answers 503 and nothing else changes.
    upload_quarantine_dir: Path | None = None
    # Stop accepting uploads when less than this is free on the quarantine's file system
    # (design 4.2). Production refuses to start with less than 20.
    upload_min_free_gb: int = Field(default=20, ge=0, le=10_000)
    # Bodies being read at once, in this process: in all, and for one user (design 2.2).
    upload_max_in_flight: int = Field(default=4, ge=1, le=16)
    upload_max_in_flight_per_user: int = Field(default=2, ge=1, le=16)
    # The whole body must arrive within this time.
    upload_body_timeout_seconds: float = Field(default=60.0, gt=0, le=60)

    # Automatic city assignment (ADR-0008) is disabled. The capability is not built yet, so the
    # only accepted value is False.
    auto_city_assignment: bool = False

    @property
    def database_configured(self) -> bool:
        return self.db_host is not None

    @field_validator("cors_allowed_origins", "trusted_origins")
    @classmethod
    def _check_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        for origin in origins:
            if not _is_plain_origin(origin):
                msg = "an origin must look like https://host[:port], without path or wildcard"
                raise ValueError(msg)
        return origins

    @model_validator(mode="after")
    def _check_environment_rules(self) -> Self:
        if self.enable_openapi and self.environment != "development":
            msg = "enable_openapi is allowed only when environment is 'development'"
            raise ValueError(msg)
        if self.environment == "production" and any(
            not origin.startswith("https://")
            for origin in (*self.cors_allowed_origins, *self.trusted_origins)
        ):
            msg = "origins must use https in production"
            raise ValueError(msg)
        # The development login must be impossible anywhere else: the process does not start.
        if self.dev_auth and self.environment != "development":
            msg = "dev_auth is allowed only when environment is 'development'"
            raise ValueError(msg)
        # The fake provider answers without a model: never outside development and tests.
        fakes = ("fake", "fake_tools")
        if self.llm_provider in fakes and self.environment not in ("development", "test"):
            msg = f"llm_provider '{self.llm_provider}' is allowed only in development and test"
            raise ValueError(msg)
        # A chat limit above the default is for the e2e and eval stacks only (F-134).
        if self.rate_limit_chat_per_minute > 10 and self.environment not in ("development", "test"):
            msg = "rate_limit_chat_per_minute above 10 is allowed only in development and test"
            raise ValueError(msg)
        if self.upload_min_free_gb < 20 and self.environment == "production":
            msg = "upload_min_free_gb must be at least 20 in production"
            raise ValueError(msg)
        if self.password_login and not self.database_configured:
            msg = "password_login needs a configured database"
            raise ValueError(msg)
        if self.dev_auth and not self.database_configured:
            msg = "dev_auth needs a configured database"
            raise ValueError(msg)
        if not self.session_cookie_secure and self.environment != "development":
            msg = "session_cookie_secure can be turned off only in development"
            raise ValueError(msg)
        if self.session_idle_seconds > self.session_absolute_seconds:
            msg = "session_idle_seconds must not exceed session_absolute_seconds"
            raise ValueError(msg)
        if self.auto_city_assignment:
            msg = "auto_city_assignment is not available (ADR-0008); it must stay false"
            raise ValueError(msg)
        if self.database_configured:
            if self.db_app_password is None:
                msg = "db_app_password is required when db_host is set"
                raise ValueError(msg)
            if self.auth_hmac_key is None or len(self.auth_hmac_key.get_secret_value()) < 32:
                msg = "auth_hmac_key (at least 32 characters) is required when db_host is set"
                raise ValueError(msg)
            if self.db_sslmode != "verify-full" and self.environment == "production":
                msg = "db_sslmode must be verify-full in production"
                raise ValueError(msg)
            if self.db_pool_min_size > self.db_pool_max_size:
                msg = "db_pool_min_size must not exceed db_pool_max_size"
                raise ValueError(msg)
        return self
