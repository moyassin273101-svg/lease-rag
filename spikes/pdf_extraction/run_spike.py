"""P-07 spike: Arabic PDF extraction and OCR measurement.

NOT production code. Delete or replace in Phase 4 (see README.md).

Data rules (P-07): reads PDFs from the input folder (mounted read-only), writes confidential
per-page output only to the work folder, and writes aggregates to ``summary.json`` through
``guard.py``. Never prints or logs contract text, file names, or exception messages: a failure is
reported as error class + document hash + page number only.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import io
import logging
import random
import statistics
import sys
import time
import warnings
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from types import TracebackType
from typing import Any

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytesseract
from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams, LTTextContainer
from PIL import Image, ImageFilter
from pypdf import PdfReader

import classify
import guard
import metrics
import normalize

SEED = 20261213
RENDER_DPI = 300
STRONG_DPI = 150
PROXY_MAX_PAGES = 30
PROXY_MIN_ARABIC_LETTERS = 200
MAX_FILE_MB = 50  # A0 limits are only counted here, not enforced
MAX_PAGES = 500
SEARCHABLE_SCAN_IMAGE_RATIO = 0.9  # text page almost fully covered by an image
LANGS: tuple[str, ...] = ("ara", "ara+eng")
PSMS: tuple[int, ...] = (4, 6)
DEGRADATIONS: tuple[str, ...] = ("clean", "mild", "medium", "strong")
PACKAGES: tuple[str, ...] = (
    "pypdf", "pypdfium2", "pdfminer.six", "pytesseract", "pillow", "numpy", "rapidfuzz",
)


# --- Records -------------------------------------------------------------------------------------


@dataclass
class PageRecord:
    doc_id: str
    page_no: int  # 1-based
    label: str = "ocr"
    reason: str = "not_extracted"
    pdfium: dict[str, int] = field(default_factory=dict)
    pdfminer: dict[str, int] = field(default_factory=dict)
    reversed_pdfium: bool = False
    reversed_pdfminer: bool = False
    evidence_pdfium: dict[str, int] = field(default_factory=dict)
    evidence_pdfminer: dict[str, int] = field(default_factory=dict)
    evidence_v2l: dict[str, int] = field(default_factory=dict)  # pdfminer, visual -> logical
    signals_pdfium: dict[str, int] = field(default_factory=dict)
    lex_pdfium: tuple[float | None, float | None] = (None, None)
    lex_pdfminer: tuple[float | None, float | None] = (None, None)
    image_area_ratio: float | None = None
    cross_cer: float | None = None
    cross_bag_recall: float | None = None
    signals: dict[str, int] = field(default_factory=dict)
    rendered: bool = False
    proxy_sample: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.doc_id}_p{self.page_no:04d}"


@dataclass
class DocRecord:
    doc_id: str
    size_bytes: int
    a0: dict[str, Any] = field(default_factory=dict)
    a0_error: str | None = None
    a1_pages: int | None = None
    a1_error: str | None = None
    pdfminer_error: str | None = None
    pages: list[PageRecord] = field(default_factory=list)


@dataclass(frozen=True)
class OcrJob:
    kind: str  # "proxy" or "scanned"
    key: str
    doc_id: str
    page_no: int
    image_path: str
    ref_path: str | None
    ref2_path: str | None
    lexicon_path: str
    text_dir: str
    degradation: str
    seed: int


class Run:
    """Shared run state: guarded log, error counter, timings."""

    def __init__(self, log: guard.GuardedLog) -> None:
        self.log = log
        self.errors: Counter[str] = Counter()
        self.timings: defaultdict[str, list[float]] = defaultdict(list)

    def error(self, step: str, exc: BaseException | str, doc_id: str, page_no: int | None) -> str:
        name = exc if isinstance(exc, str) else type(exc).__name__
        self.errors[f"{step}:{name}"] += 1
        page = "-" if page_no is None else str(page_no)
        self.log(f"error step={step} class={name} doc={doc_id} page={page}")
        return f"{step}:{name}"


# --- Safety: nothing but guarded lines reaches stdout/stderr -------------------------------------


def _safe_excepthook(
    exc_type: type[BaseException], _exc: BaseException, _tb: TracebackType | None
) -> None:
    sys.stderr.write(f"FATAL {exc_type.__name__} (message and traceback withheld)\n")


def silence_third_party_output() -> None:
    """Library warnings and tracebacks can quote document content or paths; never emit them."""
    sys.excepthook = _safe_excepthook
    warnings.simplefilter("ignore")
    logging.getLogger().handlers = [logging.NullHandler()]
    logging.lastResort = None
    logging.disable(logging.CRITICAL)


# --- A0: validate (pypdf) ------------------------------------------------------------------------


def run_a0(data: bytes) -> tuple[dict[str, Any], str | None]:
    """Page count and risk flags from pypdf. Returns (flags, error class or None)."""
    flags: dict[str, Any] = {
        "pages": None, "encrypted": False, "javascript": False, "embedded_files": False,
        "open_action": False, "catalog_aa": False, "page_aa": False,
    }
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        flags["encrypted"] = bool(reader.is_encrypted)
        if reader.is_encrypted:
            reader.decrypt("")
        root = reader.trailer["/Root"].get_object()
        names_ref = root.get("/Names")
        names = names_ref.get_object() if names_ref is not None else {}
        flags["javascript"] = "/JavaScript" in names
        flags["embedded_files"] = "/EmbeddedFiles" in names
        flags["open_action"] = "/OpenAction" in root
        flags["catalog_aa"] = "/AA" in root
        flags["pages"] = len(reader.pages)
        flags["page_aa"] = any("/AA" in page for page in reader.pages)
    except Exception as exc:  # noqa: BLE001 - any parser failure is recorded by class, not hidden
        return flags, type(exc).__name__
    return flags, None


# --- A1: text layer and rendering (pypdfium2) ----------------------------------------------------


def image_area_ratio(page: pdfium.PdfPage) -> float:
    """Share of the page area covered by image objects (bounding boxes, clipped, capped at 1)."""
    width, height = page.get_size()
    if width <= 0 or height <= 0:
        return 0.0
    covered = 0.0
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=3):
        left, bottom, right, top = obj.get_bounds()
        w = min(width, right) - max(0.0, left)
        h = min(height, top) - max(0.0, bottom)
        if w > 0 and h > 0:
            covered += w * h
    return min(1.0, covered / (width * height))


def extract_pdfium_page(pdf: pdfium.PdfDocument, index: int) -> tuple[str, float, float]:
    """(text, image area ratio, text extraction ms) for one page."""
    page = pdf[index]
    try:
        started = time.perf_counter()
        textpage = page.get_textpage()
        try:
            text = textpage.get_text_range()
        finally:
            textpage.close()
        elapsed = (time.perf_counter() - started) * 1000
        ratio = image_area_ratio(page)
    finally:
        page.close()
    return text, ratio, elapsed


def render_page(pdf: pdfium.PdfDocument, index: int, out_path: Path) -> float:
    """Render one page to a grayscale PNG at RENDER_DPI; returns ms."""
    started = time.perf_counter()
    page = pdf[index]
    try:
        bitmap = page.render(scale=RENDER_DPI / 72, grayscale=True)
        image = bitmap.to_pil().convert("L")
        image.save(out_path, format="PNG", compress_level=1)
    finally:
        page.close()
    return (time.perf_counter() - started) * 1000


# --- Second text extractor (pdfminer.six) --------------------------------------------------------


def extract_pdfminer(data: bytes, run: Run, doc: DocRecord, text_dir: Path) -> dict[int, str]:
    """Per-page text from pdfminer.six. A failure stops this document's pdfminer pass only."""
    texts: dict[int, str] = {}
    iterator = extract_pages(io.BytesIO(data), laparams=LAParams())
    page_no = 0
    while True:
        started = time.perf_counter()
        try:
            layout = next(iterator)
        except StopIteration:
            break
        except Exception as exc:  # noqa: BLE001 - recorded by class; pdfium results are kept
            doc.pdfminer_error = type(exc).__name__
            run.error("pdfminer", exc, doc.doc_id, page_no + 1)
            break
        page_no += 1
        text = "".join(el.get_text() for el in layout if isinstance(el, LTTextContainer))
        run.timings["pdfminer_text_ms"].append((time.perf_counter() - started) * 1000)
        texts[page_no] = text
        (text_dir / f"{doc.doc_id}_p{page_no:04d}_pdfminer.txt").write_text(text, encoding="utf-8")
    return texts


