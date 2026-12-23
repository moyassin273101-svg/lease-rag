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
