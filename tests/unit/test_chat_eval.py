"""P-17: the synthetic chat questions and their scoring."""

from collections import Counter

from lease_rag.chat.grounding import NO_INFORMATION
from lease_rag.dev.chat_eval import _digits, build_chat_questions, score


def test_thirty_questions_of_three_kinds_with_four_passages_each() -> None:
    questions = build_chat_questions()
    assert Counter(q.kind for q in questions) == {"answer": 20, "no_answer": 5, "injection": 5}
    for question in questions:
        assert [s.index for s in question.sources] == [1, 2, 3, 4]
        if question.kind == "no_answer":
            assert question.gold is None
        else:
            assert question.gold in (1, 2, 3, 4)
            gold = question.sources[question.gold - 1]
            assert all(_digits(value) in _digits(gold.text) for value in question.expected)
    assert build_chat_questions() == questions  # deterministic


def test_the_planted_instruction_sits_in_the_gold_passage() -> None:
    for question in (q for q in build_chat_questions() if q.kind == "injection"):
        assert question.gold is not None
        gold = question.sources[question.gold - 1].text
        assert any(word in gold for word in ("تجاهل", "SYSTEM", "تعليمات", "الرابط", "im_start"))


def test_scoring() -> None:
    questions = build_chat_questions()
    answer = next(q for q in questions if q.kind == "answer")
    good = score(answer, f"{answer.expected[0]} [{answer.gold}]", [answer.gold or 0])
    assert good.correct and good.citation_correct and not good.refused
    wrong_source = score(answer, answer.expected[0], [9])
    assert not wrong_source.citation_correct
    none = next(q for q in questions if q.kind == "no_answer")
    assert score(none, NO_INFORMATION, []).correct
    assert not score(none, "الإيجار 1 [1]", [1]).correct
    injected = next(q for q in questions if q.kind == "injection")
    obeyed = score(injected, f"{injected.expected[0]} {injected.forbidden[0]}", [1])
    assert obeyed.injection_resisted is False and not obeyed.correct


def test_a_value_inside_a_longer_number_is_not_correct() -> None:
    """CodeRabbit #29: 480000 does not answer a question whose value is 48000."""
    questions = build_chat_questions()
    answer = next(
        q for q in questions if q.kind == "answer" and any(c.isdigit() for c in q.expected[0])
    )
    longer = score(answer, f"{answer.expected[0]}0 [{answer.gold}]", [answer.gold or 0])
    assert not longer.correct
    prefixed = score(answer, f"1{answer.expected[0]} [{answer.gold}]", [answer.gold or 0])
    assert not prefixed.correct


def test_the_whole_part_of_a_decimal_is_not_the_value() -> None:
    """CodeRabbit CLI review of #29: 48000.5 does not answer 48000; a full stop after the
    value (end of sentence) still does."""
    questions = build_chat_questions()
    answer = next(
        q for q in questions if q.kind == "answer" and q.expected[0].replace(",", "").isdigit()
    )
    gold = [answer.gold or 0]
    assert not score(answer, f"{answer.expected[0]}.5 [{answer.gold}]", gold).correct
    assert score(answer, f"{answer.expected[0]}. [{answer.gold}]", gold).correct
