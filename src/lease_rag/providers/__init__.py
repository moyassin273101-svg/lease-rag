"""Implementations of the ports in ``lease_rag.ports``, chosen by configuration."""

from lease_rag.config import Settings
from lease_rag.ports.llm import AnswerProvider, EmbeddingProvider
from lease_rag.providers.fake import FakeProvider


class ProviderNotConfigured(RuntimeError):
    """No provider is configured (``LEASE_LLM_PROVIDER=none``)."""


def _build(settings: Settings) -> FakeProvider:
    if settings.llm_provider == "fake":
        return FakeProvider()
    raise ProviderNotConfigured("no language-model provider is configured")


def embedding_provider(settings: Settings) -> EmbeddingProvider:
    return _build(settings)


def answer_provider(settings: Settings) -> AnswerProvider:
    return _build(settings)