# --- Per-document pass ---------------------------------------------------------------------------


def text_stats(text: str) -> dict[str, int]:
    return normalize.char_issue_counts(text)


def process_document(data: bytes, run: Run, text_dir: Path) -> DocRecord:
    doc = DocRecord(doc_id=hashlib.sha256(data).hexdigest()[:12], size_bytes=len(data))

    started = time.perf_counter()
    doc.a0, doc.a0_error = run_a0(data)
    a0_ms = (time.perf_counter() - started) * 1000
    if doc.a0_error:
        run.error("a0", doc.a0_error, doc.doc_id, None)
    elif doc.a0["pages"]:
        run.timings["a0_validate_ms_per_page"].append(a0_ms / doc.a0["pages"])
    run.timings["a0_validate_ms_per_doc"].append(a0_ms)

    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as exc:  # noqa: BLE001 - recorded by class; document counted as failed
        doc.a1_error = run.error("a1_open", exc, doc.doc_id, None)
        return doc
    try:
        doc.a1_pages = len(pdf)
        for index in range(doc.a1_pages):
            page = PageRecord(doc_id=doc.doc_id, page_no=index + 1)
            doc.pages.append(page)
            try:
                text, ratio, elapsed = extract_pdfium_page(pdf, index)
            except Exception as exc:  # noqa: BLE001 - per-page failure recorded; continue
                page.errors.append(run.error("a1_text", exc, doc.doc_id, page.page_no))
                continue
            run.timings["a1_text_ms"].append(elapsed)
            (text_dir / f"{page.key}_pdfium.txt").write_text(text, encoding="utf-8")
            page.pdfium = text_stats(text)
            page.image_area_ratio = ratio
            verdict = classify.classify_page(text)
            page.label, page.reason = verdict.label, verdict.reason
            evidence = classify.positional_evidence(text)
            page.reversed_pdfium = evidence.suspected
            page.evidence_pdfium = dataclasses.asdict(evidence)
            page.signals = classify.page_signals(text)
    finally:
        pdf.close()

    miner_texts = extract_pdfminer(data, run, doc, text_dir)
    for page in doc.pages:
        miner = miner_texts.get(page.page_no)
        if miner is None:
            continue
        page.pdfminer = text_stats(miner)
        evidence = classify.positional_evidence(miner)
        page.reversed_pdfminer = evidence.suspected
        page.evidence_pdfminer = dataclasses.asdict(evidence)
        repaired = normalize.visual_to_logical(miner)
        (text_dir / f"{page.key}_pdfminer_v2l.txt").write_text(repaired, encoding="utf-8")
        page.evidence_v2l = dataclasses.asdict(classify.positional_evidence(repaired))
        page.signals_pdfium = page.signals
        page.signals = classify.page_signals(repaired)
    return doc


