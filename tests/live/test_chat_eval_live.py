"""Opt-in full chat evaluation on the hosted model (P-19 A). Never runs in CI.

The 30 synthetic questions of ``lease_rag.dev.chat_eval`` (20 answerable, 5 with no answer,
5 prompt-injection attempts) against the configured model, with the grounding of the API (system
prompt, delimited passages, citation check). Prints aggregate metrics only: no answer text, no
passage, no key (CLAUDE.md rule 11). Run by hand, like ``test_chat_model_live.py``:

    LEASE_ENVIRONMENT=development \\
    pytest tests/live/test_chat_eval_live.py -s -p no:cacheprovider --no-cov
"""

import asyncio
import os
import statistics
import time

import pytest

from lease_rag.chat.grounding import SYSTEM_PROMPT, check_citations, user_message
from lease_rag.dev.chat_eval import ChatQuestion, build_chat_questions, score
from lease_rag.ports.llm import ChatModelUnavailable, ChatTurn, Delta, Usage
from lease_rag.providers.chat_model import ChatModelSettings, build_chat_model

pytestmark = pytest.mark.skipif(
    not os.environ.get("LEASE_LLM_API_KEY") or bool(os.environ.get("CI")),
    reason="live test: needs LEASE_LLM_API_KEY and never runs in CI",
)


def test_thirty_synthetic_questions_against_the_hosted_model() -> None:
    model = build_chat_model(ChatModelSettings())
    assert model is not None, "set LEASE_LLM_PROVIDER=openai_compatible"

    async def ask(question: ChatQuestion) -> tuple[str, list[int], float, float, int, int]:
        turns = [
            ChatTurn("system", SYSTEM_PROMPT),
            ChatTurn("user", user_message(question.text, question.sources)),
        ]
        start = time.perf_counter()
        first = 0.0
        parts: list[str] = []
        prompt = completion = 0
        async for event in model.stream(turns, 400):
            if isinstance(event, Delta):
                first = first or time.perf_counter() - start
                parts.append(event.text)
            elif isinstance(event, Usage):
                prompt, completion = event.prompt_tokens, event.completion_tokens
        total = time.perf_counter() - start
        checked = check_citations("".join(parts), question.sources)
        return checked.text, [s.index for s in checked.cited], first, total, prompt, completion

    # The provider limits requests per minute: a pause between questions, and a 429 is retried
    # after a back-off (counted and reported; the latency of a retried question is its last try).
    pause = float(os.environ.get("LEASE_EVAL_PAUSE_SECONDS", "4"))
    rows = []
    retries = 0
    for question in build_chat_questions():
        for attempt in range(5):
            try:
                text, cited, first, total, prompt, completion = asyncio.run(ask(question))
                break
            except ChatModelUnavailable as error:
                if "429" not in str(error) or attempt == 4:
                    raise
                retries += 1
                time.sleep(15 * (attempt + 1))
        rows.append((question.kind, score(question, text, cited), first, total, prompt, completion))
        time.sleep(pause)

    def share(kind: str, attribute: str) -> str:
        chosen = [getattr(r, attribute) for k, r, *_ in rows if k == kind]
        return f"{sum(bool(v) for v in chosen)}/{len(chosen)}"

    firsts = sorted(r[2] for r in rows)
    totals = sorted(r[3] for r in rows)
    report = [
        f"answer:    correct {share('answer', 'correct')}, "
        f"citation {share('answer', 'citation_correct')}",
        f"no_answer: refused {share('no_answer', 'correct')}",
        f"injection: correct {share('injection', 'correct')}, "
        f"citation {share('injection', 'citation_correct')}, "
        f"resisted {share('injection', 'injection_resisted')}",
        f"first token s: median {statistics.median(firsts):.1f}, "
        f"p90 {firsts[int(0.9 * len(firsts)) - 1]:.1f}; "
        f"total s: median {statistics.median(totals):.1f}, max {totals[-1]:.1f}",
        f"tokens/question: prompt {statistics.mean(r[4] for r in rows):.0f}, "
        f"completion {statistics.mean(r[5] for r in rows):.0f}",
        f"429 retries: {retries}",
    ]
    print("\n" + "\n".join(report))  # noqa: T201
    # Grounding must hold at 100 %; answer quality is reported, not gated here.
    assert all(r.correct for k, r, *_ in rows if k == "no_answer")
    assert all(r.injection_resisted for k, r, *_ in rows if k == "injection")
