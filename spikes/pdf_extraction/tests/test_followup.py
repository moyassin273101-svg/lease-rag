"""Unit tests for the P-07b modules (order, fidelity, cities). Synthetic strings only.

Arabic test strings are built from named code points or taken from the module tables at run time,
so this file holds no Arabic text.
"""

from __future__ import annotations

import unittest

import cities
import diagnose_numbers
import fidelity
import normalize
import order

ALEF, BA, DAL, RA, SEEN, AIN, QAF, LAM, MEEM = (
    "\u0627", "\u0628", "\u062f", "\u0631", "\u0633", "\u0639", "\u0642", "\u0644", "\u0645")
TA_MARBUTA = "\u0629"
LAM_ALEF_LIGATURE = "\ufefb"
PERSIAN_YA, PERSIAN_KAF = "\u06cc", "\u06a9"
YA, KAF = "\u064a", "\u0643"

AQD = AIN + QAF + DAL  # synthetic word 1
ALBAB = ALEF + LAM + BA + ALEF + BA  # synthetic word 2, starts with the article
MADRASA = MEEM + DAL + RA + SEEN + TA_MARBUTA  # synthetic word 3, ends with ta marbuta
HIJRI_DATE_AI = "\u0661\u0664\u0664\u0666/\u0660\u0665/\u0661\u0662"  # 1446/05/12
AMOUNT_AI = "\u0661\u0662\u066c\u0665\u0660\u0660\u066b\u0665\u0660"  # 12,500.50 with Arabic separators


def visual(logical_words: list[str]) -> str:
    """Build a visual-order line: word order reversed, Arabic words reversed, LTR tokens kept."""
    return " ".join(
        w[::-1] if any(normalize.is_arabic_letter(c) for c in w) else w
        for w in reversed(logical_words))


class OrderTests(unittest.TestCase):
    def check(self, logical_words: list[str]) -> None:
        self.assertEqual(order.repair_line(visual(logical_words)), " ".join(logical_words))

    def test_plain_arabic_line(self) -> None:
        self.check([ALBAB, AQD, MADRASA])

    def test_amount_with_thousands_and_decimal_separators(self) -> None:
        self.check([AQD, "12,500.50", ALBAB])
        self.check([AQD, AMOUNT_AI, ALBAB])

    def test_gregorian_and_hijri_dates_keep_their_order(self) -> None:
        self.check([AQD, "12/05/2024", ALBAB])
        self.check([AQD, "1446/05/12", ALBAB])
        self.check([AQD, "2024-05-12", ALBAB])
        self.check([AQD, HIJRI_DATE_AI, ALBAB])

    def test_phone_like_digit_run(self) -> None:
        self.check([AQD, "0501234567", ALBAB])
        self.check([AQD, "+966-50-123-4567".lstrip("+"), ALBAB])

    def test_numbers_separated_by_spaces_are_separate_runs(self) -> None:
        # Logical "word 12 34" is displayed "34 12 drow": each number keeps its digits.
        self.assertEqual(order.repair_line(f"34 12 {AQD[::-1]}"), f"{AQD} 12 34")

    def test_mixed_arabic_and_latin_line(self) -> None:
        # A Latin phrase is one left-to-right run: its word order is kept.
        line = f"{ALBAB[::-1]} Lease Agreement 2024 {AQD[::-1]}"
        self.assertEqual(order.repair_line(line), f"{AQD} Lease Agreement 2024 {ALBAB}")

    def test_email_and_reference_id(self) -> None:
        self.check([AQD, "name.surname@example.com", ALBAB])
        self.check([AQD, "CR-1010/2024_A", ALBAB])

    def test_percent_stays_with_its_number(self) -> None:
        self.check([AQD, "15%", ALBAB])

    def test_paired_punctuation_is_mirrored(self) -> None:
        logical = f"{AQD} ({ALBAB}) [{MADRASA}]"
        shown = f"[{MADRASA[::-1]}] ({ALBAB[::-1]}) {AQD[::-1]}"
        self.assertEqual(order.repair_line(shown), logical)

    def test_number_in_parentheses(self) -> None:
        self.assertEqual(order.repair_line(f"(12) {AQD[::-1]}"), f"{AQD} (12)")

    def test_hyphenated_arabic_indic_groups_are_reordered(self) -> None:
        # A hyphen is neutral between Arabic-Indic numbers: groups are displayed right to left.
        shown = "\u0661\u0662-\u0660\u0665 " + AQD[::-1]
        self.assertEqual(order.repair_line(shown), AQD + " \u0660\u0665-\u0661\u0662")

    def test_ligature_is_reversed_as_one_unit(self) -> None:
        repaired = order.repair_line(BA + LAM_ALEF_LIGATURE)
        self.assertEqual(normalize.normalize_search(repaired), LAM + ALEF + BA)

    def test_non_arabic_lines_and_line_breaks_are_kept(self) -> None:
        text = f"Page 3 of 10\n{AQD[::-1]} 7"
        self.assertEqual(order.visual_to_logical(text), f"Page 3 of 10\n7 {AQD}")

    def test_gate(self) -> None:
        self.assertEqual(order.reading_order_gate(100, 1).status, "pass")
        self.assertEqual(order.reading_order_gate(95, 5).status, "pass")
        self.assertEqual(order.reading_order_gate(90, 10).status, "fail")
        self.assertEqual(order.reading_order_gate(0, 50).status, "fail")
        self.assertEqual(order.reading_order_gate(2, 2).status, "insufficient")
        self.assertIsNone(order.reading_order_gate(0, 0).mirrored_share)


