"""The retrieval evaluation: the question set and the recall@k arithmetic (no database)."""

import asyncio
from pathlib import Path

import pytest

from lease_rag.dev import evaluation
from lease_rag.dev.evaluation import (
    Question,
    build_questions,
    evaluate,
    paraphrase_questions,
    provisional_number,
    write_contracts,
)
from lease_rag.dev.synthetic import build_set


def test_the_default_set_has_more_than_forty_questions_of_both_families() -> None:
    contracts = build_set(12, 7)
    questions = build_questions(contracts, 3)
    assert len(questions) == 48
    assert {q.family for q in questions} == {"lookup", "clause"}
    assert sum(q.family == "lookup" for q in questions) == 24
    # Every third contract, and every fifth (handwritten-style), is scanned: 6 of 12.
    assert sum(q.kind == "scanned" for q in questions) == 24
    assert {q.contract_key for q in questions} == {c.key for c in contracts}
    assert {q.page for q in questions} == {1, 2, 3}
    assert len({q.text for q in questions}) == 48
    assert build_questions(contracts, 0)[0].kind == "text"


def test_the_paraphrase_set_names_no_number_and_one_contract_per_question() -> None:
    contracts = build_set(12, 7)
    questions = paraphrase_questions(contracts, 3)
    assert len(questions) == 20
    assert {q.family for q in questions} == {"paraphrase"}
    assert {q.page for q in questions} == {2, 3}
    assert len({q.text for q in questions}) == 20
    lessees = [next(f.value for f in c.fields if f.name == "lessee_name") for c in contracts]
    for q in questions:
        contract = next(c for c in contracts if c.key == q.contract_key)
        assert contract.contract_number not in q.text
        lessee = next(f.value for f in contract.fields if f.name == "lessee_name")
        assert lessee in q.text
        assert lessees.count(lessee) == 1  # the lessee names exactly one contract
    # The same rule for scanned contracts as the other families.
    scanned = {q.contract_key for q in build_questions(contracts, 3) if q.kind == "scanned"}
    assert all((q.kind == "scanned") == (q.contract_key in scanned) for q in questions)
    assert paraphrase_questions(contracts[:0], 3) == []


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


def test_a_file_name_always_carries_the_same_bytes(tmp_path: Path) -> None:
    """The register tool takes the file name as the source item: the same name with other
    bytes would be a new version of a contract whose number the evaluation cannot know."""
    contracts = build_set(3, 7)
    first = write_contracts(tmp_path, contracts, 7, 3)
    names = sorted(path.name for path in first.values())
    assert names == [
        "syn-001-s7-v2-text.pdf",
        "syn-002-s7-v2-text.pdf",
        "syn-003-s7-v2-scanned.pdf",
    ]
    assert provisional_number(first["syn-001"]).startswith("DOC-")
    assert len(provisional_number(first["syn-001"])) == 20
    other = tmp_path / "other"
    other.mkdir()
    all_text = write_contracts(other, contracts, 7, 0)
    assert all_text["syn-003"].name == "syn-003-s7-v2-text.pdf"  # other bytes, other name
    assert all_text["syn-001"].read_bytes() == first["syn-001"].read_bytes()


def test_the_command_refuses_outside_development(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LEASE_ENVIRONMENT", "production")
    assert evaluation.main([]) == 2
    assert "development" in capsys.readouterr().err
