"""Shared by the unit and the database tests.

The synthetic contract PDFs are not in the repository: ``.gitignore`` refuses every PDF, so that
a real contract can never be committed by accident (CLAUDE.md rule 15). The ground truth
(``tests/fixtures/synthetic/*.json``) is committed; the PDFs are written next to it by the
deterministic generator when they are missing.
"""

import shutil
from pathlib import Path

import pytest

from lease_rag.dev.synthetic import write_set

SYNTHETIC = Path(__file__).resolve().parent / "fixtures" / "synthetic"
# The arguments the committed ground truth was generated with.
COUNT, SEED, SCANNED_EVERY = 4, 7, 3


@pytest.fixture(scope="session", autouse=True)
def synthetic_pdfs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    truths = sorted(SYNTHETIC.glob("*.json"))
    if len(truths) != COUNT or any(not t.with_suffix(".pdf").is_file() for t in truths):
        # Generate aside, compare with the committed ground truth, and only then copy the PDFs:
        # a generator that drifted must change neither the ground truth nor the PDFs here.
        fresh = tmp_path_factory.mktemp("synthetic")
        write_set(fresh, COUNT, SEED, SCANNED_EVERY)
        committed = {t.name: t.read_text(encoding="utf-8").split() for t in truths}
        generated = {t.name: t.read_text(encoding="utf-8").split() for t in fresh.glob("*.json")}
        assert generated == committed, "the generator no longer produces the committed ground truth"
        for pdf in fresh.glob("*.pdf"):
            shutil.copyfile(pdf, SYNTHETIC / pdf.name)
    return SYNTHETIC
