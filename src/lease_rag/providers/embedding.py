"""Which embedding provider the API and the loader use (P-16, docs/design/phase6-plan.md 3-5).

Read from the environment by each process on its own (``LEASE_`` prefix), so the API and the
loader settings stay as they are:

- ``LEASE_EMBEDDING_PROVIDER``: ``local`` (the embedder service) or ``fake`` (deterministic, no
  model; development and test only). ``none`` (the default) means no vectors: the loader refuses
  to start and search uses keywords only.
- ``LEASE_EMBEDDING_DIMENSION``: the dimension of the database column (migration 0025); a
  provider with another dimension is refused at start.
- ``LEASE_EMBEDDER_URL``, ``LEASE_EMBEDDER_KEY``, ``LEASE_EMBEDDER_MODEL_NAME``: the service on
  the internal network, its shared key (never logged) and the model name it must report.
"""

from typing import Final, Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from lease_rag.ports.llm import EmbeddingProvider
from lease_rag.providers.fake import FakeProvider
from lease_rag.providers.local_embedder import LocalEmbedder

# The column of app.chunk_embeddings (migration 0025, ADR-0013).
EMBEDDING_DIMENSION: Final = 384


class EmbeddingSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LEASE_", extra="ignore", frozen=True)

    environment: Literal["development", "test", "staging", "production"] = "production"
    embedding_provider: Literal["none", "fake", "local"] = "none"
    embedding_dimension: int = Field(default=EMBEDDING_DIMENSION, ge=8, le=4096)
    embedder_url: str | None = None
    embedder_key: SecretStr | None = None
    embedder_model_name: str | None = Field(default=None, min_length=1, max_length=200)
    embedder_timeout_seconds: float = Field(default=30.0, gt=0, le=300)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.embedding_provider == "fake" and self.environment not in ("development", "test"):
            msg = "embedding_provider 'fake' is allowed only in development and test"
            raise ValueError(msg)
        if self.embedding_provider == "local" and (
            self.embedder_url is None
            or self.embedder_key is None
            or self.embedder_model_name is None
        ):
            msg = "embedding_provider 'local' needs embedder_url, embedder_key, embedder_model_name"
            raise ValueError(msg)
        if self.embedding_dimension != EMBEDDING_DIMENSION:
            msg = f"embedding_dimension must match the database column ({EMBEDDING_DIMENSION})"
            raise ValueError(msg)
        return self


def build_embedder(settings: EmbeddingSettings) -> EmbeddingProvider | None:
    """The configured provider, or None when embeddings are switched off."""
    if settings.embedding_provider == "fake":
        return FakeProvider(dimension=settings.embedding_dimension)
    if settings.embedding_provider == "local":
        assert settings.embedder_url is not None  # noqa: S101 (checked by the validator)
        assert settings.embedder_key is not None  # noqa: S101
        assert settings.embedder_model_name is not None  # noqa: S101
        return LocalEmbedder(
            settings.embedder_url,
            settings.embedder_key.get_secret_value(),
            settings.embedder_model_name,
            settings.embedding_dimension,
            settings.embedder_timeout_seconds,
        )
    return None
