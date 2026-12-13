"""Why do the text layer and OCR disagree on numbers? (P-07b, W3 diagnostic). Spike code.

Reads the per-page texts that ``run_followup.py`` left in the work folder and writes counts only
to ``summary_b_numbers.json`` through ``guard.py``. No token, text, or file name is printed.
"""

from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path
from typing import Any

import fidelity
import guard

_DIGIT_RUN_RE = re.compile(r"\d+", flags=re.ASCII)
_WESTERN_RE = re.compile(r"[0-9]")
_ARABIC_INDIC_RE = re.compile(r"[\u0660-\u0669]")
_PERSIAN_RE = re.compile(r"[\u06f0-\u06f9]")
SOURCES: tuple[str, ...] = ("v2", "v1", "pdfium", "ocr_fast_clean", "ocr_best_clean")


def shape(token: str) -> str:
    """Coarse class of a numeric token; reveals nothing about its value."""
    kind = fidelity.category(token)
    if kind != "other":
        return kind
    if token.isdigit():
        return f"integer_{len(token)}_digits"
    for separator, name in (("-", "hyphen"), ("/", "slash"), (":", "colon"), (".", "dot"), (",", "comma")):
        if separator in token:
            return f"other_with_{name}"
    return "other"


def digit_runs(text: str) -> Counter[str]:
    """Digit sequences only, separators ignored: 12,500.50 -> 12, 500, 50."""
    return Counter(run for token in fidelity.numeric_tokens(text) for run in _DIGIT_RUN_RE.findall(token))


def _add(target: dict[str, int], counter: Counter[str]) -> None:
    for token, n in counter.items():
        target[shape(token)] = target.get(shape(token), 0) + n


def diagnose(text_dir: Path) -> dict[str, Any]:
    by_shape: dict[str, dict[str, int]] = {k: {} for k in (
        "text_layer_v2", "found_in_ocr_fast", "found_in_ocr_best", "found_in_either_ocr",
        "v2_not_in_pypdfium2", "pypdfium2_not_in_v2")}
    totals = Counter()
    scripts = {s: Counter() for s in SOURCES}
    pages = 0
    for v2_path in sorted(text_dir.glob("*_v2.txt")):
        key = v2_path.name[: -len("_v2.txt")]
        texts = {}
        for source in SOURCES:
            path = text_dir / f"{key}_{source}.txt"
            texts[source] = path.read_text(encoding="utf-8") if path.is_file() else None
        if any(t is None for t in texts.values()):
            totals["pages_skipped_missing_source"] += 1
            continue
        pages += 1
        for source, text in texts.items():
            scripts[source]["western_digits"] += len(_WESTERN_RE.findall(text))
            scripts[source]["arabic_indic_digits"] += len(_ARABIC_INDIC_RE.findall(text))
            scripts[source]["persian_digits"] += len(_PERSIAN_RE.findall(text))
        tokens = {s: Counter(fidelity.numeric_tokens(t)) for s, t in texts.items()}
        v2, pdfium = tokens["v2"], tokens["pdfium"]
        fast, best = tokens["ocr_fast_clean"], tokens["ocr_best_clean"]
        _add(by_shape["text_layer_v2"], v2)
        _add(by_shape["found_in_ocr_fast"], v2 & fast)
        _add(by_shape["found_in_ocr_best"], v2 & best)
        _add(by_shape["found_in_either_ocr"], v2 & (fast | best))
        only_v2, only_pdfium = v2 - pdfium, pdfium - v2
        _add(by_shape["v2_not_in_pypdfium2"], only_v2)
        _add(by_shape["pypdfium2_not_in_v2"], only_pdfium)
        if only_v2 or only_pdfium:
            totals["pages_where_v2_and_pypdfium2_differ"] += 1
        # Arbitration: which side of each disagreement does OCR support?
        for model, ocr in (("fast", fast), ("best", best)):
            totals[f"disputed_v2_tokens_supported_by_ocr_{model}"] += sum((only_v2 & (ocr - (v2 & pdfium))).values())
            totals[f"disputed_pypdfium2_tokens_supported_by_ocr_{model}"] += sum(
                (only_pdfium & (ocr - (v2 & pdfium))).values())
        totals["disputed_v2_tokens"] += sum(only_v2.values())
        totals["disputed_pypdfium2_tokens"] += sum(only_pdfium.values())
        # Separator-free view: are the digits themselves missing from OCR, or only the grouping?
        runs = {s: digit_runs(t) for s, t in texts.items()}
        totals["digit_runs_v2"] += sum(runs["v2"].values())
        for model in ("fast", "best"):
            ocr_runs = runs[f"ocr_{model}_clean"]
            totals[f"digit_runs_ocr_{model}"] += sum(ocr_runs.values())
            totals[f"digit_runs_v2_found_in_ocr_{model}"] += sum((runs["v2"] & ocr_runs).values())
        totals["digit_runs_v2_found_in_either_ocr"] += sum(
            (runs["v2"] & (runs["ocr_fast_clean"] | runs["ocr_best_clean"])).values())
        totals["digit_runs_v1_equal_pypdfium2_pages"] += int(runs["v1"] == runs["pdfium"])
        totals["tokens_v1_equal_pypdfium2_pages"] += int(tokens["v1"] == pdfium)
    return {
        "spike": "P-07b number diagnostic",
        "pages": pages,
        "tokens_by_shape": {k: dict(sorted(v.items())) for k, v in by_shape.items()},
        "totals": dict(sorted(totals.items())),
        "digit_scripts_before_normalization": {s: dict(sorted(c.items())) for s, c in scripts.items()},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=Path("/work"))
    args = parser.parse_args(argv)
    try:
        guard.write_summary(args.work / "summary_b_numbers.json", diagnose(args.work / "b" / "text"))
    except guard.GuardError:
        print("guard refused the summary")
        return 2
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
