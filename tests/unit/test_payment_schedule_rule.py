"""No payment schedule is extracted: a question about payments due gets one fixed sentence
(2026-12-23). Grounding still drops any other uncited text."""

from lease_rag.chat.grounding import (
    NO_INFORMATION,
    NO_PAYMENT_SCHEDULE,
    TOOLS_SYSTEM_PROMPT,
    CitationStream,
    check_citations,
)


def test_the_tools_prompt_answers_payments_due_without_a_tool() -> None:
    rule = next(line for line in TOOLS_SYSTEM_PROMPT.splitlines() if line.startswith("9."))
    assert "جداول الدفعات" in rule
    assert "فلا تستدع أي أداة" in rule
    assert NO_PAYMENT_SCHEDULE in TOOLS_SYSTEM_PROMPT


def test_the_fixed_sentence_passes_without_a_citation() -> None:
    out = CitationStream([])
    sent = out.feed(NO_PAYMENT_SCHEDULE[:20]) + out.feed(NO_PAYMENT_SCHEDULE[20:])
    rest, cited = out.finish()
    assert (sent + rest, cited) == (NO_PAYMENT_SCHEDULE, ())
    assert check_citations(NO_PAYMENT_SCHEDULE, []).text == NO_PAYMENT_SCHEDULE


def test_any_other_uncited_text_is_still_replaced() -> None:
    for answer in (
        NO_PAYMENT_SCHEDULE + " المجموع 5000 ريال.",
        "المبالغ المستحقة خلال 30 يوما هي 5000 ريال.",
    ):
        out = CitationStream([])
        sent = out.feed(answer)
        rest, cited = out.finish()
        assert sent + rest == NO_INFORMATION
        assert cited == ()
