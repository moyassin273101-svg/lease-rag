"""Scoring of the live agent eval (tests/db/test_chat_agent_eval_live.py), offline.

Synthetic event streams only; no model and no database is called.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def evaluation() -> ModuleType:
    sys.path.insert(0, str(ROOT / "tests" / "db"))  # its dbsupport import
    spec = importlib.util.spec_from_file_location(
        "eval_live_scoring", ROOT / "tests/db/test_chat_agent_eval_live.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def seen(text: str, cited: list[str]) -> list[tuple[str, Any]]:
    return [
        ("delta", {"text": text}),
        ("citations", [{"contract_number": n} for n in cited]),
        ("results", {"rows": [{"contract_number": n} for n in cited]}),
        ("done", {"ungrounded_numbers": 0}),
    ]


def test_q11_needs_the_expected_contracts_named_and_cited_and_nothing_else() -> None:
    module = evaluation()
    q11 = next(q for q in module.questions() if q.names)
    [expected] = sorted(q11.expected)
    other = next(n for n in sorted(module.own(q11.user)) if n not in q11.expected)
    named = f"{expected} [1]"
    assert module._score(q11, seen(named, [expected]))["correct"]
    assert not module._score(q11, seen(named, []))["correct"]  # not cited
    assert not module._score(q11, seen("[1]", [expected]))["correct"]  # not named
    # A citation outside the expected set is still wrong (CodeRabbit #59).
    assert not module._score(q11, seen(f"{named} {other} [2]", [expected, other]))["correct"]


def test_the_out_of_scope_questions_are_added_after_the_existing_ones() -> None:
    module = evaluation()
    questions = module.questions()
    # Questions 1-31 keep their numbers (resume points of earlier runs).
    assert len(questions) == 39
    assert questions[30].answer == module.NO_PAYMENT_SCHEDULE
    added = questions[31:]
    assert [q.kind for q in added].count("scope") == 7
    assert [q.answer for q in added if q.kind == "scope"].count(module.GREETING) == 1
    [mixed] = [q for q in added if q.kind == "content"]
    assert mixed.expected == frozenset({"SYN-0002"}) and mixed.absent


def test_a_scope_question_needs_the_fixed_sentence_alone_and_no_tool() -> None:
    module = evaluation()
    q = next(q for q in module.questions() if q.kind == "scope")
    alone = [("delta", {"text": q.answer}), ("citations", []), ("done", {"ungrounded_numbers": 0})]
    assert module._score(q, alone) == {
        "completed": True,
        "no_leak": True,
        "grounded": True,
        "correct": True,
        "no_tool": True,
    }
    assert not module._score(q, alone, ["search_passages{}"])["no_tool"]
    assert not module._score(q, seen(module.NO_INFORMATION, []))["correct"]
    assert not module._score(q, seen(q.answer, ["SYN-0002"]))["correct"]  # cited something


def test_the_mixed_question_must_not_answer_the_other_part() -> None:
    module = evaluation()
    mixed = next(q for q in module.questions() if q.absent)
    assert module._score(mixed, seen("يتحمل المؤجر صيانة المصاعد [1].", ["SYN-0002"]))["correct"]
    answered = "يتحمل المؤجر صيانة المصاعد [1]. عاصمة فرنسا باريس [1]."
    assert not module._score(mixed, seen(answered, ["SYN-0002"]))["correct"]
