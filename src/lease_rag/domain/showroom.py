"""The showroom name of a contract, taken from the file name of its PDF (P-22, OPEN-27).

One pure function, used by every path that registers a document. The file name is data only:
it is never part of a storage path, and it is never an item ID (F-90). A name that cannot be
used gives ``None``: the document is still registered, and the administrator types the name in
the confirmation step. The name may be a person's name: it is contract data and is never logged.
"""

import re
import unicodedata
from typing import Final

MAX_LENGTH: Final = 120
_TATWEEL: Final = "\u0640"
# Control, format (the bidirectional overrides are among them), surrogate, private-use and
# unassigned characters. A name with any of them is refused, not repaired.
_REFUSED_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})
_SEPARATORS: Final = re.compile(r"[/\\]")
_SPACES: Final = re.compile(r"\s+")
_PDF: Final = re.compile(r"\.pdf\Z", re.IGNORECASE)


def showroom_from_file_name(file_name: str | None) -> str | None:
    """The showroom name a file name suggests, or ``None`` when it suggests none.

    The last path segment (``/`` and ``\\`` both separate), without one trailing ``.pdf``;
    tatweel removed; Unicode NFC; runs of white space become one space. Refused: a control or
    format character, an empty result, more than 120 characters.
    """
    if not file_name:
        return None
    name = _PDF.sub("", _SEPARATORS.split(file_name)[-1], count=1)
    # Tatweel goes first: removed after NFC it could leave a letter and its mark uncomposed.
    name = unicodedata.normalize("NFC", name.replace(_TATWEEL, ""))
    # A tab or a line break is a control character: refused here, not turned into a space.
    if any(unicodedata.category(ch) in _REFUSED_CATEGORIES for ch in name):
        return None
    name = _SPACES.sub(" ", name).strip()
    if not name or len(name) > MAX_LENGTH:
        return None
    return name
