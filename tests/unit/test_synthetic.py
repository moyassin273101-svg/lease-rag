"""The synthetic contract generator and the development register CLI refuse outside development;
the generator is deterministic and its fixtures in the repository are its own output."""

import hashlib
from datetime import date
from pathlib import Path

import pytest

from lease_rag.dev import synthetic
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
    assert register.main(["file.pdf"]) == 2
    monkeypatch.setenv("LEASE_ENVIRONMENT", "development")
    assert register.main([]) == 2  # no file named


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
    item, etag, source_path, _, modified_by, sha = register.source_values(path, digest)
    assert (item, source_path) == ("dev:syn-001-text", "/dev/synthetic/syn-001-text.pdf")
    assert (etag, sha) == (digest.hex()[:32], digest)
    assert modified_by.endswith(".invalid")
