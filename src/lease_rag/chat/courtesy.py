"""Everyday courtesy in the chat: a closed list, answered in code before the model.

When the user's last message, as a whole, is nothing but known courtesy phrases (a greeting,
thanks, a goodbye, "who are you"), the answer is a fixed sentence of this module: no model call,
no tool, no search, no citation. A message with anything else in it is not matched and goes to
the model as before: «السلام عليكم كم عقد عندي» is a question, not a greeting.

This module is data and pure functions. It never touches the database or the model, and it
logs nothing.

HOW TO ADD A PHRASE
    Add it to the tuple of its category in ``PHRASES``, written the way people write it. The
    spelling variants below are folded by ``normalize`` and need no entry of their own: hamza
    and alef forms, ta marbuta, alef maqsura, marks, tatweel, a letter typed many times
    («مرحباااا»), punctuation, emoji, letter case and spaces. A leading «و» on a later phrase
    («السلام عليكم وكيف الحال») is handled too. Words that only address someone or add weight
    («يا غالي», «جدا») go in ``FILLERS``. Add a line for the new phrase to
    ``tests/unit/test_courtesy.py``. The sentences in ``SENTENCES`` are approved text: do not
    reword them.
"""

import re
import unicodedata
from typing import Final, Literal

Category = Literal[
    "salam", "greeting", "how_are_you", "thanks", "acknowledgement", "goodbye", "who"
]

SALAM: Final = "وعليكم السلام ورحمة الله، أهلًا بك. كيف أساعدك في عقود الإيجار؟"
GREETING: Final = "أهلًا بك! كيف أساعدك في عقود الإيجار؟"
HOW_ARE_YOU: Final = "بخير، شكرًا لسؤالك. كيف أساعدك في عقود الإيجار؟"
THANKS: Final = "العفو! أنا جاهز لأي سؤال آخر عن العقود."
ACKNOWLEDGEMENT: Final = "تمام. إذا احتجت شيئًا آخر عن العقود فاسألني."
GOODBYE: Final = "مع السلامة، يومك سعيد."
WHO: Final = (
    "أنا مساعد عقود الإيجار. أبحث في نصوص العقود المتاحة لك، وأعرض العقود وأعدّها حسب المدينة "
    "أو الحالة أو التاريخ، وأحسب إجمالي الإيجارات أو متوسطها. مثال: «ما العقود التي تنتهي هذا "
    "العام؟»"
)

SENTENCES: Final[dict[Category, str]] = {
    "salam": SALAM,
    "greeting": GREETING,
    "how_are_you": HOW_ARE_YOU,
    "thanks": THANKS,
    "acknowledgement": ACKNOWLEDGEMENT,
    "goodbye": GOODBYE,
    "who": WHO,
}

# The salam is returned first when a message holds a salam and another courtesy:
# «السلام عليكم، كيف حالك» is answered as "how are you", after this. A salam with a greeting
# («السلام عليكم، مرحبا») is the salam sentence itself, which already greets.
SALAM_RETURNED: Final = "وعليكم السلام ورحمة الله."

# One message is one courtesy. With several phrases the first category of this order answers.
_ORDER: Final[tuple[Category, ...]] = (
    "who",
    "how_are_you",
    "goodbye",
    "thanks",
    "acknowledgement",
    "greeting",
    "salam",
)

