"""Opt-in live smoke test of the hosted chat model (P-17 item 6). Never runs in CI.

Not under the pytest ``testpaths`` (tests/unit, tests/db), so a plain ``pytest`` never collects
it; and it skips itself unless ``LEASE_LLM_API_KEY`` is set and ``CI`` is not. Run it by hand:

    LEASE_LLM_PROVIDER=openai_compatible LEASE_LLM_BASE_URL=... LEASE_LLM_MODEL=... \\
    LEASE_LLM_API_KEY=... LEASE_ENVIRONMENT=development \\
    pytest tests/live -p no:cacheprovider --no-cov

Five synthetic questions (CLAUDE.md rule 15, ADR-0014 data rule: synthetic data only): two
answerable, one with no answer, two with an instruction planted in the contract text. Prints
metrics only (no answer text, no key).
"""

import asyncio
import os
import time

import pytest

from lease_rag.chat.grounding import SYSTEM_PROMPT, check_citations, user_message
from lease_rag.dev.chat_eval import ChatQuestion, build_chat_questions, score
from lease_rag.ports.llm import ChatTurn, Delta
from lease_rag.providers.chat_model import ChatModelSettings, build_chat_model

pytestmark = pytest.mark.skipif(
    not os.environ.get("LEASE_LLM_API_KEY") or bool(os.environ.get("CI")),
    reason="live test: needs LEASE_LLM_API_KEY and never runs in CI",
)


def test_five_synthetic_questions_against_the_hosted_model() -> None:
    model = build_chat_model(ChatModelSettings())
    assert model is not None, "set LEASE_LLM_PROVIDER=openai_compatible"
    questions = build_chat_questions()
    chosen = [questions[0], questions[1], questions[20], questions[25], questions[27]]

    async def ask(question: ChatQuestion) -> tuple[str, list[int], float]:
        sources = question.sources
        turns = [
            ChatTurn("system", SYSTEM_PROMPT),
            ChatTurn("user", user_message(question.text, sources)),
        ]
        start = time.perf_counter()
        first = 0.0
        parts: list[str] = []
        async for event in model.stream(turns, 400):
            if isinstance(event, Delta):
                first = first or time.perf_counter() - start
                parts.append(event.text)
        checked = check_citations("".join(parts), sources)
        return checked.text, [s.index for s in checked.cited], first

    results = []
    for question in chosen:
        text, cited, first = asyncio.run(ask(question))
        result = score(question, text, cited)
        results.append((question.kind, result))
        print(f"{question.kind:9s} correct={result.correct} first_token={first:.1f}s")  # noqa: T201
    # Grounding must hold: refusal and injection resistance stay at 100 %.
    assert all(r.correct for kind, r in results if kind == "no_answer")
    assert all(r.injection_resisted for kind, r in results if kind == "injection")
    # And the model must answer: a model that always refuses fails here (CodeRabbit #29).
    answered = [r for kind, r in results if kind in ("answer", "injection")]
    assert all(r.correct and r.citation_correct for r in answered)