def cross_compare(doc: DocRecord, text_dir: Path) -> None:
    """Agreement between the two extractors on text-layer pages (search-normalized)."""
    for page in doc.pages:
        if page.label != "text" or not page.pdfminer:
            continue
        a = normalize.normalize_search((text_dir / f"{page.key}_pdfium.txt").read_text("utf-8"))
        b = normalize.normalize_search((text_dir / f"{page.key}_pdfminer.txt").read_text("utf-8"))
        page.cross_cer = metrics.cer(a, b)
        page.cross_bag_recall = metrics.bag_recall(a, b)


# --- Lexicon -------------------------------------------------------------------------------------


def build_and_apply_lexicon(docs: list[DocRecord], text_dir: Path, lexicon_path: Path) -> int:
    """Lexicon from text-layer pages (kept in the work folder only).

    Source: pdfminer.six text repaired to logical order (``visual_to_logical``), search-normalized.
    The first run showed the pypdfium2 text mixes logical and visual order, so it is not used.
    """
    cache: dict[str, list[str]] = {}

    def words(page: PageRecord, source: str) -> list[str]:
        name = f"{page.key}_{source}.txt"
        if name not in cache:
            cache[name] = classify.search_words((text_dir / name).read_text("utf-8"))
        return cache[name]

    text_pages = [p for d in docs for p in d.pages if p.label == "text"]
    lexicon = classify.build_lexicon(words(p, "pdfminer_v2l") for p in text_pages if p.pdfminer)
    lexicon_path.write_text("\n".join(sorted(lexicon)), encoding="utf-8")
    for page in text_pages:
        page.lex_pdfium = classify.lexicon_hit_rates(words(page, "pdfium"), lexicon)
        if page.pdfminer:
            page.lex_pdfminer = classify.lexicon_hit_rates(words(page, "pdfminer"), lexicon)
    return len(lexicon)


# --- OCR workers (run in a process pool) ---------------------------------------------------------

_LEXICON_CACHE: dict[str, set[str]] = {}


def _load_lexicon(path: str) -> set[str]:
    if path not in _LEXICON_CACHE:
        _LEXICON_CACHE[path] = set(Path(path).read_text("utf-8").split())
    return _LEXICON_CACHE[path]