# Saudi, Egyptian and standard Arabic forms, and common English ones.
PHRASES: Final[dict[Category, tuple[str, ...]]] = {
    "salam": (
        "السلام عليكم",
        "سلام عليكم",
        "السلام عليكم ورحمة الله",
        "السلام عليكم ورحمة الله وبركاته",
        "سلام عليكم ورحمة الله وبركاته",
        "السلام",
        "سلام",
        "سلامو عليكو",
        "سلامو عليكم",
        "salam",
        "salam alaikum",
        "salam alaykum",
        "assalamu alaikum",
        "assalamu alaykum",
        "as salamu alaykum",
    ),
    "greeting": (
        "مرحبا",
        "مرحبا بك",
        "مرحبتين",
        "يا مرحبا",
        "يا هلا",
        "هلا",
        "هلا والله",
        "هلا وغلا",
        "يا هلا والله",
        "حياك الله",
        "حياكم الله",
        "الله يحييك",
        "اهلا",
        "اهلا بك",
        "اهلا وسهلا",
        "اهلا وسهلا بك",
        "اهلين",
        "هاي",
        "هلو",
        "الو",
        "صباح الخير",
        "صباح النور",
        "صباح الفل",
        "صباح الورد",
        "صباحو",
        "مساء الخير",
        "مساء النور",
        "مساء الفل",
        "مساء الورد",
        "مساك الله بالخير",
        "صبحك الله بالخير",
        "ازيك",
        "تحياتي",
        "تحية طيبة",
        "hi",
        "hey",
        "hello",
        "hello there",
        "hi there",
        "good morning",
        "good afternoon",
        "good evening",
        "greetings",
    ),
    "how_are_you": (
        "كيف حالك",
        "كيف الحال",
        "كيف حالكم",
        "كيفك",
        "كيف انت",
        "كيف الاحوال",
        "كيف احوالك",
        "كيف امورك",
        "كيف الامور",
        "كيف صحتك",
        "شلونك",
        "شلونكم",
        "شخبارك",
        "وش اخبارك",
        "ايش اخبارك",
        "اخبارك",
        "اخبارك ايه",
        "ايه اخبارك",
        "ايه الاخبار",
        "وش الاخبار",
        "ما اخبارك",
        "وش علومك",
        "علومك",
        "عامل ايه",
        "عامله ايه",
        "عاملين ايه",
        "ازي الحال",
        "ازيك عامل ايه",
        "عساك طيب",
        "عساك بخير",
        "ان شاء الله بخير",
        "how are you",
        "how are you doing",
        "how r u",
        "how is it going",
        "hows it going",
        "whats up",
    ),
    "thanks": (
        "شكرا",
        "شكرا لك",
        "شكرا لكم",
        "شكرا جزيلا",
        "شكرا جزيلا لك",
        "الف شكر",
        "شكرا على المساعدة",
        "شكرا على مساعدتك",
        "اشكرك",
        "اشكرك على المساعدة",
        "مشكور",
        "مشكورين",
        "مشكور ما قصرت",
        "ما قصرت",
        "ما تقصر",
        "يعطيك العافية",
        "الله يعطيك العافية",
        "يعطيك الف عافية",
        "جزاك الله خير",
        "جزاك الله خيرا",
        "جزاكم الله خيرا",
        "بارك الله فيك",
        "الله يبارك فيك",
        "تسلم",
        "تسلم ايدك",
        "تسلم يدك",
        "تسلمي",
        "يسلمو",
        "متشكر",
        "متشكرين",
        "متشكره",
        "شكرا يا باشا",
        "ميرسي",
        "كثر خيرك",
        "الله يسعدك",
        "ممتن لك",
        "thanks",
        "thank you",
        "thank you very much",
        "thanks a lot",
        "many thanks",
        "thx",
        "ty",
        "merci",
        "cheers",
    ),
    "acknowledgement": (
        "تمام",
        "تمام التمام",
        "طيب",
        "نعم",
        "اوكي",
        "اوكيه",
        "اوك",
        "ماشي",
        "حاضر",
        "زين",
        "ابشر",
        "خلاص",
        "حلو",
        "ممتاز",
        "جميل",
        "رائع",
        "عظيم",
        "واضح",
        "مفهوم",
        "فهمت",
        "عرفت",
        "كويس",
        "ايوه",
        "ايوا",
        "لا باس",
        "ok",
        "okay",
        "okey",
        "k",
        "fine",
        "great",
        "good",
        "nice",
        "perfect",
        "got it",
        "understood",
        "alright",
        "all right",
        "cool",
        "yes",
        "yep",
        "yeah",
    ),
    "goodbye": (
        "مع السلامة",
        "في امان الله",
        "في امان الله وحفظه",
        "في حفظ الله",
        "في رعاية الله",
        "استودعك الله",
        "الى اللقاء",
        "وداعا",
        "الله معك",
        "الله يحفظك",
        "تصبح على خير",
        "تصبحون على خير",
        "اشوفك بعدين",
        "اشوفك على خير",
        "نشوفك على خير",
        "يلا باي",
        "باي",
        "باي باي",
        "يومك سعيد",
        "bye",
        "bye bye",
        "goodbye",
        "good bye",
        "good night",
        "see you",
        "see you later",
        "see ya",
        "take care",
    ),
    "who": (
        "من انت",
        "مين انت",
        "انت مين",
        "من تكون",
        "من انتم",
        "عرف بنفسك",
        "عرفني بنفسك",
        "عرفني عليك",
        "ما اسمك",
        "وش اسمك",
        "ايش اسمك",
        "اسمك ايه",
        "ماذا تفعل",
        "ماذا تستطيع ان تفعل",
        "ماذا يمكنك ان تفعل",
        "ما الذي تستطيع فعله",
        "ما الذي يمكنك فعله",
        "ما هي قدراتك",
        "ما قدراتك",
        "ما وظيفتك",
        "ما هي وظيفتك",
        "ما دورك",
        "بماذا تساعدني",
        "بماذا تستطيع مساعدتي",
        "كيف تساعدني",
        "كيف تستطيع مساعدتي",
        "كيف يمكنك مساعدتي",
        "كيف ممكن تساعدني",
        "وش تسوي",
        "وش تقدر تسوي",
        "عرفني بنفسك وبما تقدمه من خدمات",
        "ممكن تعرفني بنفسك وبما تقدمه من خدمات",
        "ايش تسوي",
        "ايش تقدر تسوي",
        "وش تقدر تساعدني فيه",
        "بتعمل ايه",
        "تقدر تعمل ايه",
        "ممكن تعمل ايه",
        "بتساعد في ايه",
        "ما هذا النظام",
        "ما هذا المساعد",
        "who are you",
        "what are you",
        "what can you do",
        "what do you do",
        "how can you help",
        "how can you help me",
        "what is this",
        "help",
        "مساعدة",
    ),
}

