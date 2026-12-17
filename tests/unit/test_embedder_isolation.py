"""P-16: only the embedder image loads torch (phase6-plan section 3, prompt item 5)."""

import subprocess
import sys


def test_the_api_and_the_loader_never_import_torch() -> None:
    code = (
        "import sys, lease_rag.main, lease_rag.ingestion.loader, lease_rag.embedder.app, "
        "lease_rag.providers.local_embedder\n"
        "bad = [m for m in ('torch', 'sentence_transformers', 'transformers', "
        "'lease_rag.embedder.model') if m in sys.modules]\n"
        "print(','.join(bad))"
    )
    result = subprocess.run(  # noqa: S603 (fixed interpreter and code)
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""
