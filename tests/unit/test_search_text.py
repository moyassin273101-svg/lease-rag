"""Search terms: one normalization for the index and the query; snippets and highlights."""

import pytest

from lease_rag.search.text import (
    MAX_QUERY_TERMS,
    MAX_TERM_LENGTH,
    SNIPPET_CHARS,
    index_text,
    query_terms,
    snippet,
    tokens,
    variants,
    without_article,
)


def terms(text: str) -> list[str]:
    return [token.term for token in tokens(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("الإيجار", ["الايجار"]),  # hamza on alef
        ("أحمد آمنة إدارة", ["احمد", "امنه", "اداره"]),
        ("مبنى", ["مبني"]),  # alef maqsura
        ("الوحدة", ["الوحده"]),  # ta marbuta
        ("العَقْدُ", ["العقد"]),  # diacritics
        ("العـــقد", ["العقد"]),  # tatweel
        ("١٢٣ ۴۵۶ 789", ["123", "456", "789"]),  # Arabic-Indic and Persian digits
        ("کتاب یمن", ["كتاب", "يمن"]),  # Persian letters
        ("RC-100069", ["rc", "100069"]),
        ("Unit A-5, Tower", ["unit", "a", "5", "tower"]),
        ("عقد؟ «إيجار»، (سكني)!", ["عقد", "ايجار", "سكني"]),
        ("CAFÉ Straße ΑΒΓ", ["café", "straße", "αβγ"]),  # case of non-ASCII letters
        ("\ufecb\ufed8\ufeaa", ["عقد"]),  # presentation forms (NFKC), as ingestion stores them
        ("\ufefb", ["لا"]),  # the lam-alef ligature is two letters
        ("\uff32\uff23\uff11", ["rc1"]),  # full-width Latin and digit
        ("", []),
        ("؟!،", []),
    ],
)
def test_terms_are_folded_and_split(text: str, expected: list[str]) -> None:
    assert terms(text) == expected


def test_tokens_point_into_the_source_text() -> None:
    text = "رقم العَقْد: RC-7"
    assert [text[t.start : t.end] for t in tokens(text)] == ["رقم", "العَقْد", "RC", "7"]


def test_a_query_in_presentation_forms_or_another_case_meets_the_index() -> None:
    assert query_terms("\ufecb\ufed8\ufeaa") == query_terms("عقد")
    assert set(query_terms("café")) <= set(index_text("CAFÉ عقد").split())
    cut = snippet("CAFÉ عقد", query_terms("café عقد"))
    assert [cut.text[a:b] for a, b in cut.highlights] == ["CAFÉ", "عقد"]
    # Offsets stay those of the text as it is shown, also when one character is two letters.
    cut = snippet("\ufefb عقد", ["عقد"])
    assert [cut.text[a:b] for a, b in cut.highlights] == ["عقد"]


def test_the_normalization_is_the_function_ingestion_uses() -> None:
    from lease_rag.ingestion import normalize
    from lease_rag.search import text as search_text

    assert search_text.normalize_search is normalize.normalize_search
    for word in ("الإيجارُ", "مبنى", "الوحدة", "\ufecb\ufed8\ufeaa", "١٢٣", "کتاب", "العـــقد"):
        assert terms(word) == [normalize.normalize_search(word)]


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("\ufecb\ufed8\ufeaa", "عقد"),  # presentation forms
        ("Cafe\u0301", "Caf\u00e9"),  # a letter and a combining mark compose across characters
        ("cafe\u0301", "CAF\u00c9"),
        ("\u0627\u0653\u0645\u0646\u0629", "آمنة"),  # alef + madda above
        ("\u0627\u0654\u062d\u0645\u062f", "أحمد"),  # alef + hamza above
        ("\ufefb\u0632\u0645", "لازم"),  # ligature inside a word
        ("ع\u200cقد", "عقد"),  # zero-width non-joiner
        ("عَقْد", "عقد"),
    ],
)
def test_a_query_meets_the_text_ingestion_stores(typed: str, stored: str) -> None:
    from lease_rag.ingestion.normalize import normalize_display

    indexed = index_text(normalize_display(stored)).split()
    assert query_terms(typed)
    assert set(query_terms(typed)) <= set(indexed)


def test_highlights_stay_on_the_shown_text_when_a_mark_composes() -> None:
    shown = "Cafe\u0301 عقد"
    cut = snippet(shown, query_terms("caf\u00e9"))
    assert [cut.text[a:b] for a, b in cut.highlights] == ["Cafe\u0301"]
    assert [(t.term, shown[t.start : t.end]) for t in tokens(shown)] == [
        ("caf\u00e9", "Cafe\u0301"),
        ("عقد", "عقد"),
    ]