# Words that address someone or add weight. They are allowed between or after phrases and are
# never a courtesy alone.
FILLERS: Final = (
    "يا",
    "اخي",
    "اخوي",
    "اختي",
    "صديقي",
    "عزيزي",
    "حبيبي",
    "غالي",
    "الغالي",
    "استاذ",
    "استاذي",
    "باشا",
    "ريس",
    "شباب",
    "جماعة",
    "جميعا",
    "مساعد",
    "المساعد",
    "جدا",
    "كثيرا",
    "كثير",
    "جزيلا",
    "والله",
    "لك",
    "there",
    "bot",
    "assistant",
    "so much",
    "very much",
    "bro",
    "man",
    "dear",
    "all",
    "everyone",
)

# A longer message is never a courtesy alone (and is not worth normalizing).
_MAX_CHARS: Final = 120
_MAX_WORDS: Final = 14

# Arabic marks (harakat, Quranic marks, the dagger alef) and the tatweel.
_MARKS: Final = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
# Written as code points: several of these letters look like Latin ones to a linter.
_FOLD: Final = str.maketrans(
    {
        "\u0623": "\u0627",  # alef with hamza above -> alef
        "\u0625": "\u0627",  # alef with hamza below -> alef
        "\u0622": "\u0627",  # alef with madda -> alef
        "\u0671": "\u0627",  # alef wasla -> alef
        "\u0649": "\u064a",  # alef maqsura -> yeh
        "\u0626": "\u064a",  # yeh with hamza -> yeh
        "\u06cc": "\u064a",  # the Persian yeh some keyboards write -> yeh
        "\u0624": "\u0648",  # waw with hamza -> waw
        "\u0629": "\u0647",  # ta marbuta -> heh
        "\u06a9": "\u0643",  # the Persian kaf -> kaf
        "\u0621": None,  # the hamza alone
        "'": None,  # what's -> whats
        "\u2019": None,
    }
)
_REPEATED: Final = re.compile(r"(.)\1+")


