"""Unit tests for the P-07 spike helpers. Synthetic strings only (CLAUDE.md rule 15).

Run inside the spike container:  python -m unittest discover -s tests -v

Arabic test strings are built from named code points, so this file holds no Arabic text apart
from the keyword allow-list imported from guard.py.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import classify
import guard
import metrics
import normalize
from PIL import Image

import run_spike

ALEF, BA, TA, JEEM, DAL, RA = "\u0627", "\u0628", "\u062a", "\u062c", "\u062f", "\u0631"
SEEN, AIN, QAF, KAF, LAM, MEEM = "\u0633", "\u0639", "\u0642", "\u0643", "\u0644", "\u0645"
NOON, HA, WAW, YA = "\u0646", "\u0647", "\u0648", "\u064a"
ALEF_HAMZA_ABOVE, ALEF_HAMZA_BELOW, ALEF_MADDA = "\u0623", "\u0625", "\u0622"
TA_MARBUTA, ALEF_MAQSURA, TATWEEL = "\u0629", "\u0649", "\u0640"
FATHA, SHADDA = "\u064e", "\u0651"
PERSIAN_YA, PERSIAN_KAF = "\u06cc", "\u06a9"
LAM_ALEF_LIGATURE = "\ufefb"  # presentation form: lam + alef, isolated
BA_INITIAL_FORM = "\ufe91"  # presentation form: ba, initial

WORD_AQD = AIN + QAF + DAL  # "contract" (synthetic single word)
WORD_MADRASA = MEEM + DAL + RA + SEEN + TA_MARBUTA  # ends with ta marbuta
WORD_ALBAB = ALEF + LAM + BA + ALEF + BA  # starts with the definite article


class NormalizeTests(unittest.TestCase):
    def test_nfkc_maps_presentation_forms_to_base_letters(self) -> None:
        self.assertEqual(normalize.nfkc(LAM_ALEF_LIGATURE), LAM + ALEF)
        self.assertEqual(normalize.nfkc(BA_INITIAL_FORM), BA)

    def test_tatweel_removed(self) -> None:
        self.assertEqual(normalize.remove_tatweel(AIN + TATWEEL + TATWEEL + QAF + DAL), WORD_AQD)

    def test_diacritics_removed_only_in_search_copy(self) -> None:
        marked = AIN + FATHA + QAF + SHADDA + DAL
        self.assertEqual(normalize.normalize_search(marked), WORD_AQD)
        self.assertEqual(normalize.normalize_display(marked), marked)

    def test_alef_hamza_variants_unified(self) -> None:
        for variant in (ALEF_HAMZA_ABOVE, ALEF_HAMZA_BELOW, ALEF_MADDA, "\u0671"):
            self.assertEqual(normalize.normalize_search(variant + BA), ALEF + BA)

    def test_alef_maqsura_and_ta_marbuta_for_matching(self) -> None:
        self.assertEqual(normalize.normalize_search(AIN + LAM + ALEF_MAQSURA), AIN + LAM + YA)
        self.assertEqual(normalize.normalize_search(WORD_MADRASA), MEEM + DAL + RA + SEEN + HA)
        self.assertEqual(normalize.normalize_display(WORD_MADRASA), WORD_MADRASA)

    def test_persian_variants_mapped(self) -> None:
        self.assertEqual(normalize.normalize_search(PERSIAN_KAF + PERSIAN_YA), KAF + YA)

    def test_digits_both_directions(self) -> None:
        arabic_indic = "\u0661\u0664\u0664\u0665"
        self.assertEqual(normalize.to_western_digits(arabic_indic), "1445")
        self.assertEqual(normalize.to_western_digits("\u06f2\u06f0"), "20")
        self.assertEqual(normalize.to_arabic_indic_digits("1445"), arabic_indic)
        self.assertEqual(normalize.normalize_search(arabic_indic), "1445")
        self.assertEqual(normalize.normalize_display(arabic_indic), arabic_indic)

    def test_whitespace_and_invisible_controls(self) -> None:
        text = f"  {WORD_AQD}\u200f \r\n\t{WORD_AQD}\u200b "
        self.assertEqual(normalize.normalize_search(text), f"{WORD_AQD} {WORD_AQD}")

    def test_search_normalization_is_idempotent(self) -> None:
        text = ALEF_HAMZA_BELOW + TATWEEL + YA + FATHA + JEEM + ALEF + RA + " \u0661\u0662 " + LAM_ALEF_LIGATURE
        once = normalize.normalize_search(text)
        self.assertEqual(normalize.normalize_search(once), once)

    def test_visual_to_logical_reverses_arabic_lines_and_keeps_ltr_runs(self) -> None:
        logical = f"{WORD_ALBAB} 12/03/2024 {WORD_AQD} lease 45"
        visual = f"45 lease {WORD_AQD[::-1]} 12/03/2024 {WORD_ALBAB[::-1]}"
        self.assertEqual(normalize.visual_to_logical(visual), logical)

    def test_visual_to_logical_keeps_ligature_as_one_unit(self) -> None:
        visual = BA + LAM_ALEF_LIGATURE  # logical order: lam-alef ligature, then ba
        repaired = normalize.visual_to_logical(visual)
        self.assertEqual(normalize.normalize_search(repaired), LAM + ALEF + BA)

    def test_visual_to_logical_leaves_non_arabic_lines_alone(self) -> None:
        text = f"Lease 2024 page 3\n{WORD_AQD[::-1]} 7"
        self.assertEqual(normalize.visual_to_logical(text), f"Lease 2024 page 3\n7 {WORD_AQD}")

    def test_visual_to_logical_arabic_indic_numbers_keep_their_order(self) -> None:
        visual = "\u0661\u0664\u0664\u0665 " + WORD_AQD[::-1]
        self.assertEqual(normalize.visual_to_logical(visual), WORD_AQD + " \u0661\u0664\u0664\u0665")

    def test_issue_counts(self) -> None:
        text = LAM_ALEF_LIGATURE + TATWEEL + FATHA + ALEF_HAMZA_ABOVE + TA_MARBUTA + "\u0661" + "7a\ufffd\ue000"
        counts = normalize.char_issue_counts(text)
        for key in ("presentation_forms", "tatweel", "diacritics", "alef_variants", "ta_marbuta",
                    "arabic_indic_digits", "western_digits", "latin_letters", "replacement_chars",
                    "private_use_chars"):
            self.assertEqual(counts[key], 1, key)
        self.assertEqual(counts["chars"], len(text))

    def test_arabic_words(self) -> None:
        text = f"{WORD_AQD} abc {BA} 12 {WORD_ALBAB}"
        self.assertEqual(normalize.arabic_words(text, min_len=2), [WORD_AQD, WORD_ALBAB])
        self.assertEqual(normalize.arabic_letter_count(text), 3 + 1 + 5)


class MetricsTests(unittest.TestCase):
    def test_cer(self) -> None:
        self.assertEqual(metrics.cer("abcd", "abcd"), 0.0)
        self.assertEqual(metrics.cer("abcd", "abxd"), 0.25)
        self.assertEqual(metrics.cer("abcd", ""), 1.0)
        self.assertEqual(metrics.cer("", ""), 0.0)
        self.assertEqual(metrics.cer("", "x"), 1.0)
        self.assertEqual(metrics.cer(WORD_AQD, AIN + QAF), 1 / 3)

    def test_wer(self) -> None:
        self.assertEqual(metrics.wer("a b c d", "a b c d"), 0.0)
        self.assertEqual(metrics.wer("a b c d", "a x c"), 0.5)
        self.assertEqual(metrics.wer("", ""), 0.0)
        self.assertEqual(metrics.wer("", "a"), 1.0)

    def test_cer_can_exceed_one_on_insertions(self) -> None:
        self.assertEqual(metrics.cer("ab", "abcdef"), 2.0)

    def test_bag_recall_ignores_order(self) -> None:
        self.assertEqual(metrics.bag_recall("a b c", "c b a"), 1.0)
        self.assertEqual(metrics.bag_recall("a a b", "a b"), 2 / 3)
        self.assertEqual(metrics.bag_recall("", "x"), 1.0)

    def test_describe_and_percentile(self) -> None:
        values = [float(v) for v in range(1, 101)]
        self.assertEqual(metrics.percentile(values, 95), 95.0)
        described = metrics.describe(values)
        self.assertEqual((described["n"], described["median"], described["p95"]), (100, 50.5, 95.0))
        self.assertEqual(metrics.describe([])["n"], 0)
        self.assertIsNone(metrics.percentile([], 50))


class ClassifyTests(unittest.TestCase):
    def test_empty_and_short_pages_need_ocr(self) -> None:
        self.assertEqual(classify.classify_page("").label, "ocr")
        short = classify.classify_page(f"{WORD_AQD} 12/03/2024")
        self.assertEqual((short.label, short.reason), ("ocr", "too_few_letters"))

    def test_threshold_boundary(self) -> None:
        below = BA * (classify.MIN_LETTERS_TEXT_LAYER - 1)
        self.assertEqual(classify.classify_page(below).label, "ocr")
        self.assertEqual(classify.classify_page(below + BA).label, "text")

    def test_latin_letters_count_toward_text_layer(self) -> None:
        self.assertEqual(classify.classify_page("lease " * 20).label, "text")

    def test_broken_characters_force_ocr(self) -> None:
        text = (WORD_AQD + " ") * 30 + "\ufffd" * 20
        verdict = classify.classify_page(text)
        self.assertEqual((verdict.label, verdict.reason), ("ocr", "broken_chars"))

    def test_presentation_forms_still_count_as_letters(self) -> None:
        self.assertEqual(classify.classify_page(BA_INITIAL_FORM * 60).label, "text")

    def test_reversal_heuristic(self) -> None:
        logical = " ".join([WORD_MADRASA] * 8)
        visual = " ".join([WORD_MADRASA[::-1]] * 8)
        self.assertFalse(classify.positional_evidence(logical).suspected)
        self.assertTrue(classify.positional_evidence(visual).suspected)
        self.assertFalse(classify.positional_evidence(WORD_MADRASA[::-1]).suspected)  # too little evidence

    def test_lexicon_hit_rates(self) -> None:
        lexicon = classify.build_lexicon([[WORD_AQD, WORD_ALBAB], [WORD_AQD, WORD_ALBAB, "x"]])
        self.assertEqual(lexicon, {WORD_AQD, WORD_ALBAB})
        self.assertEqual(classify.lexicon_hit_rates([WORD_AQD, WORD_ALBAB], lexicon), (1.0, 0.0))
        self.assertEqual(classify.lexicon_hit_rates([WORD_AQD[::-1]], lexicon), (0.0, 1.0))
        self.assertEqual(classify.lexicon_hit_rates([], lexicon), (None, None))

    def test_signals_keywords_digits_dates(self) -> None:
        clause, article = guard.ALLOWED_KEYWORDS
        hijri_date = "\u0661\u0665/\u0660\u0663/\u0661\u0664\u0664\u0665 " + HA + TATWEEL
        text = f"{clause} 1 {WAW}{article} 2 {article} 12-03-2024{MEEM} {hijri_date}"
        signals = classify.page_signals(text)
        self.assertEqual(signals["keyword_clause_al_band"], 1)
        self.assertEqual(signals["keyword_article_al_madda"], 2)
        self.assertEqual(signals["date_pattern_gregorian_range"], 1)
        self.assertEqual(signals["date_pattern_hijri_range"], 1)
        self.assertEqual(signals["gregorian_marker"], 1)
        self.assertEqual(signals["hijri_marker"], 1)
        self.assertEqual(signals["arabic_indic_digits"], 8)
        self.assertEqual(signals["western_digits"], 10)


class GuardTests(unittest.TestCase):
    def test_numbers_and_ascii_pass(self) -> None:
        text = guard.render_summary({"pages": 3, "ratio": 0.5, "name": "pypdfium2 5.x", "none": None})
        self.assertEqual(json.loads(text)["pages"], 3)

    def test_allow_listed_keywords_pass(self) -> None:
        guard.render_summary({"keywords": list(guard.ALLOWED_KEYWORDS)})
        guard.check_text(" ".join(guard.ALLOWED_KEYWORDS))

    def test_arabic_outside_allow_list_is_refused(self) -> None:
        with self.assertRaises(guard.GuardError):
            guard.render_summary({"sample": WORD_AQD})
        with self.assertRaises(guard.GuardError):
            guard.render_summary({"nested": [{"deep": [WORD_MADRASA]}]})
        with self.assertRaises(guard.GuardError):
            guard.render_summary({WORD_AQD: 1})

    def test_keyword_with_extra_letters_is_refused(self) -> None:
        with self.assertRaises(guard.GuardError):
            guard.check_text(WAW + guard.ALLOWED_KEYWORDS[0])
        with self.assertRaises(guard.GuardError):
            guard.render_summary({"k": guard.ALLOWED_KEYWORDS[1] + " " + WORD_AQD})

    def test_every_guarded_range_is_refused(self) -> None:
        for ch in ("\u0627", "\u0661", "\u0750", "\u08a0", "\ufb50", "\ufdfa", "\ufe70", "\ufefb"):
            self.assertTrue(guard.contains_forbidden_arabic(f"x{ch}y"), hex(ord(ch)))

    def test_escaped_arabic_is_refused(self) -> None:
        self.assertTrue(guard.contains_forbidden_arabic(json.dumps(WORD_AQD)))  # \\u0639...
        self.assertTrue(guard.contains_forbidden_arabic("\\uFEFB"))
        self.assertFalse(guard.contains_forbidden_arabic("\\u0041 plain"))

    def test_non_ascii_or_long_strings_are_refused(self) -> None:
        for bad in ("caf\u00e9", "line\nbreak", "quote'", "x" * (guard.MAX_SAFE_STRING + 1)):
            with self.assertRaises(guard.GuardError):
                guard.render_summary({"value": bad})

    def test_unsupported_value_type_is_refused(self) -> None:
        with self.assertRaises(guard.GuardError):
            guard.render_summary({"value": b"bytes"})

    def test_write_summary_writes_nothing_when_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "summary.json"
            with self.assertRaises(guard.GuardError):
                guard.write_summary(target, {"sample": WORD_AQD})
            self.assertFalse(target.exists())
            guard.write_summary(target, {"pages": 1})
            self.assertEqual(json.loads(target.read_text("utf-8")), {"pages": 1})

    def test_log_refuses_arabic_and_unexpected_characters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = guard.GuardedLog(Path(tmp) / "run.log")
            with self.assertRaises(guard.GuardError):
                log(f"error {WORD_AQD}")
            with self.assertRaises(guard.GuardError):
                log("path C:\\somewhere\\file")
            self.assertEqual((Path(tmp) / "run.log").read_text("utf-8"), "")


class RunSpikeHelperTests(unittest.TestCase):
    def test_degradation_is_deterministic_and_sized(self) -> None:
        image = Image.new("L", (200, 300), 255)
        clean, dpi = run_spike.degrade(image, "clean", 1)
        self.assertIs(clean, image)
        self.assertEqual(dpi, run_spike.RENDER_DPI)
        first, _ = run_spike.degrade(image, "medium", 7)
        second, _ = run_spike.degrade(image, "medium", 7)
        self.assertEqual(first.tobytes(), second.tobytes())
        strong, strong_dpi = run_spike.degrade(image, "strong", 7)
        self.assertEqual(strong_dpi, run_spike.STRONG_DPI)
        self.assertLess(strong.width, first.width)
        with self.assertRaises(ValueError):
            run_spike.degrade(image, "unknown", 1)

    def test_words_from_tesseract(self) -> None:
        data = {"text": ["", "a", "b", " ", "c"], "conf": ["-1", "90", 80.0, "-1", "70"],
                "block_num": [1, 1, 1, 1, 1], "par_num": [1, 1, 1, 1, 1], "line_num": [0, 1, 1, 2, 2]}
        text, confidences = run_spike.words_from_tesseract(data)
        self.assertEqual(text, "a b\nc")
        self.assertEqual(confidences, [90.0, 80.0, 70.0])

    def test_proxy_sample_is_spread_across_documents(self) -> None:
        def doc(doc_id: str, pages: int) -> run_spike.DocRecord:
            record = run_spike.DocRecord(doc_id=doc_id, size_bytes=1)
            for n in range(1, pages + 1):
                record.pages.append(run_spike.PageRecord(
                    doc_id=doc_id, page_no=n, label="text", reason="letters",
                    pdfium={"arabic_letters": 500}, pdfminer={"arabic_letters": 500},
                    image_area_ratio=0.0))
            return record

        docs = [doc("a", 10), doc("b", 2), doc("c", 1)]
        docs[1].pages[0].image_area_ratio = 0.95  # likely searchable scan: excluded
        sample = run_spike.choose_proxy_sample(docs, limit=6, seed=1)
        self.assertEqual(len(sample), 6)
        self.assertEqual({p.doc_id for p in sample}, {"a", "b", "c"})
        self.assertNotIn(("b", 1), {(p.doc_id, p.page_no) for p in sample})
        again = run_spike.choose_proxy_sample(docs, limit=6, seed=1)
        self.assertEqual([p.key for p in sample], [p.key for p in again])


if __name__ == "__main__":
    unittest.main()
