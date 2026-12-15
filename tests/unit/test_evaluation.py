"""The retrieval evaluation: the question set and the recall@k arithmetic (no database)."""

import asyncio

import pytest

from lease_rag.dev import evaluation
from lease_rag.dev.evaluation import Question, build_questions, evaluate
from lease_rag.dev.synthetic import build_set


def test_the_default_set_has_more_than_forty_questions_of_both_families() -> None:
    contracts = build_set(12, 7)
    questions = build_questions(contracts, 3)
    assert len(questions) == 48
    assert {q.family for q in questions} == {"lookup", "clause"}
    assert sum(q.family == "lookup" for q in questions) == 24
    assert sum(q.kind == "scanned" for q in questions) == 16
    assert {q.contract_key for q in questions} == {c.key for c in contracts}
    assert {q.page for q in questions} == {1, 2, 3}
    assert len({q.text for q in questions}) == 48
    assert build_questions(contracts, 0)[0].kind == "text"


def question(key: str, page: int, family: str = "lookup", kind: str = "text") -> Question:
    return Question(family, kind, f"{key}:{page}", key, page)


def test_recall_counts_the_expected_contract_and_page_within_k() -> None:
    answers = {
        "a:1": [("N-A", 1)],  # rank 1
        "b:2": [("N-A", 2), ("N-B", 1), ("N-B", 2)],  # rank 3: contract AND page
        "c:1": [("N-A", 1)] * 10,  # never
        "d:3": [],  # nothing
    }
    asked: list[tuple[str, int]] = []

    async def search(text: str, limit: int) -> list[tuple[str, int]]:
        asked.append((text, limit))
        return answers[text]

    questions = [
        question("a", 1),
        question("b", 2, family="clause"),
        question("c", 1, kind="scanned"),
        question("d", 3, family="clause", kind="scanned"),
    ]
    numbers = {key: f"N-{key.upper()}" for key in "abcd"}
    report = asyncio.run(evaluate(search, questions, numbers))
    assert asked == [(q.text, 10) for q in questions]
    assert report.recall("all", 1) == 0.25
    assert report.recall("all", 3) == 0.5
    assert report.recall("all", 10) == 0.5
    assert report.recall("lookup", 1) == 0.5
    assert report.recall("clause", 1) == 0.0
    assert report.recall("clause", 3) == 0.5
    assert report.recall("text-layer contracts", 5) == 1.0
    assert report.recall("scanned contracts (OCR)", 10) == 0.0
    assert report.markdown().splitlines()[:3] == [
        "| Questions | n | recall@1 | recall@3 | recall@5 | recall@10 |",
        "|---|---|---|---|---|---|",
        "| all | 4 | 0.25 | 0.50 | 0.50 | 0.50 |",
    ]


def test_a_group_without_questions_has_no_row(capsys: pytest.CaptureFixture[str]) -> None:
    async def search(text: str, limit: int) -> list[tuple[str, int]]:
        return []

    report = asyncio.run(evaluate(search, [question("a", 1)], {"a": "N"}, show_misses=True))
    assert [row[0] for row in report.rows] == ["all", "lookup", "text-layer contracts"]
    assert capsys.readouterr().out == "miss: text page 1: a:1\n"


def test_the_command_refuses_outside_development(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LEASE_ENVIRONMENT", "production")
    assert evaluation.main([]) == 2
    assert "development" in capsys.readouterr().err