def test_a_term_is_cut_at_the_maximum_length() -> None:
    assert terms("a" * 100) == ["a" * MAX_TERM_LENGTH]


@pytest.mark.parametrize(
    ("term", "bare"),
    [
        ("العقد", "عقد"),
        ("بالعقد", "عقد"),
        ("والعقد", "عقد"),
        ("للمستاجر", "مستاجر"),
        ("فالعقد", "عقد"),
        ("كالعقد", "عقد"),
        ("عقد", None),
        ("الي", None),  # too little would be left
        ("contract", None),
    ],
)
def test_the_prefixed_article_is_removed(term: str, bare: str | None) -> None:
    assert without_article(term) == bare
    assert variants(term) == ([term] if bare is None else [term, bare])


def test_index_text_holds_each_term_and_its_bare_form() -> None:
    assert index_text("قيمة الإيجار ١٢٠٠ ريال") == "قيمه الايجار ايجار 1200 ريال"


@pytest.mark.parametrize(
    ("stored", "query"),
    [
        ("العقد", "عقد"),
        ("عقد", "العقد"),
        ("بالعقد", "العقد"),
        ("الإيجار", "ايجار"),
        ("الوحدة", "وحده"),
        ("١٢٠٠", "1200"),
        ("RC-100069", "rc-100069"),
    ],
)
def test_query_and_index_meet(stored: str, query: str) -> None:
    assert set(query_terms(query)) <= set(index_text(stored).split())


def test_query_terms_drop_question_words_and_repeats() -> None:
    assert query_terms("ما رقم الوحدة في العقد رقم RC-100069؟") == [
        "رقم",
        "وحده",
        "عقد",
        "rc",
        "100069",
    ]
    assert query_terms("What is the rent of the unit?") == ["rent", "unit"]
    assert query_terms("ما هو؟") == []
    assert query_terms("   ") == []


def test_query_terms_are_bounded() -> None:
    assert len(query_terms(" ".join(f"w{n}" for n in range(100)))) == MAX_QUERY_TERMS


@pytest.mark.parametrize("query", ["' | ! & ( ) :* <->", "a'b\\c", "x:*", "'); DROP TABLE x; --"])
def test_query_terms_are_letters_and_digits_only(query: str) -> None:
    assert all(term.isalnum() for term in query_terms(query))


def utf16_slice(text: str, start: int, end: int) -> str:
    return text.encode("utf-16-le")[start * 2 : end * 2].decode("utf-16-le")


def test_snippet_of_a_short_text_is_the_text_with_highlights() -> None:
    text = "قيمة الإيجار السنوية\n١٢٠٠ ريال"
    cut = snippet(text, query_terms("كم الإيجار ١٢٠٠"))
    assert cut.text == "قيمة الإيجار السنوية ١٢٠٠ ريال"
    assert [cut.text[a:b] for a, b in cut.highlights] == ["الإيجار", "١٢٠٠"]


def test_highlights_count_utf16_code_units() -> None:
    # An emoji is one character in Python and two code units in JavaScript.
    text = "😀 عقد 😀😀 إيجار"
    cut = snippet(text, ["عقد", "ايجار"])
    assert [utf16_slice(cut.text, a, b) for a, b in cut.highlights] == ["عقد", "إيجار"]
    assert cut.highlights[0] == (3, 6)


def test_a_long_text_is_cut_around_the_matches_at_word_borders() -> None:
    filler = "كلمة " * 100
    text = f"{filler}بند الصيانة على المؤجر {filler}"
    cut = snippet(text, query_terms("الصيانة المؤجر"))
    assert len(cut.text) <= SNIPPET_CHARS
    assert [utf16_slice(cut.text, a, b) for a, b in cut.highlights] == ["الصيانة", "المؤجر"]
    assert set(cut.text.split()) <= set(text.split())  # no word is cut in the middle


def test_a_long_text_without_a_match_starts_at_the_beginning() -> None:
    text = "كلمة " * 100
    cut = snippet(text, ["عقد"])
    assert cut.highlights == []
    assert text.startswith(cut.text)
    assert 0 < len(cut.text) <= SNIPPET_CHARS


def test_snippet_is_plain_text() -> None:
    cut = snippet("<b>عقد</b> & <script>", ["عقد"])
    assert cut.text == "<b>عقد</b> & <script>"  # returned as data; the client renders text
    assert [cut.text[a:b] for a, b in cut.highlights] == ["عقد"]