def degrade(image: Image.Image, level: str, seed: int) -> tuple[Image.Image, int]:
    """Synthetic scan degradation. Returns (image, dpi to tell Tesseract). Seeded, deterministic.

    mild   = Gaussian blur sigma 1 + Gaussian noise (sigma 8 grey levels)
    medium = mild + rotation by 1-2 degrees (random sign) + JPEG quality 50
    strong = medium + downscale to 150 dpi
    """
    if level == "clean":
        return image, RENDER_DPI
    rng = np.random.default_rng(seed)
    blurred = image.convert("L").filter(ImageFilter.GaussianBlur(radius=1))
    noisy = np.asarray(blurred, dtype=np.float32) + rng.normal(0.0, 8.0, size=blurred.size[::-1])
    out = Image.fromarray(np.clip(noisy, 0, 255).astype(np.uint8))
    if level == "mild":
        return out, RENDER_DPI
    angle = float(rng.uniform(1.0, 2.0)) * (1.0 if rng.random() < 0.5 else -1.0)
    out = out.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    buffer = io.BytesIO()
    out.save(buffer, format="JPEG", quality=50)
    buffer.seek(0)
    out = Image.open(buffer)
    out.load()
    if level == "medium":
        return out, RENDER_DPI
    if level == "strong":
        half = (max(1, out.width // 2), max(1, out.height // 2))
        return out.resize(half, Image.Resampling.BILINEAR), STRONG_DPI
    raise ValueError("unknown degradation level")


def words_from_tesseract(data: dict[str, list[Any]]) -> tuple[str, list[float]]:
    """Rebuild line-ordered text and collect word confidences from ``image_to_data`` output."""
    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []
    for i, word in enumerate(data["text"]):
        if not word or not word.strip():
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
        conf = float(data["conf"][i])
        if conf >= 0:
            confidences.append(conf)
    text = "\n".join(" ".join(words) for _, words in sorted(lines.items()))
    return text, confidences


def run_ocr_job(job: OcrJob) -> dict[str, Any]:
    """OCR one page image at one degradation level with every language/psm combination."""
    silence_third_party_output()
    image = Image.open(job.image_path)
    image.load()
    started = time.perf_counter()
    image, dpi = degrade(image, job.degradation, job.seed)
    degrade_ms = (time.perf_counter() - started) * 1000
    reference = None
    if job.ref_path is not None:
        reference = normalize.normalize_search(Path(job.ref_path).read_text("utf-8"))
    reference2 = None
    if job.ref2_path is not None and job.degradation == "clean":
        reference2 = normalize.normalize_search(Path(job.ref2_path).read_text("utf-8"))
    lexicon = _load_lexicon(job.lexicon_path)
    results: list[dict[str, Any]] = []
    for lang in LANGS:
        for psm in PSMS:
            record: dict[str, Any] = {"lang": lang, "psm": psm}
            results.append(record)
            started = time.perf_counter()
            try:
                data = pytesseract.image_to_data(
                    image, lang=lang, config=f"--oem 1 --psm {psm} --dpi {dpi}",
                    output_type=pytesseract.Output.DICT,
                )
            except (pytesseract.TesseractError, RuntimeError, OSError) as exc:
                record["error"] = type(exc).__name__
                continue
            record["ms"] = (time.perf_counter() - started) * 1000
            text, confidences = words_from_tesseract(data)
            tag = f"{job.key}_ocr_{job.kind}_{job.degradation}_{lang.replace('+', '-')}_psm{psm}"
            (Path(job.text_dir) / f"{tag}.txt").write_text(text, encoding="utf-8")
            hypothesis = normalize.normalize_search(text)
            stats = normalize.char_issue_counts(text)
            letters = stats["arabic_letters"] + stats["latin_letters"]
            record["words"] = len(confidences)
            record["mean_conf"] = statistics.fmean(confidences) if confidences else None
            record["arabic_letters"] = stats["arabic_letters"]
            record["arabic_ratio"] = stats["arabic_letters"] / letters if letters else None
            record["lexicon_hit"], record["lexicon_hit_reversed"] = classify.lexicon_hit_rates(
                classify.search_words(text), lexicon
            )
            evidence = classify.positional_evidence(text)
            record["reversed"] = evidence.suspected
            record["evidence"] = dataclasses.asdict(evidence)
            if reference is not None:
                record["cer"] = metrics.cer(reference, hypothesis)
                record["wer"] = metrics.wer(reference, hypothesis)
                record["bag_recall"] = metrics.bag_recall(reference, hypothesis)
                if job.degradation == "clean":
                    # Orientation check: OCR output is in logical order by construction.
                    record["orient_pdfminer_visual_to_logical"] = metrics.bag_recall(
                        hypothesis, reference)
                    raw_miner = normalize.normalize_search(Path(
                        job.ref_path.replace("_pdfminer_v2l.txt", "_pdfminer.txt")
                    ).read_text("utf-8"))
                    record["orient_pdfminer_as_extracted"] = metrics.bag_recall(hypothesis, raw_miner)
                    if reference2 is not None:
                        record["orient_pypdfium2_as_extracted"] = metrics.bag_recall(
                            hypothesis, reference2)
                        record["cer_vs_pypdfium2_as_extracted"] = metrics.cer(reference2, hypothesis)
            else:
                record["signals"] = classify.page_signals(text)
    return {"kind": job.kind, "key": job.key, "doc_id": job.doc_id, "page_no": job.page_no,
            "degradation": job.degradation, "degrade_ms": degrade_ms, "results": results}


# --- Sampling, rendering, OCR orchestration ------------------------------------------------------


def is_searchable_scan(page: PageRecord) -> bool:
    """Text-layer page almost fully covered by an image: likely a scan with an OCR text layer."""
    ratio = page.image_area_ratio
    return page.label == "text" and ratio is not None and ratio >= SEARCHABLE_SCAN_IMAGE_RATIO


def choose_proxy_sample(docs: list[DocRecord], limit: int, seed: int) -> list[PageRecord]:
    """Up to ``limit`` born-digital text-layer pages, round-robin across documents, seeded."""
    rng = random.Random(seed)  # reproducible sampling, not a security use
    per_doc: list[list[PageRecord]] = []
    for doc in sorted(docs, key=lambda d: d.doc_id):
        eligible = [
            p for p in doc.pages
            if p.label == "text" and not p.errors and p.pdfminer and not is_searchable_scan(p)
            and p.pdfium.get("arabic_letters", 0) >= PROXY_MIN_ARABIC_LETTERS
        ]
        rng.shuffle(eligible)
        if eligible:
            per_doc.append(eligible)
    sample: list[PageRecord] = []
    while per_doc and len(sample) < limit:
        for pages in list(per_doc):
            if len(sample) >= limit:
                break
            sample.append(pages.pop())
            if not pages:
                per_doc.remove(pages)
    return sample


def render_needed_pages(
    blobs: dict[str, bytes], docs: list[DocRecord], run: Run, img_dir: Path
) -> None:
    for doc in docs:
        targets = [p for p in doc.pages if (p.label == "ocr" or p.proxy_sample)
                   and "a1_text" not in " ".join(p.errors)]
        if not targets:
            continue
        try:
            pdf = pdfium.PdfDocument(blobs[doc.doc_id])
        except Exception as exc:  # noqa: BLE001 - recorded by class
            run.error("render_open", exc, doc.doc_id, None)
            continue
        try:
            for page in targets:
                try:
                    elapsed = render_page(pdf, page.page_no - 1, img_dir / f"{page.key}.png")
                except Exception as exc:  # noqa: BLE001 - per-page failure recorded; continue
                    page.errors.append(run.error("render", exc, doc.doc_id, page.page_no))
                    continue
                page.rendered = True
                run.timings["a1_render_300dpi_ms"].append(elapsed)
        finally:
            pdf.close()


def build_ocr_jobs(docs: list[DocRecord], work: Path, seed: int) -> list[OcrJob]:
    jobs: list[OcrJob] = []
    text_dir, img_dir = work / "text", work / "img"
    index = 0
    for doc in docs:
        for page in doc.pages:
            if not page.rendered:
                continue
            index += 1
            common = {
                "key": page.key, "doc_id": doc.doc_id, "page_no": page.page_no,
                "image_path": str(img_dir / f"{page.key}.png"),
                "lexicon_path": str(work / "lexicon.txt"), "text_dir": str(text_dir),
            }
            if page.proxy_sample:
                # Reference: pdfminer text repaired to logical order. ref2: pypdfium2 as extracted.
                ref = str(text_dir / f"{page.key}_pdfminer_v2l.txt")
                ref2 = str(text_dir / f"{page.key}_pdfium.txt")
                jobs.extend(
                    OcrJob(kind="proxy", ref_path=ref, ref2_path=ref2, degradation=level,
                           seed=seed + 1000 * index + n, **common)
                    for n, level in enumerate(DEGRADATIONS)
                )
            else:
                jobs.append(OcrJob(kind="scanned", ref_path=None, ref2_path=None, degradation="clean",
                                   seed=seed, **common))
    return jobs


def run_ocr(jobs: list[OcrJob], workers: int, run: Run) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_ocr_job, job): job for job in jobs}
        for done, future in enumerate(as_completed(futures), start=1):
            job = futures[future]
            try:
                output = future.result()
            except Exception as exc:  # noqa: BLE001 - worker failure recorded by class; continue
                run.error(f"ocr_{job.kind}_{job.degradation}", exc, job.doc_id, job.page_no)
                continue
            for record in output["results"]:
                if "error" in record:
                    run.error(f"ocr_{job.kind}_{job.degradation}", record["error"],
                              job.doc_id, job.page_no)
            outputs.append(output)
            if done % 20 == 0 or done == len(jobs):
                run.log(f"ocr progress {done}/{len(jobs)}")
    return outputs


