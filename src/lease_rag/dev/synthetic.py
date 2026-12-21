"""Synthetic Arabic lease contracts as PDF (development and tests only, P-14).

    python -m lease_rag.dev.synthetic --out DIR [--count 12] [--seed 7] [--scanned-every 3]

Refuses to run unless ``LEASE_ENVIRONMENT=development``. Every value is invented (rule 15).

Two kinds of PDF per contract:

- **text-layer**: drawn with reportlab and the vendored Amiri font (OFL, ``fonts/OFL.txt``),
  shaped by arabic-reshaper and written in **visual order** (glyphs left to right), which is how
  the real contracts store their text layer (spike F-16). The visual order is produced by
  ``reading_order.repair_line``, which is its own inverse for these lines.
- **scanned-style**: the same pages rendered to images at 300 dpi (pypdfium2), slightly rotated and
  speckled (Pillow), placed in a PDF without a text layer, so they need OCR.

Each contract also gets a ground-truth JSON (field values and the page of each) for the tests and
the evaluation harness. Output is deterministic for a seed (reportlab's invariant mode).
"""

import argparse
import io
import json
import math
import os
import random
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Final

from lease_rag.dev import synthetic_words as w
from lease_rag.dev.data import CITIES
from lease_rag.domain.hijri import to_hijri
from lease_rag.ingestion.reading_order import repair_line

FONT_FILE: Final = Path(__file__).with_name("fonts") / "Amiri-Regular.ttf"
FONT_NAME: Final = "Amiri"
PAGE_WIDTH: Final = 595.27  # A4 in points
PAGE_HEIGHT: Final = 841.89
MARGIN: Final = 56.0
FONT_SIZE: Final = 13.0
LINE_HEIGHT: Final = 24.0
SCAN_DPI: Final = 300


class NotDevelopment(RuntimeError):
    pass


def require_development() -> None:
    if os.environ.get("LEASE_ENVIRONMENT") != "development":
        raise NotDevelopment("the synthetic generator runs only with LEASE_ENVIRONMENT=development")


# --- Calendar ---------------------------------------------------------------------------------


# The calendar lives in lease_rag.domain.hijri (shared with the chat filters, P-19).


# --- Contract model ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TruthField:
    name: str
    value: str
    page: int


@dataclass
class SyntheticContract:
    key: str
    contract_number: str
    city_code: str
    city_name_ar: str
    lessor_city_code: str
    pages: list[list[str]] = field(default_factory=list)
    fields: list[TruthField] = field(default_factory=list)
    previous_contract_number: str | None = None
    # P-19 C: how each page is drawn ("plain", "table", "two_column") and where each clause and
    # value is, so questions find the page whatever the template.
    page_layouts: list[str] = field(default_factory=list)
    topic_pages: dict[str, int] = field(default_factory=dict)
    template: str = "classic"
    handwritten: bool = False  # a scanned copy is drawn "handwritten-style"

    def truth(self, kind: str) -> dict[str, object]:
        return {
            "key": self.key,
            "kind": kind,
            "template": self.template,
            "contract_number": self.contract_number,
            "city_code": self.city_code,
            "previous_contract_number": self.previous_contract_number,
            "page_count": len(self.pages),
            "topic_pages": self.topic_pages,
            "fields": [asdict(f) for f in self.fields],
        }

    def page_of(self, topic: str) -> int:
        """The page of a clause (``maintenance``) or a field (``unit_number``)."""
        if topic in self.topic_pages:
            return self.topic_pages[topic]
        return next(f.page for f in self.fields if f.name == topic)


# A fixed "today" for the generated terms, so a seed always gives the same statuses' mix.
REFERENCE_DATE: Final = date(2026, 12, 1)
TEMPLATES: Final = ("classic", "table", "two_column", "hijri_first")


def _person(rng: random.Random) -> str:
    return f"{rng.choice(w.GIVEN_NAMES)} {rng.choice(w.FAMILY_NAMES)}"


