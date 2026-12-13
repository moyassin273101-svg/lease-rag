"""P-07b spike follow-up: reading-order repair v2, number fidelity, OCR accuracy, city signal.

NOT production code. Delete or replace in Phase 4 (see README.md). Same data rules as
``run_spike.py``: confidential per-page output goes only to the work folder (``b/`` subfolder);
``summary_b.json`` and the run log pass through ``guard.py``; nothing printed contains contract
text, file names, city names, or exception messages.
"""

from __future__ import annotations

import argparse
import hashlib
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pytesseract
from PIL import Image

import cities
import classify
import fidelity
import guard
import metrics
import normalize
import order
import run_spike

LANG = "ara+eng"
PSM = 4
BEST_TESSDATA_DIR = "/opt/tessdata_best"
MODELS: dict[str, str | None] = {"fast": None, "best": BEST_TESSDATA_DIR}
DEGRADATIONS = run_spike.DEGRADATIONS


@dataclass
class Page:
    doc_id: str
    page_no: int
    label: str = "ocr"  # "text" or "ocr" (P-07 classification rule)
    has_repair: bool = False
    gate: dict[str, str] = field(default_factory=dict)  # source -> pass | fail | insufficient
    rendered: bool = False

    @property
    def key(self) -> str:
        return f"{self.doc_id}_p{self.page_no:04d}"


@dataclass(frozen=True)
class OcrJob:
    key: str
    doc_id: str
    page_no: int
    image_path: str
    text_dir: str
    model: str
    degradation: str
    seed: int
    ref_path: str | None


# --- Extraction and repair -----------------------------------------------------------------------


def gate_status(text: str) -> str:
    evidence = classify.positional_evidence(text)
    logical = evidence.article_at_start + evidence.final_letter_at_end
    mirrored = evidence.article_reversed_at_end + evidence.final_letter_at_start
    return order.reading_order_gate(logical, mirrored).status


def process_document(data: bytes, run: run_spike.Run, text_dir: Path, img_dir: Path) -> list[Page]:
    doc_id = hashlib.sha256(data).hexdigest()[:12]
    pages: list[Page] = []
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as exc:  # noqa: BLE001 - recorded by class; document skipped
        run.error("a1_open", exc, doc_id, None)
        return pages
    try:
        for index in range(len(pdf)):
            page = Page(doc_id=doc_id, page_no=index + 1)
            pages.append(page)
            try:
                text, _ratio, _ms = run_spike.extract_pdfium_page(pdf, index)
                (text_dir / f"{page.key}_pdfium.txt").write_text(text, encoding="utf-8")
                page.label = classify.classify_page(text).label
                page.gate["pypdfium2"] = gate_status(text)
            except Exception as exc:  # noqa: BLE001 - per-page failure recorded; continue
                run.error("a1_text", exc, doc_id, page.page_no)
            try:
                elapsed = run_spike.render_page(pdf, index, img_dir / f"{page.key}.png")
                page.rendered = True
                run.timings["a1_render_300dpi_ms"].append(elapsed)
            except Exception as exc:  # noqa: BLE001 - per-page failure recorded; continue
                run.error("render", exc, doc_id, page.page_no)
    finally:
        pdf.close()

    shim = run_spike.DocRecord(doc_id=doc_id, size_bytes=len(data))
    miner_texts = run_spike.extract_pdfminer(data, run, shim, text_dir)
    for page in pages:
        miner = miner_texts.get(page.page_no)
        if miner is None or page.label != "text":
            continue
        started = time.perf_counter()
        repaired = order.visual_to_logical(miner)
        run.timings["repair_v2_ms"].append((time.perf_counter() - started) * 1000)
        (text_dir / f"{page.key}_v2.txt").write_text(repaired, encoding="utf-8")
        (text_dir / f"{page.key}_v1.txt").write_text(
            normalize.visual_to_logical(miner), encoding="utf-8")
        page.has_repair = True
        page.gate["pdfminer_as_extracted"] = gate_status(miner)
        page.gate["repaired_v2"] = gate_status(repaired)
    return pages


# --- OCR worker ----------------------------------------------------------------------------------


