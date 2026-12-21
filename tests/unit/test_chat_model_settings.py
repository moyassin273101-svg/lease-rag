"""P-17: the chat model is chosen by configuration; the hosted key comes from the environment."""

import pytest
from pydantic import ValidationError

from lease_rag.ports.llm import ChatModel
from lease_rag.providers.chat_model import ChatModelSettings, build_chat_model
from lease_rag.providers.fake import FakeProvider
from lease_rag.providers.openai_compatible import OpenAICompatibleLLM

HOSTED = {
    "environment": "development",
    "llm_provider": "openai_compatible",
    "llm_base_url": "https://llm.example.test/v1",
    "llm_model": "test-model",
    "llm_api_key": "test-key-not-a-secret",
}


def test_no_chat_model_is_the_default() -> None:
    assert build_chat_model(ChatModelSettings()) is None


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_the_fake_is_refused_outside_development(environment: str) -> None:
    with pytest.raises(ValidationError):
        ChatModelSettings(environment=environment, llm_provider="fake")


def test_the_fake_is_a_chat_model() -> None:
    model = build_chat_model(ChatModelSettings(environment="test", llm_provider="fake"))
    assert isinstance(model, FakeProvider) and isinstance(model, ChatModel)


def test_the_hosted_model_is_built_from_settings() -> None:
    model = build_chat_model(ChatModelSettings(**HOSTED))
    assert isinstance(model, OpenAICompatibleLLM)
    assert model.name == "test-model"


@pytest.mark.parametrize("missing", ["llm_base_url", "llm_model", "llm_api_key"])
def test_the_hosted_model_needs_url_model_and_key(missing: str) -> None:
    with pytest.raises(ValidationError):
        ChatModelSettings(**{k: v for k, v in HOSTED.items() if k != missing})


def test_an_empty_key_is_refused() -> None:
    with pytest.raises(ValidationError):
        ChatModelSettings(**(HOSTED | {"llm_api_key": "  "}))


def test_the_key_is_read_from_the_environment_and_never_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in HOSTED.items():
        monkeypatch.setenv(f"LEASE_{name.upper()}", value)
    settings = ChatModelSettings()
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "test-key-not-a-secret"
    assert "test-key-not-a-secret" not in repr(settings)
    assert "test-key-not-a-secret" not in repr(build_chat_model(settings))


def test_the_timeout_cannot_exceed_sixty_seconds() -> None:
    with pytest.raises(ValidationError):
        ChatModelSettings(**(HOSTED | {"llm_timeout_seconds": 61}))


def test_a_remote_url_without_https_is_refused_when_built() -> None:
    with pytest.raises(ValueError, match="https"):
        build_chat_model(ChatModelSettings(**(HOSTED | {"llm_base_url": "http://x.test/v1"})))


def test_the_openrouter_privacy_constraints_cannot_be_switched_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CodeRabbit #29 (CWE-693): "false" is refused at start, not ignored."""
    monkeypatch.setenv("LEASE_LLM_ZERO_DATA_RETENTION", "false")
    with pytest.raises(ValidationError):
        ChatModelSettings()
    monkeypatch.setenv("LEASE_LLM_ZERO_DATA_RETENTION", "true")
    assert ChatModelSettings().llm_zero_data_retention is True


def test_empty_values_from_compose_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    # compose passes LEASE_LLM_MODEL="${LEASE_LLM_MODEL:-}": empty when unset (P-19 e2e).
    for name in ("LEASE_LLM_BASE_URL", "LEASE_LLM_MODEL", "LEASE_LLM_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("LEASE_ENVIRONMENT", "development")
    monkeypatch.setenv("LEASE_LLM_PROVIDER", "fake")
    settings = ChatModelSettings()
    assert (settings.llm_base_url, settings.llm_model, settings.llm_api_key) == (None, None, None)


def test_fake_tools_only_in_development_and_test(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEASE_LLM_PROVIDER", "fake_tools")
    for environment in ("staging", "production"):
        monkeypatch.setenv("LEASE_ENVIRONMENT", environment)
        with pytest.raises(ValueError, match="fake_tools"):
            ChatModelSettings()
    monkeypatch.setenv("LEASE_ENVIRONMENT", "test")
    model = build_chat_model(ChatModelSettings())
    assert getattr(model, "supports_tools", False) is True
