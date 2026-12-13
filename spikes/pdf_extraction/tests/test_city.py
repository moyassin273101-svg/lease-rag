"""Unit tests for the P-07c modules (city_extract, run_city). Synthetic strings only.

Arabic strings are taken from the module tables at run time, so this file holds no Arabic text.
"""

from __future__ import annotations

import unittest

import cities
import city_extract
import run_city

CITY_A = cities._CITIES[0][1][0]
CITY_B = cities._CITIES[1][1][0]
KEY_A, KEY_B = cities._CITIES[0][0], cities._CITIES[1][0]
PROPERTY_HEADING = city_extract._PROPERTY_HEADINGS[0][1][0]
OTHER_HEADING = city_extract._OTHER_HEADINGS[0][1][0]
LABELS = {key: variants[0] for key, variants in city_extract._LABELS}
FILLER = "xx yy zz"


def run(text: str, source: str = "text") -> city_extract.Extraction:
    return city_extract.extract(city_extract.to_lines([(text, source)]))


class ExtractTests(unittest.TestCase):
    def test_label_and_city_on_the_same_line(self) -> None:
        out = run(f"{LABELS['city']}: {CITY_A}")
        self.assertEqual([(h.city, h.label_class, h.in_property_section) for h in out.hits],
                         [(KEY_A, "city", False)])
        self.assertFalse(out.property_section_found)

    def test_city_on_the_next_line(self) -> None:
        out = run(f"{LABELS['city']}\n{CITY_A}\n")
        self.assertEqual([h.city for h in out.hits], [KEY_A])

    def test_city_outside_the_window_is_ignored(self) -> None:
        out = run(f"{LABELS['city']} {'x' * (city_extract.VALUE_WINDOW + 1)} {CITY_A}")
        self.assertEqual(out.hits, [])

    def test_city_without_label_is_not_a_hit(self) -> None:
        self.assertEqual(run(f"{FILLER} {CITY_A} {FILLER}").hits, [])

    def test_city_before_the_label_is_not_a_hit(self) -> None:
        self.assertEqual(run(f"{CITY_A} {FILLER} {LABELS['district']}\n{FILLER}").hits, [])

    def test_property_section_marks_hits_and_other_heading_closes_it(self) -> None:
        text = "\n".join([
            f"{LABELS['city']}: {CITY_B}",
            PROPERTY_HEADING,
            f"{LABELS['city']}: {CITY_A}",
            OTHER_HEADING,
            f"{LABELS['city']}: {CITY_B}",
        ])
        out = run(text)
        self.assertTrue(out.property_section_found)
        self.assertEqual([(h.city, h.in_property_section) for h in out.hits],
                         [(KEY_B, False), (KEY_A, True), (KEY_B, False)])
        self.assertEqual([h.heading_before for h in out.hits], [
            "none", city_extract._PROPERTY_HEADINGS[0][0], city_extract._OTHER_HEADINGS[0][0]])
        self.assertEqual(out.section_cities, {KEY_A})
        self.assertEqual(out.section_lengths, [2])
        self.assertEqual([city_extract.hit_position(h) for h in out.hits], [
            "before_any_property_heading", "inside_property_section",
            "after_another_section_heading"])
        self.assertEqual({h.city for h in city_extract.method_hits(out, "m3")}, {KEY_A, KEY_B})
        self.assertEqual({h.city for h in city_extract.method_hits(out, "m4")}, {KEY_A})
        self.assertEqual({h.city for h in city_extract.method_hits(out, "m5")}, {KEY_A})

    def test_section_ends_after_the_line_limit(self) -> None:
        filler = "\n".join([FILLER] * city_extract.SECTION_MAX_LINES)
        out = run(f"{PROPERTY_HEADING}\n{filler}\n{LABELS['city']}: {CITY_A}")
        self.assertEqual([h.in_property_section for h in out.hits], [False])
        self.assertEqual(city_extract.hit_position(out.hits[0]), "beyond_section_line_limit")

    def test_heading_inside_a_long_line_is_not_a_heading(self) -> None:
        long_line = f"{'x ' * city_extract.HEADING_MAX_LINE}{PROPERTY_HEADING}"
        self.assertFalse(run(long_line).property_section_found)

    def test_tight_heading_needs_an_almost_bare_line(self) -> None:
        text = f"{PROPERTY_HEADING} {FILLER} {FILLER} {FILLER}\n{LABELS['city']}: {CITY_A}"
        self.assertTrue(run(text).property_section_found)
        lines = city_extract.to_lines([(text, "text")])
        self.assertFalse(
            city_extract.extract(lines, city_extract.TIGHT_HEADING_SLACK).property_section_found)
        bare = city_extract.to_lines([(f"1. {PROPERTY_HEADING}:\n{LABELS['city']}: {CITY_A}", "text")])
        tight = city_extract.extract(bare, city_extract.TIGHT_HEADING_SLACK)
        self.assertEqual([h.in_property_section for h in tight.hits], [True])

    def test_cascade_falls_back_to_labels_outside_the_section(self) -> None:
        out = run(f"{LABELS['city']}: {CITY_A}")
        self.assertEqual(city_extract.method_hits(out, "m4"), [])
        self.assertEqual({h.city for h in city_extract.method_hits(out, "m5")}, {KEY_A})

    def test_strict_keeps_only_city_labels(self) -> None:
        out = run(f"{LABELS['region']}: {CITY_A}\n{FILLER}\n{LABELS['city']}: {CITY_B}")
        self.assertEqual({h.city for h in city_extract.method_hits(out, "m3")}, {KEY_A, KEY_B})
        self.assertEqual({h.city for h in city_extract.method_hits(out, "m3", strict=True)}, {KEY_B})

    def test_signature_lists_headings_and_label_classes(self) -> None:
        out = run(f"{PROPERTY_HEADING}\n{LABELS['district']}: {FILLER}")
        self.assertEqual(out.signature, {f"h:{city_extract._PROPERTY_HEADINGS[0][0]}", "l:district"})

    def test_hit_source_follows_the_page(self) -> None:
        self.assertEqual([h.source for h in run(f"{LABELS['city']}: {CITY_A}", "ocr").hits], ["ocr"])

    def test_tables_are_escaped_and_ids_are_ascii(self) -> None:
        for table in (city_extract._PROPERTY_HEADINGS, city_extract._OTHER_HEADINGS,
                      city_extract._LABELS):
            keys = [key for key, _ in table]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertTrue(all(key.isascii() for key in keys))