def _below_thousand(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(w.HUNDREDS[n // 100])
        n %= 100
    if 10 <= n < 20:
        parts.append(w.TEENS[n - 10])
    elif n:
        unit, ten = n % 10, n // 10
        if unit and ten:
            parts.append(f"{w.UNITS[unit]} و{w.TENS[ten]}")
        else:
            parts.append(w.UNITS[unit] or w.TENS[ten])
    return " و".join(parts)


def amount_in_words(riyals: int) -> str:
    """Whole riyals in Arabic words, e.g. 48500 -> "ثمانية وأربعون ألفا وخمسمائة ريال"."""
    thousands, rest = divmod(riyals, 1000)
    parts = []
    if thousands == 1:
        parts.append("ألف")
    elif thousands == 2:
        parts.append("ألفان")
    elif 3 <= thousands <= 10:
        parts.append(f"{_below_thousand(thousands)} آلاف")
    elif thousands:
        parts.append(f"{_below_thousand(thousands)} ألف")
    if rest:
        parts.append(_below_thousand(rest))
    return " و".join(parts) + f" {w.RIYAL}"


def _heading(style: int, position: int, title: str) -> str:
    if style == 0:
        return f"{w.CLAUSE_WORD} {w.ORDINALS[position]}: {title}"
    if style == 1:
        return f"{w.ARTICLE_WORD} {w.ORDINALS_FEMININE[position]}: {title}"
    if style == 2:
        return f"{w.ARTICLE_WORD} ({position + 1}): {title}"
    return f"{w.ORDINAL_ADVERBS[position]}: {title}"


def _term(rng: random.Random, index: int) -> tuple[date, date]:
    """A start and end: 1 to 3 years, spread over 2021-2026; one in six ends in the next three
    months (near expiry)."""
    years = rng.choice((1, 1, 2, 3))
    if index % 6 == 5:
        end = REFERENCE_DATE + timedelta(days=rng.randint(10, 90))
        start = end - timedelta(days=365 * years - 1)
    else:
        start = date(2021, 1, 1) + timedelta(days=rng.randint(0, 2100))
        end = start + timedelta(days=365 * years - 1)
    return start, end


def build_contract(
    rng: random.Random, index: int, previous: "SyntheticContract | None"
) -> SyntheticContract:
    """One contract. With ``previous``, a renewal of it: same parties, unit and city, a new term
    starting the day after the previous one ends, and a higher rent. The template (layout,
    section order, wording, heading style, date order) is drawn from ``rng``."""
    cities = list(CITIES)
    if previous is None:
        city = rng.choice(cities)
        lessor = rng.choice(w.COMPANIES)
        lessee = _person(rng)
        unit = f"{rng.choice('ABCD')}-{rng.randint(1, 40)}"
        start, end = _term(rng, index)
        rent = rng.randrange(18_000, 450_000, 500)
    else:
        city = next(c for c in cities if c.code == previous.city_code)
        lessor = next(f.value for f in previous.fields if f.name == "lessor_name")
        lessee = next(f.value for f in previous.fields if f.name == "lessee_name")
        unit = next(f.value for f in previous.fields if f.name == "unit_number")
        prev_end = date.fromisoformat(
            next(f.value for f in previous.fields if f.name == "end_date_gregorian")
        )
        start = prev_end + timedelta(days=1)
        end = start + timedelta(days=365 * rng.choice((1, 2)) - 1)
        rent = int(next(f.value for f in previous.fields if f.name == "annual_rent")) + 500 * (
            rng.randint(2, 12)
        )
    district = rng.choice(w.DISTRICTS)
    other_city = rng.choice([c for c in cities if c.code != city.code])
    hy, hm, hd = to_hijri(start)
    number = f"RC-{100000 + index * 37 + rng.randint(0, 36)}"
    template = TEMPLATES[(index + rng.randint(0, 3)) % len(TEMPLATES)]
    heading_style = rng.randrange(4)
    wording = rng.randrange(2)

    contract = SyntheticContract(
        key=f"syn-{index:03d}",
        contract_number=number,
        city_code=city.code,
        city_name_ar=city.name_ar,
        lessor_city_code=other_city.code,
        previous_contract_number=previous.contract_number if previous else None,
        template=template,
        handwritten=index % 5 == 0,
    )
    gregorian = f"{start:%Y/%m/%d} {w.GREGORIAN_MARK}"
    hijri = f"{hy:04d}/{hm:02d}/{hd:02d} {w.HIJRI_MARK}"
    page1 = [rng.choice(w.TITLES), f"{w.CONTRACT_NUMBER_LABEL}: {number}"]
    if previous is not None:
        page1.append(f"{w.PREVIOUS_CONTRACT_LABEL}: {previous.contract_number}")
    page1 += [
        f"{w.LESSOR_LABEL}: {lessor}",
        f"{w.LESSOR_ADDRESS_LABEL}: {w.CITY_WORD} {other_city.name_ar} - {rng.choice(w.DISTRICTS)}",
        f"{w.LESSEE_LABEL}: {lessee}",
        f"{w.PROPERTY_LOCATION_LABEL}: {w.CITY_WORD} {city.name_ar} - {district}",
        f"{w.UNIT_LABEL}: {unit}",
    ]
    # Section order: the term and the rent first (either order), the rest shuffled.
    head = ["duration", "rent"] if rng.random() < 0.6 else ["rent", "duration"]
    tail = list(w.CLAUSE_KEYS[2:])
    rng.shuffle(tail)
    order = head + tail
    titles = dict(zip(w.CLAUSE_KEYS, (t for t, _ in w.CLAUSES), strict=True))
    blocks: list[tuple[str, list[str]]] = []
    for position, key in enumerate(order):
        lines = [_heading(heading_style, position, titles[key]), w.CLAUSE_VARIANTS[key][wording]]
        if key == "duration":
            if template == "hijri_first":
                lines.append(f"{w.START_LABEL}: {hijri} الموافق {gregorian}")
            else:
                lines.append(f"{w.START_LABEL}: {gregorian} الموافق {hijri}")
            lines.append(f"{w.END_LABEL}: {end:%Y/%m/%d} {w.GREGORIAN_MARK}")
        if key == "rent":
            amount = f"{rent:,} {w.RIYAL}"
            if rng.random() < 0.5:
                amount += f" ({w.IN_WORDS} {amount_in_words(rent)})"
            lines.append(f"{w.RENT_LABEL}: {amount}")
            if template == "table":
                half = rent // 2
                second = start + timedelta(days=182)
                lines += [
                    w.PAYMENT_TABLE_TITLE,
                    " | ".join(w.PAYMENT_TABLE_HEAD),
                    f"{w.INSTALMENTS[0]} | {start:%Y/%m/%d} | {half:,} {w.RIYAL}",
                    f"{w.INSTALMENTS[1]} | {second:%Y/%m/%d} | {rent - half:,} {w.RIYAL}",
                ]
        blocks.append((key, lines))
    split = 4 if template != "two_column" else 5
    page2 = [line for _, lines in blocks[:split] for line in lines]
    page3 = [line for _, lines in blocks[split:] for line in lines]
    if contract.handwritten:
        page3.append(rng.choice(w.NOTES_HANDWRITTEN))
    page3 += ["", w.SIGNATURES, f"{w.LESSOR_LABEL}: {lessor}", f"{w.LESSEE_LABEL}: {lessee}"]
    contract.pages = [page1, page2, page3]
    contract.page_layouts = [
        "table" if template == "table" else "plain",
        "two_column" if template == "two_column" else "plain",
        "plain",
    ]
    contract.topic_pages = {key: (2 if i < split else 3) for i, (key, _) in enumerate(blocks)}
    term_page = contract.topic_pages["duration"]
    rent_page = contract.topic_pages["rent"]
    contract.fields = [
        TruthField("contract_number", number, 1),
        TruthField("lessor_name", lessor, 1),
        TruthField("lessee_name", lessee, 1),
        TruthField("unit_number", unit, 1),
        TruthField("start_date_gregorian", start.isoformat(), term_page),
        TruthField("end_date_gregorian", end.isoformat(), term_page),
        TruthField("start_date_hijri", f"{hy:04d}-{hm:02d}-{hd:02d}", term_page),
        TruthField("annual_rent", str(rent), rent_page),
    ]
    if previous is not None:
        contract.fields.append(TruthField("previous_contract_number", previous.contract_number, 1))
    return contract


def build_set(count: int, seed: int) -> list[SyntheticContract]:
    """``count`` contracts; every fourth one renews the one before it (renewal pairs)."""
    rng = random.Random(seed)  # noqa: S311 (synthetic data, not security)
    contracts: list[SyntheticContract] = []
    for index in range(1, count + 1):
        previous = contracts[-1] if index % 4 == 0 and contracts else None
        contracts.append(build_contract(rng, index, previous))
    return contracts


# --- PDF output -------------------------------------------------------------------------------


def _visual(line: str) -> str:
    """Logical Arabic line -> shaped glyphs in visual (left-to-right) order."""
    import arabic_reshaper

    return repair_line(arabic_reshaper.reshape(line))


def _fit(line: str, width: float) -> list[str]:
    """A logical line wrapped by words to ``width`` points (Amiri, the page font size)."""
    from reportlab.pdfbase import pdfmetrics

    words, out, current = line.split(" "), [], ""
    for word in words:
        trial = f"{current} {word}".strip()
        if current and pdfmetrics.stringWidth(_visual(trial), FONT_NAME, FONT_SIZE) > width:
            out.append(current)
            current = word
        else:
            current = trial
    if current:
        out.append(current)
    return out


def _draw_page(pdf: "Any", lines: list[str], layout: str) -> None:
    right = PAGE_WIDTH - MARGIN
    y = PAGE_HEIGHT - MARGIN
    if layout == "two_column":
        # Right column first (Arabic reading order), then the left; a rule between them.
        gutter = 18.0
        width = (PAGE_WIDTH - 2 * MARGIN - gutter) / 2
        middle = (len(lines) + 1) // 2
        top = y
        for column, part in enumerate((lines[:middle], lines[middle:])):
            x = right - column * (width + gutter)
            y = top
            for line in part:
                for piece in _fit(line, width) if line else [""]:
                    if piece:
                        pdf.drawRightString(x, y, _visual(piece))
                    y -= LINE_HEIGHT
        pdf.line(PAGE_WIDTH / 2, top + 6, PAGE_WIDTH / 2, MARGIN)
        return
    for line in lines:
        if not line:
            y -= LINE_HEIGHT
            continue
        if layout == "table" or " | " in line:
            # A bordered row: the label and value cells of page 1, or a payment table row.
            pdf.rect(MARGIN, y - 7, PAGE_WIDTH - 2 * MARGIN, LINE_HEIGHT, stroke=1, fill=0)
        if " | " in line:
            cells = line.split(" | ")
            width = (PAGE_WIDTH - 2 * MARGIN) / len(cells)
            for position, cell in enumerate(cells):
                pdf.drawRightString(right - position * width - 6, y, _visual(cell))
                if position:
                    x = right - position * width
                    pdf.line(x, y - 7, x, y - 7 + LINE_HEIGHT)
        else:
            for piece in _fit(line, PAGE_WIDTH - 2 * MARGIN - 12):
                pdf.drawRightString(right - (6 if layout == "table" else 0), y, _visual(piece))
                y -= LINE_HEIGHT
            continue
        y -= LINE_HEIGHT


def text_layer_pdf(contract: SyntheticContract) -> bytes:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    if FONT_NAME not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_FILE)))
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1)
    pdf.setTitle("Synthetic lease contract")
    layouts = contract.page_layouts or ["plain"] * len(contract.pages)
    for lines, layout in zip(contract.pages, layouts, strict=True):
        pdf.setFont(FONT_NAME, FONT_SIZE)
        pdf.setLineWidth(0.6)
        _draw_page(pdf, lines, layout)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def scanned_pdf(text_pdf: bytes, seed: int, handwritten: bool = False) -> bytes:
    """Each page rendered at 300 dpi, rotated slightly, speckled; no text layer. With
    ``handwritten``, a rougher "handwritten-style" copy: a larger tilt, wavy lines (each row of
    pixels shifted), thicker strokes, and blur."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageDraw, ImageFilter
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    rng = random.Random(seed)  # noqa: S311 (synthetic noise, not security)
    buffer = io.BytesIO()
    out = canvas.Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1)
    document = pdfium.PdfDocument(text_pdf)
    try:
        for index in range(len(document)):
            image = document[index].render(scale=SCAN_DPI / 72).to_pil().convert("L")
            tilt = 1.8 if handwritten else 0.6
            image = image.rotate(
                rng.uniform(-tilt, tilt), fillcolor=255, resample=Image.Resampling.BILINEAR
            )
            if handwritten:
                image = _wavy(image, rng).filter(ImageFilter.MinFilter(3))
                image = image.filter(ImageFilter.GaussianBlur(0.8))
            draw = ImageDraw.Draw(image)
            for _ in range(image.width * image.height // 4000):
                x, y = rng.randrange(image.width), rng.randrange(image.height)
                draw.point((x, y), fill=rng.randint(0, 120))
            jpeg = io.BytesIO()
            image.save(jpeg, format="JPEG", quality=70)
            jpeg.seek(0)
            out.drawImage(ImageReader(jpeg), 0, 0, width=PAGE_WIDTH, height=PAGE_HEIGHT)
            out.showPage()
    finally:
        document.close()
    out.save()
    return buffer.getvalue()


def _wavy(image: "Any", rng: random.Random) -> "Any":
    """Bands of rows shifted along a slow wave: lines that are not quite straight."""
    from PIL import Image

    out = Image.new("L", image.size, 255)
    phase, band = rng.uniform(0, 6.28), 12
    for top in range(0, image.height, band):
        shift = int(6 * math.sin(phase + top / 140))
        strip = image.crop((0, top, image.width, min(image.height, top + band)))
        out.paste(strip, (shift, top))
    return out


def scan_kind(contract: SyntheticContract, position: int, scanned_every: int) -> str:
    """``scanned`` for every ``scanned_every``-th contract (1-based) and every handwritten-style
    one; otherwise ``text``. The evaluation uses the same rule to label its questions."""
    every = scanned_every > 0 and position % scanned_every == 0
    return "scanned" if every or contract.handwritten else "text"


def write_set(out: Path, count: int, seed: int, scanned_every: int) -> list[Path]:
    """Write the PDFs and their ground truth; returns the PDF paths."""
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for position, contract in enumerate(build_set(count, seed), start=1):
        text_pdf = text_layer_pdf(contract)
        kind = scan_kind(contract, position, scanned_every)
        scanned = kind == "scanned"
        data = (
            scanned_pdf(text_pdf, seed * 1000 + position, contract.handwritten)
            if scanned
            else text_pdf
        )
        pdf_path = out / f"{contract.key}-{kind}.pdf"
        pdf_path.write_bytes(data)
        truth = json.dumps(contract.truth(kind), ensure_ascii=False, indent=2) + "\n"
        pdf_path.with_suffix(".json").write_text(truth, encoding="utf-8")
        written.append(pdf_path)
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lease_rag.dev.synthetic")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--scanned-every", type=int, default=3)
    arguments = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        require_development()
    except NotDevelopment as error:
        sys.stderr.write(f"{error}\n")
        return 2
    paths = write_set(arguments.out, arguments.count, arguments.seed, arguments.scanned_every)
    sys.stdout.write(f"wrote {len(paths)} synthetic contracts\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