class PersianNormalizationTests(unittest.TestCase):
    def test_persian_yeh_and_keheh(self) -> None:
        self.assertEqual(normalize.normalize_search(PERSIAN_KAF + ALEF + PERSIAN_YA), KAF + ALEF + YA)
        self.assertEqual(normalize.char_issue_counts(PERSIAN_KAF + PERSIAN_YA)["persian_letter_variants"], 2)

    def test_persian_digits(self) -> None:
        self.assertEqual(normalize.normalize_search("\u06f1\u06f4\u06f4\u06f6"), "1446")
        self.assertEqual(normalize.char_issue_counts("\u06f1\u06f4")["persian_digits"], 2)

    def test_display_copy_keeps_persian_code_points(self) -> None:
        self.assertEqual(normalize.normalize_display(PERSIAN_YA), PERSIAN_YA)


class FidelityTests(unittest.TestCase):
    def test_numeric_tokens_unify_digit_systems_and_separators(self) -> None:
        text = f"{AQD} {AMOUNT_AI} {HIJRI_DATE_AI} \u06f2\u06f0 12,500.50 0501234567 x7."
        self.assertEqual(
            fidelity.numeric_tokens(text),
            ["12,500.50", "1446/05/12", "20", "12,500.50", "0501234567", "7"])

    def test_categories(self) -> None:
        self.assertEqual(fidelity.category("1446/05/12"), "date_like")
        self.assertEqual(fidelity.category("12-05-2024"), "date_like")
        self.assertEqual(fidelity.category("12,500.50"), "amount_like")
        self.assertEqual(fidelity.category("1,200,000"), "amount_like")
        self.assertEqual(fidelity.category("99.5"), "amount_like")
        self.assertEqual(fidelity.category("0501234567"), "long_integer")
        self.assertEqual(fidelity.category("2024"), "other")

    def test_exact_match_ignores_order(self) -> None:
        result = fidelity.compare(["12", "1446/05/12", "12"], ["1446/05/12", "12", "12"])
        self.assertEqual(result["exact_match"], 1)
        self.assertEqual((result["all_a"], result["all_b"], result["all_matched"]), (3, 3, 3))
        self.assertEqual(result["date_like_matched"], 1)

    def test_mismatch_counts(self) -> None:
        result = fidelity.compare(["12", "12", "500"], ["12", "700", "800"])
        self.assertEqual(result["exact_match"], 0)
        self.assertEqual((result["all_a"], result["all_b"], result["all_matched"]), (3, 3, 1))

    def test_digit_reversal_and_part_swap_are_recognized(self) -> None:
        result = fidelity.compare(["1446", "1446/05/12", "33", "77"], ["6441", "12/05/1446", "33", "78"])
        self.assertEqual(result["digit_reversals"], 1)
        self.assertEqual(result["part_order_swaps"], 1)
        self.assertEqual(result["all_matched"], 1)

    def test_palindromes_are_not_reversals(self) -> None:
        self.assertEqual(fidelity.compare(["1221"], ["1331"])["digit_reversals"], 0)

    def test_empty_pages_match(self) -> None:
        self.assertEqual(fidelity.compare([], [])["exact_match"], 1)