def run_ocr_job(job: OcrJob) -> dict[str, Any]:
    run_spike.silence_third_party_output()
    image = Image.open(job.image_path)
    image.load()
    image, dpi = run_spike.degrade(image, job.degradation, job.seed)
    config = f"--oem 1 --psm {PSM} --dpi {dpi}"
    tessdata = MODELS[job.model]
    if tessdata is not None:
        config += f" --tessdata-dir {tessdata}"
    out: dict[str, Any] = {"key": job.key, "model": job.model, "degradation": job.degradation}
    started = time.perf_counter()
    try:
        data = pytesseract.image_to_data(
            image, lang=LANG, config=config, output_type=pytesseract.Output.DICT)
    except (pytesseract.TesseractError, RuntimeError, OSError) as exc:
        out["error"] = type(exc).__name__
        return out
    out["ms"] = (time.perf_counter() - started) * 1000
    text, confidences = run_spike.words_from_tesseract(data)
    (Path(job.text_dir) / f"{job.key}_ocr_{job.model}_{job.degradation}.txt").write_text(
        text, encoding="utf-8")
    out["words"] = len(confidences)
    out["mean_conf"] = statistics.fmean(confidences) if confidences else None
    if job.ref_path is not None:
        reference = normalize.normalize_search(Path(job.ref_path).read_text("utf-8"))
        hypothesis = normalize.normalize_search(text)
        out["cer"] = metrics.cer(reference, hypothesis)
        out["wer"] = metrics.wer(reference, hypothesis)
        out["word_recall"] = metrics.bag_recall(reference, hypothesis)
    return out


def build_jobs(pages: list[Page], text_dir: Path, img_dir: Path, seed: int) -> list[OcrJob]:
    jobs: list[OcrJob] = []
    for index, page in enumerate(pages, start=1):
        if not page.rendered:
            continue
        reference = str(text_dir / f"{page.key}_v2.txt") if page.has_repair else None
        levels = DEGRADATIONS if page.has_repair else ("clean",)
        for model in MODELS:
            for n, level in enumerate(levels):
                jobs.append(OcrJob(
                    key=page.key, doc_id=page.doc_id, page_no=page.page_no,
                    image_path=str(img_dir / f"{page.key}.png"), text_dir=str(text_dir),
                    model=model, degradation=level, seed=seed + 1000 * index + n,
                    ref_path=reference))
    return jobs


def run_ocr(jobs: list[OcrJob], workers: int, run: run_spike.Run) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_ocr_job, job): job for job in jobs}
        for done, future in enumerate(as_completed(futures), start=1):
            job = futures[future]
            step = f"ocr_{job.model}_{job.degradation}"
            try:
                output = future.result()
            except Exception as exc:  # noqa: BLE001 - worker failure recorded by class; continue
                run.error(step, exc, job.doc_id, job.page_no)
                continue
            if "error" in output:
                run.error(step, output["error"], job.doc_id, job.page_no)
            else:
                outputs.append(output)
            if done % 50 == 0 or done == len(jobs):
                run.log(f"ocr progress {done}/{len(jobs)}")
    return outputs


# --- Aggregation ---------------------------------------------------------------------------------


def _read(text_dir: Path, name: str) -> str | None:
    path = text_dir / name
    return path.read_text("utf-8") if path.exists() else None


