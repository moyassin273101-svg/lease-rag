"""Which chat model the API uses (P-17, ADR-0014, docs/design/phase7-plan.md section 3).

Read from the environment (``LEASE_`` prefix):

- ``LEASE_LLM_PROVIDER``: ``openai_compatible`` (one hosted OpenAI-compatible endpoint) or
  ``fake`` (deterministic, no model, no network; development and test only, and the only one
  CI uses). ``none`` (the default): the chat answers 503 and no model is called.
- ``LEASE_LLM_BASE_URL``: ``https://host[/path]`` of the endpoint (``…/chat/completions`` is
  appended). The presets (Gemini, OpenRouter, xAI) are documented, not built in.
- ``LEASE_LLM_MODEL``: the provider's model name.
- ``LEASE_LLM_API_KEY``: the key, from an environment secret only; never in code, compose files,
  logs, errors or the repository.
- ``LEASE_LLM_TIMEOUT_SECONDS`` (≤ 60, ADR-0010), ``LEASE_LLM_MAX_TOKENS`` (answer length).
- ``LEASE_LLM_ZERO_DATA_RETENTION``: only ``true`` is accepted. Every OpenRouter request asks for
  providers that neither collect nor retain the data; ``false`` stops the process at start
  instead of being ignored (CodeRabbit #29, CWE-693).

Data rule (ADR-0014, HANDOFF §4): a hosted model receives synthetic data only until OPEN-7 is
approved in writing; free tiers that train on inputs are not allowed.
"""

from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from lease_rag.ports.llm import ChatModel
from lease_rag.providers.fake import E2E_TOOL_QUESTIONS, FakeProvider, FakeToolProvider
from lease_rag.providers.openai_compatible import OpenAICompatibleLLM


class ChatModelSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LEASE_", extra="ignore", frozen=True)

    environment: Literal["development", "test", "staging", "production"] = "production"
    # fake_tools (P-19): the tool-calling double of the e2e stack; development and test only.
    llm_provider: Literal["none", "fake", "fake_tools", "openai_compatible"] = "none"
    llm_base_url: str | None = Field(default=None, max_length=300)
    llm_model: str | None = Field(default=None, min_length=1, max_length=200)
    llm_api_key: SecretStr | None = None
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=60)
    llm_max_tokens: int = Field(default=600, ge=16, le=4_000)
    # P-19: native tool calling (the agentic chat). False for a model without it.
    llm_tools: bool = True
    # Must stay true (checked below): the privacy constraints cannot be switched off (ADR-0014).
    llm_zero_data_retention: bool = True

    @field_validator("llm_base_url", "llm_model", "llm_api_key", mode="before")
    @classmethod
    def _unset_when_empty(cls, value: object) -> object:
        # compose passes "${LEASE_LLM_MODEL:-}": an unset variable arrives as "" and means unset
        # (P-19: the e2e API refused to start on an empty model name).
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not self.llm_zero_data_retention:
            msg = "llm_zero_data_retention cannot be switched off"
            raise ValueError(msg)
        fakes = ("fake", "fake_tools")
        if self.llm_provider in fakes and self.environment not in ("development", "test"):
            msg = f"llm_provider '{self.llm_provider}' is allowed only in development and test"
            raise ValueError(msg)
        if self.llm_provider == "openai_compatible":
            if self.llm_base_url is None or self.llm_model is None or self.llm_api_key is None:
                msg = "llm_provider 'openai_compatible' needs llm_base_url, llm_model, llm_api_key"
                raise ValueError(msg)
            if not self.llm_api_key.get_secret_value().strip():
                msg = "llm_api_key is empty"
                raise ValueError(msg)
        return self


def build_chat_model(settings: ChatModelSettings) -> ChatModel | None:
    """The configured chat model, or None when the chat is switched off."""
    if settings.llm_provider == "fake":
        return FakeProvider()
    if settings.llm_provider == "fake_tools":
        return FakeToolProvider(by_question=E2E_TOOL_QUESTIONS)
    if settings.llm_provider == "openai_compatible":
        assert settings.llm_base_url is not None  # noqa: S101 (checked by the validator)
        assert settings.llm_model is not None  # noqa: S101
        assert settings.llm_api_key is not None  # noqa: S101
        return OpenAICompatibleLLM(
            settings.llm_base_url,
            settings.llm_api_key.get_secret_value(),
            settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
            tools=settings.llm_tools,
        )
    return None
