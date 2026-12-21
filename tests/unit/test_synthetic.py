"""The synthetic contract generator and the development register CLI refuse outside development;
the generator is deterministic and its fixtures in the repository are its own output."""

import hashlib
from datetime import date, timedelta
from pathlib import Path

import pytest

from lease_rag.dev import synthetic
from lease_rag.dev import synthetic_words as w
from lease_rag.ingestion import register

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic"


def test_generator_refuses_outside_development(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(synthetic.NotDevelopment):
        synthetic.require_development()
    assert synthetic.main(["--out", str(tmp_path / "out")]) == 2
    assert not (tmp_path / "out").exists()
    monkeypatch.setenv("LEASE_ENVIRONMENT", "production")
    assert synthetic.main(["--out", str(tmp_path / "out")]) == 2


def test_register_refuses_outside_development(monkeypatch: pytest.MonkeyPatch) -> None:
    assert register.main(["--item", "dev:a", "file.pdf"]) == 2
    monkeypatch.setenv("LEASE_ENVIRONMENT", "development")
    assert register.main([]) == 2  # no file named
    assert register.main(["file.pdf"]) == 2  # F-90: no item ID, and none is taken from the name


def test_register_arguments_name_an_item_for_every_file() -> None:
    parse = register.parse_arguments
    assert parse(["--item", "dev:a", "a.pdf", "--item", "dev:b", "b.pdf"]) == [
        register.Submission("dev:a", Path("a.pdf")),
        register.Submission("dev:b", Path("b.pdf")),
    ]
    assert parse(["--item", "dev:a", "--replaces-etag", "abc", "a2.pdf"]) == [
        register.Submission("dev:a", Path("a2.pdf"), "abc")
    ]
    for bad in (
        [],
        ["a.pdf"],
        ["--item", "dev:a"],
        ["--item", "dev:a", "a.pdf", "b.pdf"],  # the second file has no item
        ["--item", "dev:a", "--item", "dev:b", "a.pdf"],
        ["--item", "", "a.pdf"],
        ["--item", "has space", "a.pdf"],
        ["--item", "dev:a", "--replaces-etag", "", "a.pdf"],
        ["--replaces-etag", "abc", "a.pdf"],
        ["--item", "dev:a", "a.pdf", "--item", "dev:a", "b.pdf"],  # one item twice
        ["--item", "dev:a", "--unknown", "a.pdf"],
        ["--item"],
    ):
        assert parse(bad) is None, bad


def test_hijri_dates_of_known_days() -> None:
    assert synthetic.to_hijri(date(2024, 7, 8)) == (1446, 1, 1)  # tabular calendar
    assert synthetic.to_hijri(date(2000, 1, 1)) == (1420, 9, 24)


def test_sets_are_deterministic_and_hold_renewal_pairs() -> None:
    first, second = synthetic.build_set(8, seed=7), synthetic.build_set(8, seed=7)
    assert first == second
    assert synthetic.build_set(8, seed=8) != first
    assert len({c.contract_number for c in first}) == 8
    renewals = [c for c in first if c.previous_contract_number]
    assert len(renewals) == 2
    for renewal in renewals:
        previous = first[first.index(renewal) - 1]
        assert renewal.previous_contract_number == previous.contract_number
        assert renewal.city_code == previous.city_code


def test_committed_fixtures_are_the_generator_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LEASE_ENVIRONMENT", "development")
    assert synthetic.main(["--out", str(tmp_path), "--count", "4", "--scanned-every", "3"]) == 0
    committed = sorted(p.name for p in FIXTURES.iterdir())
    assert sorted(p.name for p in tmp_path.iterdir()) == committed
    for name in committed:
        if name.endswith(".json"):
            # Text files: git may change line endings on checkout.
            assert (tmp_path / name).read_text(encoding="utf-8").split() == (
                FIXTURES / name
            ).read_text(encoding="utf-8").split(), name
        elif "text" in name:
            assert (
                hashlib.sha256((tmp_path / name).read_bytes()).digest()
                == hashlib.sha256((FIXTURES / name).read_bytes()).digest()
            ), name


def test_source_values_are_synthetic(tmp_path: Path) -> None:
    path = tmp_path / "syn-001-text.pdf"
    path.write_bytes(b"synthetic")
    digest = register.store(path, tmp_path)
    assert (tmp_path / f"{digest.hex()}.pdf").read_bytes() == b"synthetic"
    assert register.store(path, tmp_path) == digest  # stored once
    item, etag, source_path, _, modified_by, sha = register.source_values(
        "dev:item-7", path, digest
    )
    # The item ID is the caller's; the file name appears only in the synthetic path.
    assert (item, source_path) == ("dev:item-7", "/dev/synthetic/syn-001-text.pdf")
    assert (etag, sha) == (digest.hex()[:32], digest)
    assert etag == register.etag_of(digest)
    assert modified_by.endswith(".invalid")


# --- P-19 C: templates and realistic values ---------------------------------------------------


def test_amounts_in_words() -> None:
    assert synthetic.amount_in_words(48_000) == "ثمانية وأربعون ألف ريال"
    assert synthetic.amount_in_words(5_000) == "خمسة آلاف ريال"
    assert synthetic.amount_in_words(120_500) == "مائة وعشرون ألف وخمسمائة ريال"
    assert synthetic.amount_in_words(2_000) == "ألفان ريال"


def test_a_set_mixes_templates_terms_and_near_expiry() -> None:
    contracts = synthetic.build_set(24, 7)
    assert {c.template for c in contracts} == set(synthetic.TEMPLATES)
    assert any(c.handwritten for c in contracts)
    ends = [
        date.fromisoformat(next(f.value for f in c.fields if f.name == "end_date_gregorian"))
        for c in contracts
    ]
    reference = synthetic.REFERENCE_DATE
    assert any(end < reference for end in ends)  # expired
    assert any(end > reference + timedelta(days=365) for end in ends)  # well active
    assert any(reference < end <= reference + timedelta(days=90) for end in ends)  # near expiry
    rents = {int(next(f.value for f in c.fields if f.name == "annual_rent")) for c in contracts}
    assert len(rents) == len(contracts)


def test_topic_pages_point_at_the_text() -> None:
    for contract in synthetic.build_set(12, 7):
        for key, (title, _) in zip(w.CLAUSE_KEYS, w.CLAUSES, strict=True):
            page = contract.pages[contract.page_of(key) - 1]
            assert any(title in line for line in page), (contract.key, key)
        for truth in contract.fields:
            page = "\n".join(contract.pages[truth.page - 1])
            if truth.name.endswith("_gregorian"):
                assert truth.value.replace("-", "/") in page
            elif truth.name != "start_date_hijri":
                assert (
                    f"{int(truth.value):,}" in page
                    if truth.name == "annual_rent"
                    else (truth.value in page)
                )


def test_renewals_follow_the_previous_term() -> None:
    contracts = synthetic.build_set(12, 7)
    for position, contract in enumerate(contracts):
        if contract.previous_contract_number is None:
            continue
        previous = contracts[position - 1]

        def value(c: synthetic.SyntheticContract, name: str) -> str:
            return next(f.value for f in c.fields if f.name == name)

        assert date.fromisoformat(value(contract, "start_date_gregorian")) == date.fromisoformat(
            value(previous, "end_date_gregorian")
        ) + timedelta(days=1)
        assert int(value(contract, "annual_rent")) > int(value(previous, "annual_rent"))
