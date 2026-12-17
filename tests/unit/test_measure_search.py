"""F-93: the helpers of the search measurement (no database)."""

import json

import pytest

from lease_rag.dev import loadgen, measure_search


def test_percentile_is_the_nearest_rank() -> None:
    values = [float(n) for n in range(1, 21)]
    assert measure_search.percentile(values, 0.5) == 10.0
    assert measure_search.percentile(values, 0.95) == 19.0
    assert measure_search.percentile([7.0], 0.95) == 7.0
    # 30 values: rank ceil(28.5) = 29, not round(28.5) = 28 (review of #22).
    thirty = [float(n) for n in range(1, 31)]
    assert measure_search.percentile(thirty, 0.95) == 29.0
    assert measure_search.percentile([float(n) for n in range(1, 41)], 0.95) == 38.0


def test_queries_name_generated_values() -> None:
    assert measure_search.query("rare", 0, 1000) == loadgen.number_of(1)
    assert loadgen.number_of(1) in measure_search.query("number", 0, 1000)
    assert loadgen.lessee_of(1) in measure_search.query("name", 0, 1000)
    assert measure_search.query("clause", 1, 1000) == measure_search.query("clause", 2, 1000)
    assert measure_search.query("common", 1, 1000) != measure_search.query("clause", 1, 1000)
    # The step moves through the contracts and stays inside them.
    assert measure_search.query("rare", 1, 5) == loadgen.number_of(5)


def test_plan_facts_read_time_index_use_and_buffers() -> None:
    plan = [
        {
            "Execution Time": 12.5,
            "Plan": {
                "Node Type": "Limit",
                "Shared Hit Blocks": 40,
                "Shared Read Blocks": 2,
                "Plans": [
                    {
                        "Node Type": "Bitmap Heap Scan",
                        "Relation Name": "contract_chunks",
                        "Plans": [
                            {
                                "Node Type": "Bitmap Index Scan",
                                "Index Name": measure_search.GIN_INDEX,
                            }
                        ],
                    }
                ],
            },
        }
    ]
    assert measure_search.plan_facts(json.dumps(plan)) == {
        "ms": 12.5,
        "gin": True,
        "seq_scan": False,
        "buffers_hit": 40,
        "buffers_read": 2,
    }
    plan[0]["Plan"]["Plans"] = [{"Node Type": "Seq Scan", "Relation Name": "contract_chunks"}]  # type: ignore[index]
    facts = measure_search.plan_facts(plan)
    assert (facts["gin"], facts["seq_scan"]) == (False, True)


def test_the_table_is_markdown() -> None:
    assert measure_search.table(("a", "b"), [("1", "2")]) == "| a | b |\n|---|---|\n| 1 | 2 |\n"


def test_the_measurement_runs_only_in_development(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LEASE_ENVIRONMENT", "production")
    assert measure_search.main([]) == 2
    assert "refused" in capsys.readouterr().err


def test_generated_text_is_repeatable_and_names_its_contract() -> None:
    import random

    first = loadgen.chunk_text(random.Random("7:3"), 3, 1)  # noqa: S311
    again = loadgen.chunk_text(random.Random("7:3"), 3, 1)  # noqa: S311
    assert first == again
    assert len(first.split()) >= loadgen.WORDS_PER_CHUNK
    assert loadgen.number_of(3) == "PERF-00003"