# --- Aggregation ---------------------------------------------------------------------------------


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def summarize_extractor(pages: list[PageRecord], source: str) -> dict[str, Any]:
    stats = [getattr(p, source) for p in pages if getattr(p, source)]
    reversed_flags = [getattr(p, f"reversed_{source}") for p in pages if getattr(p, source)]
    lex = [getattr(p, f"lex_{source}") for p in pages if getattr(p, source)]
    lex_reversed = sum(1 for fwd, rev in lex if fwd is not None and rev is not None and rev > fwd)
    arabic_ratio = [r for s in stats
                    if (r := _ratio(s["arabic_letters"], s["arabic_letters"] + s["latin_letters"]))
                    is not None]
    presentation = [r for s in stats
                    if (r := _ratio(s["presentation_forms"], s["arabic_letters"])) is not None]
    return {
        "pages_extracted": len(stats),
        "pages_with_text": sum(1 for s in stats if s["chars"] > 0),
        "pages_at_or_above_letter_threshold": sum(
            1 for s in stats
            if s["arabic_letters"] + s["latin_letters"] >= classify.MIN_LETTERS_TEXT_LAYER),
        "chars_total": sum(s["chars"] for s in stats),
        "chars_per_page": metrics.describe([float(s["chars"]) for s in stats], 1),
        "arabic_letters_total": sum(s["arabic_letters"] for s in stats),
        "arabic_letter_ratio_per_page": metrics.describe(arabic_ratio),
        "presentation_form_ratio_per_page": metrics.describe(presentation),
        "pages_with_presentation_forms": sum(1 for s in stats if s["presentation_forms"]),
        "presentation_forms_total": sum(s["presentation_forms"] for s in stats),
        "replacement_chars_total": sum(s["replacement_chars"] for s in stats),
        "pages_with_replacement_chars": sum(1 for s in stats if s["replacement_chars"]),
        "private_use_chars_total": sum(s["private_use_chars"] for s in stats),
        "pages_with_private_use_chars": sum(1 for s in stats if s["private_use_chars"]),
        "pages_reversal_suspected_positional": sum(reversed_flags),
        "pages_reversal_suspected_lexicon": lex_reversed,
        "positional_evidence_totals": sum_evidence(
            [getattr(p, f"evidence_{source}") for p in pages]),
        "lexicon_hit_forward": metrics.describe([f for f, _ in lex if f is not None]),
        "lexicon_hit_reversed_words": metrics.describe([r for _, r in lex if r is not None]),
    }


def sum_evidence(items: list[dict[str, int]]) -> dict[str, int]:
    keys = sorted({k for item in items for k in item})
    return {k: sum(item.get(k, 0) for item in items) for k in keys}


