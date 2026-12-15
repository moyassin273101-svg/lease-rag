"""The provider ports and the fake provider: chosen by configuration, never outside dev/test."""

import asyncio
import math

import pytest
from pydantic import ValidationError

from lease_rag.config import Settings
from lease_rag.ports.llm import AnswerProvider, Citation, EmbeddingProvider, Passage
from lease_rag.providers import ProviderNotConfigured, answer_provider, embedding_provider
from lease_rag.providers.fake import FAKE_DIMENSION, FakeProvider


def test_no_provider_is_the_default() -> None:
    settings = Settings()
    assert settings.llm_provider == "none"
    with pytest.raises(ProviderNotConfigured):
        embedding_provider(settings)
    with pytest.raises(ProviderNotConfigured):
        answer_provider(settings)


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_the_fake_provider_is_refused_outside_development(environment: str) -> None:
    with pytest.raises(ValidationError):
        Settings(environment=environment, llm_provider="fake")


def test_an_unknown_provider_is_refused() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="development", llm_provider="hosted")


def test_configuration_chooses_the_fake_provider() -> None:
    settings = Settings(environment="development", llm_provider="fake")
    embeddings, answers = embedding_provider(settings), answer_provider(settings)
    assert isinstance(embeddings, EmbeddingProvider)
    assert isinstance(answers, AnswerProvider)
    assert (embeddings.name, embeddings.dimension) == ("fake", FAKE_DIMENSION)


def test_fake_embeddings_are_deterministic_unit_vectors() -> None:
    provider = FakeProvider()
    first, same, other, empty = asyncio.run(
        provider.embed(["عقد إيجار الوحدة", "عقد ايجار وحده", "صيانة المبنى", ""])
    )
    assert first == same  # the search normalization applies
    assert first != other
    assert len(first) == FAKE_DIMENSION
    assert math.isclose(sum(v * v for v in first), 1.0)
    assert empty == [0.0] * FAKE_DIMENSION


def test_the_fake_answer_quotes_the_first_matching_passage_with_its_citation() -> None:
    passages = [
        Passage("SYN-0001", 1, "بيانات الأطراف"),
        Passage("SYN-0001", 2, "الصيانة على المؤجر"),
        Passage("SYN-0002", 2, "الصيانة على المستأجر"),
    ]
    answer = asyncio.run(FakeProvider().answer("من يتحمل الصيانة؟", passages))
    assert answer.status == "answered"
    assert answer.text == "الصيانة على المؤجر"
    assert answer.citations == (Citation("SYN-0001", 2),)


def test_the_fake_answer_says_when_nothing_matches() -> None:
    answer = asyncio.run(FakeProvider().answer("الصيانة", [Passage("SYN-0001", 1, "الأطراف")]))
    assert (answer.status, answer.text, answer.citations) == ("no_evidence", "", ())
    assert asyncio.run(FakeProvider().answer("الصيانة", [])).status == "no_evidence"