class FamilyTests(unittest.TestCase):
    def test_exact_and_merged_families(self) -> None:
        a, b = frozenset({"h:1", "h:2", "h:3", "l:1"}), frozenset({"h:1", "h:2", "h:3"})
        c = frozenset({"h:9"})
        self.assertEqual(city_extract.families([a, a, b, c]), [2, 1, 1])
        self.assertEqual(city_extract.families([a, a, b, c], 0.75), [3, 1])
        self.assertEqual(city_extract.families([]), [])


class RunCityTests(unittest.TestCase):
    def test_contract_result_and_summary_hold_counts_only(self) -> None:
        one = run_city.contract_result([
            (f"{PROPERTY_HEADING}\n{LABELS['city']}: {CITY_A}\n{OTHER_HEADING}\n{FILLER} {CITY_B}",
             "text")])
        scanned = run_city.contract_result([(f"{LABELS['city']}: {CITY_A}", "ocr")])
        none = run_city.contract_result([(FILLER, "text")])
        self.assertEqual(one["sets"]["m1"], {KEY_A, KEY_B})
        self.assertEqual(one["sets"]["m4"], {KEY_A})
        self.assertTrue(scanned["ocr_only"]["m3"])
        self.assertTrue(scanned["ocr_only"]["m1"])
        self.assertFalse(one["ocr_only"]["m4"])
        summary = run_city.summarize([one, scanned, none])
        self.assertEqual(summary["c5_methods"]["m1"], {
            "0": 1, "1": 1, "2_or_more": 1, "exactly_1_supported_by_ocr_text_only": 1})
        self.assertEqual(summary["c5_methods"]["m4"]["1"], 1)
        self.assertEqual(summary["c5_methods"]["m5"]["1"], 2)
        self.assertEqual(summary["c6_coverage"]["m5"]["automatic"], 2)
        self.assertEqual(summary["c6_coverage"]["m5"]["admin_queue_no_city"], 1)
        self.assertEqual(summary["c2_property_section_found"], 1)
        self.assertEqual(summary["c5_agreement"]["m5_vs_m1"], {"both_exactly_1": 1, "agree": 1})
        import guard
        guard.render_summary(summary)  # must not raise: counts and ASCII keys only

    def test_needs_ocr_follows_the_decision(self) -> None:
        import run_followup
        page = run_followup.Page("d", 1, label="text", has_repair=True, gate={"repaired_v2": "pass"})
        self.assertFalse(run_city.needs_ocr(page))
        page.gate["repaired_v2"] = "fail"
        self.assertTrue(run_city.needs_ocr(page))
        self.assertTrue(run_city.needs_ocr(run_followup.Page("d", 2, label="ocr")))


if __name__ == "__main__":
    unittest.main()