def normalize(text: str) -> str:
    """The words of a text in one comparable form, separated by single spaces.

    NFKC and case folding first; marks and tatweel go; hamza and alef forms, ta marbuta and
    alef maqsura are folded; everything that is not a letter or a digit (punctuation, emoji,
    symbols, control characters) becomes a space; a letter typed several times in a row is one
    letter («مرحباااا», and so «الله» is compared as «اله» on both sides)."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    folded = _MARKS.sub("", folded).translate(_FOLD)
    letters = "".join(ch if unicodedata.category(ch)[0] in "LN" else " " for ch in folded)
    return " ".join(_REPEATED.sub(r"\1", word) for word in letters.split())


def _words(phrase: str) -> tuple[str, ...]:
    return tuple(normalize(phrase).split())


def _index() -> dict[tuple[str, ...], Category | None]:
    index: dict[tuple[str, ...], Category | None] = {_words(f): None for f in FILLERS}
    for category in _ORDER:  # on a phrase in two lists, the earlier category of the order wins
        for phrase in PHRASES[category]:
            index.setdefault(_words(phrase), category)
    return index


_INDEX: Final = _index()
_LONGEST: Final = max(len(words) for words in _INDEX)


def _lookup(words: tuple[str, ...], later: bool) -> tuple[bool, Category | None]:
    """(known, category): a filler is known and has no category."""
    if words in _INDEX:
        return True, _INDEX[words]
    if later and len(words[0]) > 1 and words[0].startswith("و"):
        # «وكيف الحال» after another phrase: the «و» is "and".
        rest = (words[0][1:], *words[1:])
        if rest in _INDEX:
            return True, _INDEX[rest]
    return False, None


def _opens_a_goodbye(words: tuple[str, ...], start: int, size: int) -> bool:
    """Whether a longer goodbye phrase begins with the ``size`` words at ``start``."""
    longest = min(_LONGEST, len(words) - start)
    return any(
        _lookup(words[start : start + longer], later=start > 0)[1] == "goodbye"
        for longer in range(size + 1, longest + 1)
    )


def _categories(words: tuple[str, ...]) -> set[Category] | None:
    """The categories of a message that is known phrases and fillers from its first word to
    its last, or None when any word is left over."""
    # reach[i]: the categories of one way to cover words[:i]; absent when there is none.
    reach: dict[int, set[Category]] = {0: set()}
    for start in range(len(words)):
        if start not in reach:
            continue
        for size in range(1, min(_LONGEST, len(words) - start) + 1):
            known, category = _lookup(words[start : start + size], later=start > 0)
            if not known:
                continue
            if category == "acknowledgement" and _opens_a_goodbye(words, start, size):
                continue  # the «good» of «good bye» is not an answer of its own
            end = start + size
            here = reach[start] | ({category} if category is not None else set())
            # The cover with the most categories is kept, so no phrase is lost to a filler.
            if end not in reach or len(here) > len(reach[end]):
                reach[end] = here
    return reach.get(len(words))


# Every text this module can answer with: the seven sentences, and five of them after the
# returned salam (not the salam itself, and not the greeting: see SALAM_RETURNED).
ANSWERS: Final[tuple[str, ...]] = tuple(SENTENCES.values()) + tuple(
    f"{SALAM_RETURNED} {sentence}"
    for category, sentence in SENTENCES.items()
    if category not in ("salam", "greeting")
)
_ANSWERS_PLAIN: Final = frozenset(normalize(text) for text in ANSWERS)


def asked_a_question(assistant_turn: str | None) -> bool:
    """Whether the assistant's previous turn asked the user something. The question at the end
    of a fixed sentence of this module («كيف أساعدك في عقود الإيجار؟») is not such a question."""
    if not assistant_turn or not any(mark in assistant_turn for mark in "؟?"):
        return False
    return normalize(assistant_turn) not in _ANSWERS_PLAIN


def courtesy_answer(message: str, previous_assistant: str | None = None) -> str | None:
    """The fixed sentence for a message that is only courtesy, or None.

    ``previous_assistant`` is the assistant's turn right before the message, if there is one.
    When it asked the user a question, a short reply such as «تمام», «نعم» or «طيب» is an
    answer to it and is not matched."""
    if len(message) > _MAX_CHARS:
        return None
    words = tuple(normalize(message).split())
    if not words or len(words) > _MAX_WORDS:
        return None
    found = _categories(words)
    if not found:
        return None
    if "acknowledgement" in found and asked_a_question(previous_assistant):
        return None
    category = next(c for c in _ORDER if c in found)
    if "salam" not in found or category == "salam":
        return SENTENCES[category]
    if category == "greeting":
        return SALAM
    return f"{SALAM_RETURNED} {SENTENCES[category]}"
