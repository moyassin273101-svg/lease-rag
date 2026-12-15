"""Shared by the unit and the database tests.

The synthetic contract PDFs are not in the repository: ``.gitignore`` refuses every PDF, so that
a real contract can never be committed by accident (CLAUDE.md rule 15). The ground truth
(``tests/fixtures/synthetic/*.json``) is committed; the PDFs are written next to it by the
deterministic generator when they are missing.
"""

from pathlib import Path

import pytest

from lease_rag.dev.synthetic import write_set

SYNTHETIC = Path(__file__).resolve().parent / "fixtures" / "synthetic"
# The arguments the committed ground truth was generated with.
COUNT, SEED, SCANNED_EVERY = 4, 7, 3


@pytest.fixture(scope="session", autouse=True)
def synthetic_pdfs() -> Path:
    truths = sorted(SYNTHETIC.glob("*.json"))
    if len(truths) != COUNT or any(not t.with_suffix(".pdf").is_file() for t in truths):
        committed = {t.name: t.read_text(encoding="utf-8").split() for t in truths}
        write_set(SYNTHETIC, COUNT, SEED, SCANNED_EVERY)
        generated = {
            t.name: t.read_text(encoding="utf-8").split() for t in SYNTHETIC.glob("*.json")
        }
        assert generated == committed, "the generator no longer produces the committed ground truth"
    return SYNTHETIC