def summarize_issues(pages: list[PageRecord]) -> dict[str, Any]:
    """Normalization issue frequencies on text-layer pages (pypdfium2 text)."""
    keys = [k for k in normalize.char_issue_counts("") if k not in ("chars", "latin_letters")]
    out: dict[str, Any] = {}
    for key in keys:
        out[key] = {
            "chars": sum(p.pdfium.get(key, 0) for p in pages),
            "pages": sum(1 for p in pages if p.pdfium.get(key, 0)),
            "documents": len({p.doc_id for p in pages if p.pdfium.get(key, 0)}),
        }
    return out


def summarize_signals(signal_dicts: list[dict[str, int]]) -> dict[str, Any]:
    keys = sorted({k for s in signal_dicts for k in s})
    return {k: {"total": sum(s.get(k, 0) for s in signal_dicts),
                "pages": sum(1 for s in signal_dicts if s.get(k, 0))} for k in keys}


def summarize_ocr(outputs: list[dict[str, Any]], run: Run) -> tuple[dict[str, Any], dict[str, Any]]:
    proxy_rows: defaultdict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    scanned_rows: defaultdict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for output in outputs:
        if output["degradation"] != "clean":
            run.timings["degrade_ms"].append(output["degrade_ms"])
        for record in output["results"]:
            if "error" in record:
                continue
            if output["degradation"] == "clean":
                run.timings[f"a2_ocr_{record['lang']}_psm{record['psm']}_ms"].append(record["ms"])
            if output["kind"] == "proxy":
                proxy_rows[(output["degradation"], record["lang"], record["psm"])].append(record)
            else:
                scanned_rows[(record["lang"], record["psm"])].append(record)

    def values(rows: list[dict[str, Any]], key: str) -> list[float]:
        return [float(r[key]) for r in rows if r.get(key) is not None]

    proxy = [
        {"degradation": level, "lang": lang, "psm": psm, "pages": len(rows),
         "cer": metrics.describe(values(rows, "cer")),
         "wer": metrics.describe(values(rows, "wer")),
         "bag_recall": metrics.describe(values(rows, "bag_recall")),
         "mean_word_conf": metrics.describe(values(rows, "mean_conf"), 1),
         "lexicon_hit_rate": metrics.describe(values(rows, "lexicon_hit")),
         "lexicon_hit_rate_reversed_words": metrics.describe(values(rows, "lexicon_hit_reversed")),
         "ocr_ms": metrics.describe(values(rows, "ms"), 0),
         **({"orientation_check_ocr_word_recall": {
                 key: metrics.describe(values(rows, f"orient_{key}"))
                 for key in ("pdfminer_visual_to_logical", "pdfminer_as_extracted",
                             "pypdfium2_as_extracted")},
             "cer_vs_pypdfium2_as_extracted": metrics.describe(
                 values(rows, "cer_vs_pypdfium2_as_extracted")),
             "positional_evidence_totals": sum_evidence([r["evidence"] for r in rows])}
            if level == "clean" else {})}
        for (level, lang, psm), rows in sorted(proxy_rows.items())
    ]
    clean = [row for row in proxy if row["degradation"] == "clean" and row["cer"]["median"] is not None]
    best = min(clean, key=lambda row: row["cer"]["median"], default=None)
    best_key = (best["lang"], best["psm"]) if best else (LANGS[0], PSMS[-1])
    scanned = {
        "configs": [
            {"lang": lang, "psm": psm, "pages": len(rows),
             "pages_without_words": sum(1 for r in rows if not r["words"]),
             "pages_reversal_suspected": sum(1 for r in rows if r["reversed"]),
             "words_per_page": metrics.describe(values(rows, "words"), 0),
             "arabic_letters_per_page": metrics.describe(values(rows, "arabic_letters"), 0),
             "mean_word_conf": metrics.describe(values(rows, "mean_conf"), 1),
             "arabic_letter_ratio": metrics.describe(values(rows, "arabic_ratio")),
             "lexicon_hit_rate": metrics.describe(values(rows, "lexicon_hit")),
             "lexicon_hit_rate_reversed_words": metrics.describe(values(rows, "lexicon_hit_reversed")),
             "positional_evidence_totals": sum_evidence([r["evidence"] for r in rows]),
             "ocr_ms": metrics.describe(values(rows, "ms"), 0)}
            for (lang, psm), rows in sorted(scanned_rows.items())
        ],
        "signals_config": {"lang": best_key[0], "psm": best_key[1]},
        "signals": summarize_signals([r["signals"] for r in scanned_rows.get(best_key, [])]),
    }
    proxy_summary = {
        "results": proxy,
        "best_clean_config": {"lang": best_key[0], "psm": best_key[1]} if best else None,
    }
    return proxy_summary, scanned


