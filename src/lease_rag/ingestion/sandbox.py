"""Stage A sandbox service: ``python -m lease_rag.ingestion.sandbox a0|a1|a2``.

One compose service per step (``stage-a0``, ``stage-a1``, ``stage-a2``), each with
``network_mode: none``, no database variable, a read-only root file system, and only the scratch
volume mounted (docs/design/phase4-plan.md section 4). The service polls the scratch root and,
for every job directory that is ready for its step, runs the step in a **fresh subprocess**
(``steps``) with a time limit. A step that crashes or times out gets a result with ``ok: false``,
so the loader never waits forever. Logs carry the step, the job ID, and counts only.

Readiness: A0 when ``request.json`` exists; A1 after a successful A0; A2 after a successful A1
that has at least one OCR page.
"""

import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from pydantic import BaseModel

from lease_rag.ingestion.stage_a import (
    REQUEST_NAME,
    STEPS,
    A0Result,
    A1Result,
    A2Result,
    read_result,
    real_directories,
    result_path,
    write_atomic,
)
from lease_rag.log import configure_logging

logger = logging.getLogger(__name__)

# Where this package is imported from; the step process gets nothing else of the environment.
_PACKAGE_ROOT: Final = str(Path(__file__).resolve().parents[2])
# Fixed values, never inherited ones. OMP_THREAD_LIMIT: Tesseract stays on one thread, as the
# image sets it (Dockerfile.ingest).
_STEP_ENVIRONMENT: Final = {"PYTHONPATH": _PACKAGE_ROOT, "OMP_THREAD_LIMIT": "1"}
STEP_TIMEOUT_SECONDS: Final = {"a0": 60, "a1": 300, "a2": 1800}
_FAILED: Final[dict[str, Callable[[str], BaseModel]]] = {
    "a0": lambda reason: A0Result(ok=False, reason=reason),
    "a1": lambda reason: A1Result(ok=False, reason=reason),
    "a2": lambda reason: A2Result(ok=False, reason=reason),
}


def ready(job_dir: Path, step: str) -> bool:
    """True when ``step`` should run for this job directory now."""
    if result_path(job_dir, step).exists() or not (job_dir / REQUEST_NAME).is_file():
        return False
    if step == "a0":
        return True
    try:
        if step == "a1":
            a0 = read_result(job_dir, "a0")
            return isinstance(a0, A0Result) and a0.ok
        a1 = read_result(job_dir, "a1")
        return isinstance(a1, A1Result) and a1.ok and any(p.source == "ocr" for p in a1.pages)
    except (ValueError, FileNotFoundError):  # unreadable, or removed by the loader meanwhile
        return False


def run_step(job_dir: Path, step: str) -> None:
    """The step in a fresh process; a crash or a timeout becomes a failed result."""
    try:
        # The command is fixed: this interpreter, this package, a step name and a directory.
        completed = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "lease_rag.ingestion.steps", step, str(job_dir)],
            capture_output=True,
            timeout=STEP_TIMEOUT_SECONDS[step],
            check=False,
            env=_STEP_ENVIRONMENT | {"PATH": os.environ.get("PATH", "")},
        )
        reason = None if completed.returncode == 0 else "crashed"
    except subprocess.TimeoutExpired:
        reason = "timeout"
    if reason is not None or not result_path(job_dir, step).exists():
        try:
            write_atomic(result_path(job_dir, step), _FAILED[step](reason or "no_result"))
        except FileNotFoundError:
            # The loader gave up on the job and removed its directory: nothing to report.
            logger.info("step %s: job %s was removed", step, job_dir.name)
            return
    logger.info("step %s done for job %s: %s", step, job_dir.name, reason or "ok")


def poll_once(scratch: Path, step: str) -> int:
    """Run the step for every ready job directory; returns how many ran."""
    ran = 0
    for job_dir, _ in real_directories(scratch):
        if ready(job_dir, step):
            run_step(job_dir, step)
            ran += 1
    return ran


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in STEPS:
        sys.stderr.write("usage: python -m lease_rag.ingestion.sandbox a0|a1|a2\n")
        return 2
    configure_logging("INFO")
    step = args[0]
    scratch = Path(os.environ.get("LEASE_SCRATCH_DIR", "/scratch"))
    interval = float(os.environ.get("LEASE_SANDBOX_POLL_SECONDS", "1"))
    logger.info("sandbox %s started", step)
    while True:
        poll_once(scratch, step)
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
