"""Start the embedder: ``python -m lease_rag.embedder`` (embedder image only)."""

from pathlib import Path
from typing import Literal

import uvicorn
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from lease_rag.embedder.app import create_app
from lease_rag.log import configure_logging


class EmbedderSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LEASE_EMBEDDER_", extra="ignore", frozen=True)

    key: SecretStr
    model_dir: Path = Path("/model")
    model_name: str = Field(min_length=1, max_length=200)
    query_prefix: str = ""
    passage_prefix: str = ""
    host: str = "0.0.0.0"  # noqa: S104 (the container's internal network only, no published port)
    port: int = Field(default=8090, ge=1, le=65535)
    threads: int = Field(default=4, ge=1, le=64)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


def main() -> None:
    from lease_rag.embedder.model import SentenceTransformerEncoder

    settings = EmbedderSettings()
    configure_logging(settings.log_level)
    encoder = SentenceTransformerEncoder(
        settings.model_dir,
        settings.model_name,
        settings.query_prefix,
        settings.passage_prefix,
        settings.threads,
    )
    app = create_app(encoder, settings.key.get_secret_value())
    uvicorn.run(app, host=settings.host, port=settings.port, access_log=False, ws="none", workers=1)


if __name__ == "__main__":
    main()