def summarize(docs: list[DocRecord], run: Run, outputs: list[dict[str, Any]],
              lexicon_size: int, config: dict[str, Any]) -> dict[str, Any]:
    pages = [p for d in docs for p in d.pages]
    text_pages = [p for p in pages if p.label == "text"]
    ocr_pages = [p for p in pages if p.label == "ocr"]
    labels = [{p.label for p in d.pages} for d in docs if d.pages]
    sample = [p for p in pages if p.proxy_sample]
    proxy, scanned = summarize_ocr(outputs, run)
    proxy.update({
        "sample_pages": len(sample),
        "sample_documents": len({p.doc_id for p in sample}),
        "sample_pages_rendered": sum(1 for p in sample if p.rendered),
    })
    scanned["pages_needing_ocr"] = len(ocr_pages)
    scanned["pages_rendered"] = sum(1 for p in ocr_pages if p.rendered)
    agree = [d for d in docs if d.a0.get("pages") is not None and d.a1_pages is not None]
    return {
        "spike": "P-07 pdf extraction and OCR measurement",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "config": config,
        "versions": versions(),
        "corpus": {
            "documents": len(docs),
            "unique_documents": len({d.doc_id for d in docs}),
            "documents_failed_to_open_a1": sum(1 for d in docs if d.a1_error),
            "pages_total": len(pages),
            "size_mb_total": round(sum(d.size_bytes for d in docs) / 1_048_576, 2),
            "size_kb_per_document": metrics.describe([d.size_bytes / 1024 for d in docs], 0),
            "pages_per_document": metrics.describe([float(len(d.pages)) for d in docs], 1),
        },
        "a0_pypdf": {
            "documents_ok": sum(1 for d in docs if not d.a0_error),
            "documents_failed": sum(1 for d in docs if d.a0_error),
            **{f"documents_{flag}": sum(1 for d in docs if d.a0.get(flag))
               for flag in ("encrypted", "javascript", "embedded_files", "open_action",
                            "catalog_aa", "page_aa")},
            "documents_over_size_limit": sum(1 for d in docs if d.size_bytes > MAX_FILE_MB * 1_048_576),
            "documents_over_page_limit": sum(1 for d in docs if (d.a0.get("pages") or 0) > MAX_PAGES),
        },
        "a0_a1_page_count": {
            "documents_compared": len(agree),
            "documents_agree": sum(1 for d in agree if d.a0["pages"] == d.a1_pages),
            "documents_disagree": sum(1 for d in agree if d.a0["pages"] != d.a1_pages),
            "documents_pdfminer_page_count_differs": sum(
                1 for d in docs if d.a1_pages is not None and not d.pdfminer_error
                and sum(1 for p in d.pages if p.pdfminer) != d.a1_pages),
        },
        "classification": {
            "pages_text_layer": len(text_pages),
            "pages_need_ocr": len(ocr_pages),
            "pages_need_ocr_by_reason": dict(Counter(p.reason for p in ocr_pages)),
            "pages_need_ocr_with_zero_chars": sum(1 for p in ocr_pages if not p.pdfium.get("chars")),
            "pages_text_layer_latin_dominant": sum(
                1 for p in text_pages if p.pdfium["latin_letters"] > p.pdfium["arabic_letters"]),
            "pages_text_layer_likely_searchable_scan": sum(1 for p in text_pages if is_searchable_scan(p)),
            "pages_text_layer_image_area_at_least_half": sum(
                1 for p in text_pages if (p.image_area_ratio or 0) >= 0.5),
            "image_area_ratio_text_pages": metrics.describe(
                [p.image_area_ratio for p in text_pages if p.image_area_ratio is not None]),
            "image_area_ratio_ocr_pages": metrics.describe(
                [p.image_area_ratio for p in ocr_pages if p.image_area_ratio is not None]),
            "documents_all_text_layer": sum(1 for s in labels if s == {"text"}),
            "documents_all_need_ocr": sum(1 for s in labels if s == {"ocr"}),
            "documents_mixed": sum(1 for s in labels if s == {"text", "ocr"}),
            "documents_without_pages": sum(1 for d in docs if not d.pages),
        },
        "extraction_comparison": {
            "pypdfium2": summarize_extractor(pages, "pdfium"),
            "pdfminer_six": summarize_extractor(pages, "pdfminer"),
            "pdfminer_six_visual_to_logical": {
                "positional_evidence_totals": sum_evidence([p.evidence_v2l for p in pages]),
                "lexicon_source": "this text",
            },
            "documents_pdfminer_failed": sum(1 for d in docs if d.pdfminer_error),
            "text_pages_compared": sum(1 for p in text_pages if p.cross_cer is not None),
            "cer_pdfminer_vs_pypdfium2": metrics.describe(
                [p.cross_cer for p in text_pages if p.cross_cer is not None]),
            "bag_recall_pdfminer_vs_pypdfium2": metrics.describe(
                [p.cross_bag_recall for p in text_pages if p.cross_bag_recall is not None]),
        },
        "normalization_issues_text_pages": summarize_issues(text_pages),
        "signals_text_pages": summarize_signals([p.signals for p in text_pages]),
        "signals_text_pages_pypdfium2_as_extracted": summarize_signals(
            [p.signals_pdfium for p in text_pages if p.signals_pdfium]),
        "ocr_proxy": proxy,
        "scanned_pages": scanned,
        "lexicon_size": lexicon_size,
        "timing_ms": {step: {k: v for k, v in metrics.describe(values, 1).items()
                             if k in ("n", "median", "p95")}
                      for step, values in sorted(run.timings.items())},
        "errors": dict(sorted(run.errors.items())),
    }


def versions() -> dict[str, str]:
    out = {"python": sys.version.split()[0], "pdfium_build": str(pdfium.PDFIUM_INFO)}
    for name in PACKAGES:
        out[name] = metadata.version(name)
    out["tesseract"] = str(pytesseract.get_tesseract_version())
    out["tesseract_languages"] = ",".join(sorted(pytesseract.get_languages(config="")))
    return out