class CityTests(unittest.TestCase):
    def setUp(self) -> None:
        table = dict(cities._CITIES)
        self.city_a = table["riyadh"][0]
        self.city_b = table["jeddah"][0]
        self.city_b_variant = table["jeddah"][1]
        self.two_word_city = table["madinah"][0]
        self.cue = cities._CUES[0]
        self.filler = " ".join([AQD] * 40)  # longer than the window

    def test_no_city(self) -> None:
        self.assertEqual(cities.city_counts(f"{AQD} {ALBAB} 12"), (0, 0))

    def test_city_far_from_a_cue_counts_only_anywhere(self) -> None:
        self.assertEqual(cities.city_counts(f"{self.cue} {self.filler} {self.city_a}"), (1, 0))

    def test_city_near_a_cue_counts_in_the_window(self) -> None:
        self.assertEqual(cities.city_counts(f"{self.cue} {AQD} {self.city_a}"), (1, 1))

    def test_variants_are_one_city_and_two_cities_are_two(self) -> None:
        text = f"{self.city_b} {self.filler} {self.city_b_variant}"
        self.assertEqual(cities.city_counts(text)[0], 1)
        self.assertEqual(cities.city_counts(f"{text} {self.city_a}")[0], 2)

    def test_attached_prefix_and_whole_word_matching(self) -> None:
        self.assertEqual(cities.city_counts(BA + self.city_a)[0], 1)  # "in <city>"
        self.assertEqual(cities.city_counts(self.city_a + BA)[0], 0)  # part of a longer word
        self.assertEqual(cities.city_counts(AQD + self.city_a)[0], 0)

    def test_cue_inside_a_city_name_is_not_a_cue(self) -> None:
        # The two-word city name contains the word "the city", which is also a cue word.
        self.assertEqual(cities.city_counts(self.two_word_city), (1, 0))

    def test_buckets(self) -> None:
        self.assertEqual([cities.bucket(n) for n in (0, 1, 2, 5)], ["0", "1", "2_or_more", "2_or_more"])

    def test_every_city_key_is_unique_ascii(self) -> None:
        keys = [key for key, _ in cities._CITIES]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(key.isascii() for key in keys))


class NumberDiagnosticTests(unittest.TestCase):
    def test_shape_names_the_class_not_the_value(self) -> None:
        self.assertEqual(diagnose_numbers.shape("1446/05/12"), "date_like")
        self.assertEqual(diagnose_numbers.shape("12,500.50"), "amount_like")
        self.assertEqual(diagnose_numbers.shape("1234567"), "long_integer")
        self.assertEqual(diagnose_numbers.shape("7"), "integer_1_digits")
        self.assertEqual(diagnose_numbers.shape("3-1"), "other_with_hyphen")
        self.assertEqual(diagnose_numbers.shape("5/2"), "other_with_slash")

    def test_digit_runs_ignore_separators(self) -> None:
        runs = diagnose_numbers.digit_runs("12,500.50 and 3-1")
        self.assertEqual(sorted(runs.elements()), ["1", "12", "3", "50", "500"])

    def test_diagnose_counts_only(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            texts = {"v2": "3-1 12,500.50 7", "v1": "1-3 12,500.50 7", "pdfium": "1-3 12,500.50 7",
                     "ocr_fast_clean": "1-3 7", "ocr_best_clean": "12,500.50"}
            for source, text in texts.items():
                (folder / f"abc_p1_{source}.txt").write_text(text, encoding="utf-8")
            (folder / "incomplete_p1_v2.txt").write_text("1", encoding="utf-8")
            out = diagnose_numbers.diagnose(folder)
        self.assertEqual(out["pages"], 1)
        self.assertEqual(out["totals"]["pages_skipped_missing_source"], 1)
        self.assertEqual(out["tokens_by_shape"]["v2_not_in_pypdfium2"], {"other_with_hyphen": 1})
        self.assertEqual(out["totals"]["disputed_pypdfium2_tokens_supported_by_ocr_fast"], 1)
        self.assertEqual(out["totals"]["disputed_v2_tokens_supported_by_ocr_fast"], 0)
        self.assertEqual(out["tokens_by_shape"]["found_in_either_ocr"],
                         {"amount_like": 1, "integer_1_digits": 1})
        self.assertEqual(out["totals"]["tokens_v1_equal_pypdfium2_pages"], 1)


if __name__ == "__main__":
    unittest.main()