def _share(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def summarize_fidelity(pages: list[Page], text_dir: Path) -> dict[str, Any]:
    """W3: numeric tokens of text source A against text source B, over text-layer pages."""
    pairs = {
        "repaired_v2_vs_ocr_fast": ("v2", "ocr_fast_clean"),
        "repaired_v2_vs_ocr_best": ("v2", "ocr_best_clean"),
        "repaired_v1_vs_ocr_fast": ("v1", "ocr_fast_clean"),
        "repaired_v2_vs_pypdfium2": ("v2", "pdfium"),
        "pypdfium2_vs_ocr_fast": ("pdfium", "ocr_fast_clean"),
        "ocr_fast_vs_ocr_best": ("ocr_fast_clean", "ocr_best_clean"),
    }
    text_pages = [p for p in pages if p.has_repair]
    out: dict[str, Any] = {"text_pages": len(text_pages)}
    tokens: dict[tuple[str, str], list[str] | None] = {}
    for page in text_pages:
        for source in {s for pair in pairs.values() for s in pair}:
            text = _read(text_dir, f"{page.key}_{source}.txt")
            tokens[(page.key, source)] = None if text is None else fidelity.numeric_tokens(text)
    for name, (a, b) in pairs.items():
        totals: Counter[str] = Counter()
        compared = 0
        for page in text_pages:
            ta, tb = tokens[(page.key, a)], tokens[(page.key, b)]
            if ta is None or tb is None:
                continue
            compared += 1
            totals.update(fidelity.compare(ta, tb))
        result: dict[str, Any] = {
            "pages_compared": compared,
            "pages_exact_match": totals["exact_match"],
            "share_pages_exact_match": _share(totals["exact_match"], compared),
            "unmatched_a_digit_reversals": totals["digit_reversals"],
            "unmatched_a_part_order_swaps": totals["part_order_swaps"],
        }
        for kind in fidelity.CATEGORIES:
            n_a, n_b, hit = totals[f"{kind}_a"], totals[f"{kind}_b"], totals[f"{kind}_matched"]
            result[kind] = {
                "tokens_a": n_a, "tokens_b": n_b, "matched": hit,
                "share_of_a_found_in_b": _share(hit, n_a),
                "share_of_b_found_in_a": _share(hit, n_b),
            }
        out[name] = result
    three = [
        p for p in text_pages
        if all(tokens[(p.key, s)] is not None for s in ("v2", "pdfium", "ocr_fast_clean"))
    ]
    out["pages_all_three_agree_v2_pypdfium2_ocr_fast"] = sum(
        1 for p in three
        if Counter(tokens[(p.key, "v2")]) == Counter(tokens[(p.key, "pdfium")])
        == Counter(tokens[(p.key, "ocr_fast_clean")]))
    return out


def summarize_accuracy(pages: list[Page], outputs: list[dict[str, Any]]) -> dict[str, Any]:
    """W4: OCR against the repaired text on pages that pass the reading-order gate."""
    gate = {p.key: p.gate.get("repaired_v2") for p in pages if p.has_repair}
    rows: list[dict[str, Any]] = []
    for model in MODELS:
        for level in DEGRADATIONS:
            selected = [o for o in outputs if o["model"] == model and o["degradation"] == level
                        and gate.get(o["key"]) == "pass" and "cer" in o]
            rows.append({
                "model": model, "degradation": level, "pages": len(selected),
                "cer": metrics.describe([o["cer"] for o in selected]),
                "wer": metrics.describe([o["wer"] for o in selected]),
                "word_recall": metrics.describe([o["word_recall"] for o in selected]),
                "mean_word_conf": metrics.describe(
                    [o["mean_conf"] for o in selected if o["mean_conf"] is not None], 1),
            })
    return {
        "lang": LANG, "psm": PSM,
        "gate_by_source": {
            source: dict(Counter(p.gate[source] for p in pages if source in p.gate))
            for source in ("pypdfium2", "pdfminer_as_extracted", "repaired_v2")
        },
        "results": rows,
    }


def summarize_scanned(pages: list[Page], outputs: list[dict[str, Any]], text_dir: Path) -> dict[str, Any]:
    lexicon = classify.build_lexicon(
        classify.search_words(text) for p in pages
        if p.gate.get("repaired_v2") == "pass"
        and (text := _read(text_dir, f"{p.key}_v2.txt")) is not None)
    scanned = {p.key for p in pages if p.label == "ocr"}
    out: dict[str, Any] = {"pages": len(scanned), "lexicon_size": len(lexicon)}
    for model in MODELS:
        selected = [o for o in outputs if o["model"] == model and o["key"] in scanned]
        hits = []
        for o in selected:
            text = _read(text_dir, f"{o['key']}_ocr_{model}_clean.txt") or ""
            rate = classify.lexicon_hit_rates(classify.search_words(text), lexicon)[0]
            if rate is not None:
                hits.append(rate)
        out[model] = {
            "pages": len(selected),
            "pages_without_words": sum(1 for o in selected if not o["words"]),
            "mean_word_conf": metrics.describe(
                [o["mean_conf"] for o in selected if o["mean_conf"] is not None], 1),
            "lexicon_hit_rate": metrics.describe(hits),
        }
    return out


def summarize_cities(pages: list[Page], text_dir: Path) -> dict[str, Any]:
    """W5: per contract, distinct cities anywhere and near a property cue. Counts only."""
    out: dict[str, Any] = {"window_chars": cities.WINDOW_CHARS, "cities_in_list": len(cities._CITIES)}
    by_doc: dict[str, list[Page]] = {}
    for page in pages:
        by_doc.setdefault(page.doc_id, []).append(page)
    sources = {
        "repaired_text_with_ocr_for_scanned_pages": lambda p: (
            f"{p.key}_v2.txt" if p.has_repair else f"{p.key}_ocr_fast_clean.txt"),
        "ocr_every_page_fast": lambda p: f"{p.key}_ocr_fast_clean.txt",
        "ocr_every_page_best": lambda p: f"{p.key}_ocr_best_clean.txt",
    }
    for name, pick in sources.items():
        anywhere: Counter[str] = Counter()
        window: Counter[str] = Counter()
        for doc_pages in by_doc.values():
            text = "\n".join(_read(text_dir, pick(p)) or "" for p in doc_pages)
            n_any, n_window = cities.city_counts(text)
            anywhere[cities.bucket(n_any)] += 1
            window[cities.bucket(n_window)] += 1
        out[name] = {
            "contracts": len(by_doc),
            "anywhere": {k: anywhere[k] for k in ("0", "1", "2_or_more")},
            "property_window": {k: window[k] for k in ("0", "1", "2_or_more")},
        }
    return out


def summarize_timing(pages: list[Page], outputs: list[dict[str, Any]], run: run_spike.Run) -> dict[str, Any]:
    """W6: OCR-every-page cost per model (clean pages, all pages of the sample)."""
    docs = len({p.doc_id for p in pages})
    mean_pages = len(pages) / docs if docs else 0.0
    out: dict[str, Any] = {
        "pages": len(pages), "contracts": docs, "mean_pages_per_contract": round(mean_pages, 2),
        "assumption": "1000 contracts at the sample mean pages per contract, one CPU thread per page",
    }
    for model in MODELS:
        seconds = [o["ms"] / 1000 for o in outputs if o["model"] == model and o["degradation"] == "clean"]
        described = metrics.describe(seconds, 2)
        mean_s = described["mean"] or 0.0
        out[model] = {
            "seconds_per_page": {k: described[k] for k in ("n", "mean", "median", "p95")},
            "projected_cpu_hours_1000_contracts": round(1000 * mean_pages * mean_s / 3600, 1),
        }
    out["other_steps_ms"] = {
        step: {k: v for k, v in metrics.describe(values, 2).items() if k in ("n", "median", "p95")}
        for step, values in sorted(run.timings.items())
    }
    return out


# --- Main ----------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P-07b spike follow-up (not production)")
    parser.add_argument("--input", type=Path, default=Path("/in"))
    parser.add_argument("--work", type=Path, default=Path("/work"))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=run_spike.SEED)
    args = parser.parse_args(argv)
    run_spike.silence_third_party_output()

    base: Path = args.work / "b"
    text_dir, img_dir = base / "text", base / "img"
    text_dir.mkdir(parents=True, exist_ok=True)
    img_dir.mkdir(parents=True, exist_ok=True)
    summary_path = args.work / "summary_b.json"
    summary_path.unlink(missing_ok=True)  # never leave a stale summary behind
    run = run_spike.Run(guard.GuardedLog(args.work / "run_b.log"))
    started = time.perf_counter()

    paths = sorted(p for p in args.input.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    run.log(f"start documents={len(paths)} workers={args.workers} seed={args.seed}")
    if not paths:
        run.log("no PDF files found - nothing written")
        return 1

    pages: list[Page] = []
    for number, path in enumerate(paths, start=1):
        try:
            data = path.read_bytes()
        except OSError as exc:
            run.error("read_file", exc, f"file{number:03d}", None)
            continue
        doc_pages = process_document(data, run, text_dir, img_dir)
        pages.extend(doc_pages)
        run.log(f"doc {number}/{len(paths)} pages={len(doc_pages)} "
                f"text={sum(1 for p in doc_pages if p.label == 'text')}")

    jobs = build_jobs(pages, text_dir, img_dir, args.seed)
    run.log(f"ocr_jobs={len(jobs)}")
    outputs = run_ocr(jobs, args.workers, run)

    summary = {
        "spike": "P-07b follow-up",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "versions": run_spike.versions(),
        "pages": {
            "total": len(pages),
            "text_layer": sum(1 for p in pages if p.label == "text"),
            "need_ocr": sum(1 for p in pages if p.label == "ocr"),
            "text_layer_with_repaired_text": sum(1 for p in pages if p.has_repair),
        },
        "w3_number_fidelity": summarize_fidelity(pages, text_dir),
        "w4_ocr_accuracy_vs_repaired_text": summarize_accuracy(pages, outputs),
        "scanned_pages": summarize_scanned(pages, outputs, text_dir),
        "w5_city_signal": summarize_cities(pages, text_dir),
        "w6_timing": summarize_timing(pages, outputs, run),
        "errors": dict(sorted(run.errors.items())),
        "wall_clock_s": round(time.perf_counter() - started, 1),
    }
    try:
        guard.write_summary(summary_path, summary)
    except guard.GuardError:
        run.log("summary REFUSED by the output guard - summary_b.json not written")
        return 3
    run.log(f"done errors={sum(run.errors.values())} wall_clock_s={summary['wall_clock_s']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