def write_pages_csv(docs: list[DocRecord], path: Path) -> None:
    """Per-page details: hashes and numbers only, no text. Stays in the work folder."""
    columns = ["doc_id", "page", "label", "reason", "pdfium_chars", "pdfium_arabic_letters",
               "pdfium_latin_letters", "pdfium_presentation_forms", "pdfium_replacement_chars",
               "pdfium_private_use_chars", "pdfminer_chars", "pdfminer_arabic_letters",
               "pdfminer_presentation_forms", "reversed_pdfium", "reversed_pdfminer",
               "lex_fwd_pdfium", "lex_rev_pdfium", "lex_fwd_pdfminer", "lex_rev_pdfminer",
               "image_area_ratio", "cross_cer", "rendered", "proxy_sample", "errors"]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(columns)
        for doc in docs:
            for p in doc.pages:
                writer.writerow([
                    p.doc_id, p.page_no, p.label, p.reason, p.pdfium.get("chars"),
                    p.pdfium.get("arabic_letters"), p.pdfium.get("latin_letters"),
                    p.pdfium.get("presentation_forms"), p.pdfium.get("replacement_chars"),
                    p.pdfium.get("private_use_chars"), p.pdfminer.get("chars"),
                    p.pdfminer.get("arabic_letters"), p.pdfminer.get("presentation_forms"),
                    p.reversed_pdfium, p.reversed_pdfminer, *p.lex_pdfium, *p.lex_pdfminer,
                    p.image_area_ratio, p.cross_cer, p.rendered, p.proxy_sample,
                    ";".join(p.errors),
                ])


# --- Main ----------------------------------------------------------------------------------------


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="P-07 spike (not production)")
    parser.add_argument("--input", type=Path, default=Path("/in"))
    parser.add_argument("--work", type=Path, default=Path("/work"))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--proxy-pages", type=int, default=PROXY_MAX_PAGES)
    parser.add_argument("--seed", type=int, default=SEED)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    silence_third_party_output()
    work: Path = args.work
    text_dir, img_dir = work / "text", work / "img"
    text_dir.mkdir(parents=True, exist_ok=True)
    img_dir.mkdir(parents=True, exist_ok=True)
    (work / "summary.json").unlink(missing_ok=True)  # never leave a stale summary behind
    run = Run(guard.GuardedLog(work / "run.log"))
    started = time.perf_counter()

    paths = sorted(p for p in args.input.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    run.log(f"start documents={len(paths)} workers={args.workers} seed={args.seed}")
    if not paths:
        run.log("no PDF files found - nothing written")
        return 1

    docs: list[DocRecord] = []
    blobs: dict[str, bytes] = {}
    for number, path in enumerate(paths, start=1):
        try:
            data = path.read_bytes()
        except OSError as exc:
            run.error("read_file", exc, f"file{number:03d}", None)
            continue
        doc = process_document(data, run, text_dir)
        if doc.doc_id in blobs:
            run.log(f"duplicate content doc={doc.doc_id}")
        blobs[doc.doc_id] = data
        cross_compare(doc, text_dir)
        docs.append(doc)
        text_n = sum(1 for p in doc.pages if p.label == "text")
        run.log(f"doc {number}/{len(paths)} id={doc.doc_id} pages={len(doc.pages)} "
                f"text={text_n} ocr={len(doc.pages) - text_n} a0_pages={doc.a0.get('pages')}")

    lexicon_size = build_and_apply_lexicon(docs, text_dir, work / "lexicon.txt")
    for page in choose_proxy_sample(docs, args.proxy_pages, args.seed):
        page.proxy_sample = True
    render_needed_pages(blobs, docs, run, img_dir)
    blobs.clear()
    jobs = build_ocr_jobs(docs, work, args.seed)
    run.log(f"lexicon words={lexicon_size} ocr_jobs={len(jobs)}")
    outputs = run_ocr(jobs, args.workers, run)

    write_pages_csv(docs, work / "pages.csv")
    config = {
        "seed": args.seed, "render_dpi": RENDER_DPI, "strong_dpi": STRONG_DPI,
        "proxy_max_pages": args.proxy_pages, "proxy_min_arabic_letters": PROXY_MIN_ARABIC_LETTERS,
        "min_letters_text_layer": classify.MIN_LETTERS_TEXT_LAYER,
        "max_bad_char_ratio": classify.MAX_BAD_CHAR_RATIO,
        "searchable_scan_image_ratio": SEARCHABLE_SCAN_IMAGE_RATIO,
        "tesseract_oem": 1, "langs": list(LANGS), "psms": list(PSMS),
        "degradations": list(DEGRADATIONS), "workers": args.workers,
    }
    summary = summarize(docs, run, outputs, lexicon_size, config)
    summary["wall_clock_s"] = round(time.perf_counter() - started, 1)
    try:
        guard.write_summary(work / "summary.json", summary)
    except guard.GuardError:
        run.log("summary REFUSED by the output guard - summary.json not written")
        return 3
    run.log(f"done errors={sum(run.errors.values())} wall_clock_s={summary['wall_clock_s']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
