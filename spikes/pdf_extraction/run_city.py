"""P-07c: property-city extraction on mixed layouts. Spike code, not production.

Page text follows the ARCH-1 decision: repaired pdfminer.six text (repair v2) for pages that pass
the classification rule and the reading-order gate, Tesseract fast ara+eng psm 4 at 300 dpi for
the rest. Writes per-page text and layout signatures to the confidential work folder and counts
only to ``summary_c.json`` and ``run_c.log``, both through ``guard.py``.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cities
import city_extract
import guard
import metrics
import run_followup
import run_spike

BUCKETS: tuple[str, ...] = ("0", "1", "2_or_more")
JACCARD_MERGE = 0.75


def needs_ocr(page: run_followup.Page) -> bool:
    """ARCH-1 decision: OCR when the classification rule or the reading-order gate fails."""
    return page.label != "text" or not page.has_repair or page.gate.get("repaired_v2") == "fail"


def page_texts(doc_pages: list[run_followup.Page], text_dir: Path) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for page in doc_pages:
        ocr = needs_ocr(page)
        name = f"{page.key}_ocr_fast_clean.txt" if ocr else f"{page.key}_v2.txt"
        out.append((run_followup._read(text_dir, name) or "", "ocr" if ocr else "text"))
    return out


def contract_result(pages: list[tuple[str, str]]) -> dict[str, Any]:
    """City sets per method for one contract, plus whether a single city rests on OCR only."""
    full = "\n".join(text for text, _ in pages)
    text_only = "\n".join(text for text, source in pages if source == "text")
    any_all, near_all = cities.city_sets(full)
    any_text, near_text = cities.city_sets(text_only)
    extraction = city_extract.extract(city_extract.to_lines(pages))
    sets: dict[str, set[str]] = {
        "m1": any_all, "m2": near_all,
        "mention_inside_property_section": set(extraction.section_cities)}
    ocr_only: dict[str, bool] = {
        "m1": len(any_all) == 1 and not any_all <= any_text,
        "m2": len(near_all) == 1 and not near_all <= near_text,
        "mention_inside_property_section": False,  # source not tracked for this diagnostic
    }
    for strict in (False, True):
        for method in ("m3", "m4", "m5"):
            name = method + ("_city_label_only" if strict else "")
            hits = city_extract.method_hits(extraction, method, strict)
            sets[name] = {h.city for h in hits}
            ocr_only[name] = len(sets[name]) == 1 and all(h.source == "ocr" for h in hits)
    # Variant: a heading counts only when it is (almost) the whole line.
    tight = city_extract.extract(city_extract.to_lines(pages), city_extract.TIGHT_HEADING_SLACK)
    for method in ("m4", "m5"):
        hits = city_extract.method_hits(tight, method)
        sets[f"{method}_tight_heading"] = {h.city for h in hits}
        ocr_only[f"{method}_tight_heading"] = (
            len(sets[f"{method}_tight_heading"]) == 1 and all(h.source == "ocr" for h in hits))
    sets["mention_inside_property_section_tight_heading"] = set(tight.section_cities)
    ocr_only["mention_inside_property_section_tight_heading"] = False
    return {"sets": sets, "ocr_only": ocr_only, "extraction": extraction, "tight": tight,
            "has_ocr_page": any(source == "ocr" for _, source in pages)}


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(results)
    methods: dict[str, Any] = {}
    for name in results[0]["sets"] if results else ():
        buckets = Counter(cities.bucket(len(r["sets"][name])) for r in results)
        methods[name] = {
            **{b: buckets[b] for b in BUCKETS},
            "exactly_1_supported_by_ocr_text_only": sum(1 for r in results if r["ocr_only"][name]),
        }

    def agreement(a: str, b: str) -> dict[str, int]:
        both = [r for r in results if len(r["sets"][a]) == 1 and len(r["sets"][b]) == 1]
        return {"both_exactly_1": len(both),
                "agree": sum(1 for r in both if r["sets"][a] == r["sets"][b])}

    def coverage(name: str) -> dict[str, Any]:
        auto = sum(1 for r in results if len(r["sets"][name]) == 1)
        return {"automatic": auto, "admin_queue": n - auto,
                "automatic_share": round(auto / n, 4) if n else None,
                "admin_queue_no_city": sum(1 for r in results if not r["sets"][name]),
                "admin_queue_conflict": sum(1 for r in results if len(r["sets"][name]) > 1)}

    extractions = [r["extraction"] for r in results]
    signatures = [e.signature for e in extractions]
    return {
        "contracts": n,
        "contracts_with_ocr_pages": sum(1 for r in results if r["has_ocr_page"]),
        "c2_property_section_found": sum(1 for e in extractions if e.property_section_found),
        "c2_tight_heading_variant": {
            "property_section_found": sum(1 for r in results if r["tight"].property_section_found),
            "property_sections_total": sum(len(r["tight"].section_lengths) for r in results),
            "contracts_with_hit_inside_property_section": sum(
                1 for r in results if any(h.in_property_section for h in r["tight"].hits)),
        },
        "c3_label_hits": {
            "contracts_with_hit_inside_property_section": sum(
                1 for e in extractions if any(h.in_property_section for h in e.hits)),
            "contracts_with_hits_only_outside": sum(
                1 for e in extractions if e.hits and not any(h.in_property_section for h in e.hits)),
            "contracts_without_hit": sum(1 for e in extractions if not e.hits),
            # Diagnostic: contracts with at least one hit in each position (a contract can
            # appear in several rows) and with at least one hit per label class.
            "contracts_by_hit_position": {
                position: sum(1 for e in extractions
                              if any(city_extract.hit_position(h) == position for h in e.hits))
                for position in city_extract.POSITIONS},
            "contracts_by_label_class": {
                key: sum(1 for e in extractions if any(h.label_class == key for h in e.hits))
                for key, _ in city_extract._LABELS},
            "label_hits_total": sum(len(e.hits) for e in extractions),
            # Contracts with at least one hit under each kind of heading (generic section ids).
            "contracts_by_heading_above_hit": dict(sorted(Counter(
                heading for e in extractions for heading in {h.heading_before for h in e.hits}
            ).items())),
            "property_sections_total": sum(len(e.section_lengths) for e in extractions),
            "property_section_lines": metrics.describe(
                [float(n) for e in extractions for n in e.section_lengths]),
            "contracts_with_any_city_label_class_present": sum(
                1 for e in extractions if "l:city" in e.signature),
        },
        "c4_layout_families": {
            "exact_signature": city_extract.families(signatures),
            "merged_jaccard_0_75": city_extract.families(signatures, JACCARD_MERGE),
            "contracts_with_empty_signature": sum(1 for s in signatures if not s),
            "signature_size_min": min((len(s) for s in signatures), default=0),
            "signature_size_max": max((len(s) for s in signatures), default=0),
        },
        "c5_methods": methods,
        "c5_agreement": {
            "m4_vs_m2": agreement("m4", "m2"), "m5_vs_m2": agreement("m5", "m2"),
            "m5_vs_m1": agreement("m5", "m1"),
            "m5_vs_mention_inside_property_section": agreement(
                "m5", "mention_inside_property_section"),
            "m5_vs_mention_inside_property_section_tight_heading": agreement(
                "m5", "mention_inside_property_section_tight_heading"),
            "m4_vs_m4_city_label_only": agreement("m4", "m4_city_label_only"),
        },
        "c6_coverage": {name: coverage(name) for name in (
            "m4", "m5", "m4_city_label_only", "m5_city_label_only", "m4_tight_heading")},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P-07c city extraction spike (not production)")
    parser.add_argument("--input", type=Path, default=Path("/in"))
    parser.add_argument("--work", type=Path, default=Path("/work"))
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    run_spike.silence_third_party_output()

    base: Path = args.work / "c"
    text_dir, img_dir = base / "text", base / "img"
    text_dir.mkdir(parents=True, exist_ok=True)
    img_dir.mkdir(parents=True, exist_ok=True)
    summary_path = args.work / "summary_c.json"
    summary_path.unlink(missing_ok=True)  # never leave a stale summary behind
    run = run_spike.Run(guard.GuardedLog(args.work / "run_c.log"))
    started = time.perf_counter()

    paths = sorted(p for p in args.input.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    run.log(f"start documents={len(paths)} workers={args.workers}")
    if not paths:
        run.log("no PDF files found - nothing written")
        return 1

    docs: list[list[run_followup.Page]] = []
    for number, path in enumerate(paths, start=1):
        try:
            data = path.read_bytes()
        except OSError as exc:
            run.error("read_file", exc, f"file{number:03d}", None)
            continue
        doc_pages = run_followup.process_document(data, run, text_dir, img_dir)
        if doc_pages:
            docs.append(doc_pages)
        run.log(f"doc {number}/{len(paths)} pages={len(doc_pages)}")

    pages = [p for doc_pages in docs for p in doc_pages]
    jobs = [
        run_followup.OcrJob(
            key=p.key, doc_id=p.doc_id, page_no=p.page_no, image_path=str(img_dir / f"{p.key}.png"),
            text_dir=str(text_dir), model="fast", degradation="clean", seed=run_spike.SEED,
            ref_path=None)
        for p in pages if needs_ocr(p) and p.rendered
    ]
    run.log(f"ocr_jobs={len(jobs)}")
    run_followup.run_ocr(jobs, args.workers, run)

    results = [contract_result(page_texts(doc_pages, text_dir)) for doc_pages in docs]
    # Confidential: one line per contract, document hash and signature. Work folder only.
    (base / "signatures.csv").write_text(
        "".join(f"{doc_pages[0].doc_id},{' '.join(sorted(r['extraction'].signature))}\n"
                for doc_pages, r in zip(docs, results)), encoding="utf-8")

    gate = Counter(p.gate.get("repaired_v2", "no_repaired_text") for p in pages)
    summary = {
        "spike": "P-07c city extraction",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pages": {
            "total": len(pages),
            "from_repaired_text_layer": sum(1 for p in pages if not needs_ocr(p)),
            "from_ocr": sum(1 for p in pages if needs_ocr(p)),
            "ocr_because_gate_failed": sum(
                1 for p in pages if p.label == "text" and p.gate.get("repaired_v2") == "fail"),
            "gate_insufficient_kept_as_text": gate["insufficient"],
        },
        "parameters": {
            "cities_in_list": len(cities._CITIES), "cue_window_chars": cities.WINDOW_CHARS,
            "label_value_window_chars": city_extract.VALUE_WINDOW,
            "heading_max_line_chars": city_extract.HEADING_MAX_LINE,
            "section_max_lines": city_extract.SECTION_MAX_LINES,
            "property_heading_groups": len(city_extract._PROPERTY_HEADINGS),
            "other_heading_groups": len(city_extract._OTHER_HEADINGS),
            "label_classes": len(city_extract._LABELS),
        },
        **summarize(results),
        "errors": dict(sorted(run.errors.items())),
        "wall_clock_s": round(time.perf_counter() - started, 1),
    }
    try:
        guard.write_summary(summary_path, summary)
    except guard.GuardError:
        run.log("summary REFUSED by the output guard - summary_c.json not written")
        return 3
    run.log(f"done errors={sum(run.errors.values())} wall_clock_s={summary['wall_clock_s']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
