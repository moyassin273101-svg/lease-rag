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
from typing import Final

from lease_rag.dev import synthetic_words as w
from lease_rag.dev.data import CITIES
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


def _islamic_to_jd(year: int, month: int, day: int) -> float:
    return (
        day
        + math.ceil(29.5 * (month - 1))
        + (year - 1) * 354
        + math.floor((3 + 11 * year) / 30)
        + 1948439.5
        - 1
    )


def to_hijri(day: date) -> tuple[int, int, int]:
    """Tabular (arithmetic) Islamic calendar; good enough for synthetic documents."""
    jd = math.floor(day.toordinal() + 1721424.5) + 0.5
    year = math.floor((30 * (jd - 1948439.5) + 10646) / 10631)
    month = min(12, math.ceil((jd - (29 + _islamic_to_jd(year, 1, 1))) / 29.5) + 1)
    month = max(1, month)
    hday = int(jd - _islamic_to_jd(year, month, 1) + 1)
    return year, month, hday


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

    def truth(self, kind: str) -> dict[str, object]:
        return {
            "key": self.key,
            "kind": kind,
            "contract_number": self.contract_number,
            "city_code": self.city_code,
            "previous_contract_number": self.previous_contract_number,
            "page_count": len(self.pages),
            "fields": [asdict(f) for f in self.fields],
        }


def _person(rng: random.Random) -> str:
    return f"{rng.choice(w.GIVEN_NAMES)} {rng.choice(w.FAMILY_NAMES)}"


def build_contract(
    rng: random.Random, index: int, previous: "SyntheticContract | None"
) -> SyntheticContract:
    """One contract. With ``previous``, a renewal of it: same parties and city, new term."""
    cities = list(CITIES)
    if previous is None:
        city = rng.choice(cities)
        lessor = rng.choice(w.COMPANIES)
        lessee = _person(rng)
        unit = f"{rng.choice('ABCD')}-{rng.randint(1, 40)}"
        district = rng.choice(w.DISTRICTS)
        start = date(2024, 1, 1) + timedelta(days=rng.randint(0, 600))
        rent = rng.randrange(24_000, 180_000, 1_000)
    else:
        city = next(c for c in cities if c.code == previous.city_code)
        lessor = next(f.value for f in previous.fields if f.name == "lessor_name")
        lessee = next(f.value for f in previous.fields if f.name == "lessee_name")
        unit = next(f.value for f in previous.fields if f.name == "unit_number")
        district = rng.choice(w.DISTRICTS)
        prev_end = date.fromisoformat(
            next(f.value for f in previous.fields if f.name == "end_date_gregorian")
        )
        start = prev_end + timedelta(days=1)
        rent = int(next(f.value for f in previous.fields if f.name == "annual_rent")) + 2_000
    other_city = rng.choice([c for c in cities if c.code != city.code])
    end = start + timedelta(days=364)
    hy, hm, hd = to_hijri(start)
    number = f"RC-{100000 + index * 37 + rng.randint(0, 36)}"

    contract = SyntheticContract(
        key=f"syn-{index:03d}",
        contract_number=number,
        city_code=city.code,
        city_name_ar=city.name_ar,
        lessor_city_code=other_city.code,
        previous_contract_number=previous.contract_number if previous else None,
    )
    start_text = f"{start:%Y/%m/%d} {w.GREGORIAN_MARK}"
    hijri_text = f"{hy:04d}/{hm:02d}/{hd:02d} {w.HIJRI_MARK}"
    page1 = [
        w.TITLE,
        f"{w.CONTRACT_NUMBER_LABEL}: {number}",
    ]
    if previous is not None:
        page1.append(f"{w.PREVIOUS_CONTRACT_LABEL}: {previous.contract_number}")
    page1 += [
        f"{w.LESSOR_LABEL}: {lessor}",
        f"{w.LESSOR_ADDRESS_LABEL}: {w.CITY_WORD} {other_city.name_ar} - {rng.choice(w.DISTRICTS)}",
        f"{w.LESSEE_LABEL}: {lessee}",
        f"{w.PROPERTY_LOCATION_LABEL}: {w.CITY_WORD} {city.name_ar} - {district}",
        f"{w.UNIT_LABEL}: {unit}",
    ]
    clause_lines: list[list[str]] = []
    for position, (title, body) in enumerate(w.CLAUSES):
        lines = [f"{w.CLAUSE_WORD} {w.ORDINALS[position]}: {title}", body]
        if position == 0:
            lines += [
                f"{w.START_LABEL}: {start_text} الموافق {hijri_text}",
                f"{w.END_LABEL}: {end:%Y/%m/%d} {w.GREGORIAN_MARK}",
            ]
        if position == 1:
            lines.append(f"{w.RENT_LABEL}: {rent:,} {w.RIYAL}")
        clause_lines.append(lines)
    page2 = [line for lines in clause_lines[:4] for line in lines]
    page3 = [line for lines in clause_lines[4:] for line in lines]
    page3 += ["", w.SIGNATURES, f"{w.LESSOR_LABEL}: {lessor}", f"{w.LESSEE_LABEL}: {lessee}"]
    contract.pages = [page1, page2, page3]
    contract.fields = [
        TruthField("contract_number", number, 1),
        TruthField("lessor_name", lessor, 1),
        TruthField("lessee_name", lessee, 1),
        TruthField("unit_number", unit, 1),
        TruthField("start_date_gregorian", start.isoformat(), 2),
        TruthField("end_date_gregorian", end.isoformat(), 2),
        TruthField("start_date_hijri", f"{hy:04d}-{hm:02d}-{hd:02d}", 2),
        TruthField("annual_rent", str(rent), 2),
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


def text_layer_pdf(contract: SyntheticContract) -> bytes:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    if FONT_NAME not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_FILE)))
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1)
    pdf.setTitle("Synthetic lease contract")
    for lines in contract.pages:
        pdf.setFont(FONT_NAME, FONT_SIZE)
        y = PAGE_HEIGHT - MARGIN
        for line in lines:
            if line:
                pdf.drawRightString(PAGE_WIDTH - MARGIN, y, _visual(line))
            y -= LINE_HEIGHT
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def scanned_pdf(text_pdf: bytes, seed: int) -> bytes:
    """Each page rendered at 300 dpi, rotated slightly, speckled; no text layer."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageDraw
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    rng = random.Random(seed)  # noqa: S311 (synthetic noise, not security)
    buffer = io.BytesIO()
    out = canvas.Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1)
    document = pdfium.PdfDocument(text_pdf)
    try:
        for index in range(len(document)):
            image = document[index].render(scale=SCAN_DPI / 72).to_pil().convert("L")
            image = image.rotate(
                rng.uniform(-0.6, 0.6), fillcolor=255, resample=Image.Resampling.BILINEAR
            )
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


def write_set(out: Path, count: int, seed: int, scanned_every: int) -> list[Path]:
    """Write the PDFs and their ground truth; returns the PDF paths."""
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for position, contract in enumerate(build_set(count, seed), start=1):
        text_pdf = text_layer_pdf(contract)
        scanned = scanned_every > 0 and position % scanned_every == 0
        kind = "scanned" if scanned else "text"
        data = scanned_pdf(text_pdf, seed * 1000 + position) if scanned else text_pdf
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
