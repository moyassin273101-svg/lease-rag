"""Output guard for the P-07 spike (CRITICAL DATA RULE 4).

Everything the spike prints (the run log) or writes as ``summary.json`` passes through this module.
Output is refused if it contains:
- any Arabic-script character other than inside an allow-listed keyword (the words for "clause"
  and "article", which the spike counts), or
- a JSON ``\\u`` escape of an Arabic-script code point (so escaping cannot hide text), or
- in the summary, any key or string value that is not short plain ASCII (a second layer against
  Latin-script contract text or file names; summary strings come only from code).

Spike code, not production.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# The only Arabic words that may appear in spike output: "the clause", "the article".
ALLOWED_KEYWORDS: tuple[str, ...] = ("البند", "المادة")

_ARABIC_CHAR_RE = re.compile(
    "[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]"
)
_ARABIC_ESCAPE_RE = re.compile(r"\\u(0[678][0-9a-f]{2}|f[b-d][0-9a-f]{2}|fe[7-9a-f][0-9a-f])", re.I)
_SAFE_STRING_RE = re.compile(r"[A-Za-z0-9_.:+\-/()%,= <>@]*")
MAX_SAFE_STRING = 120
_ALLOWED_RE = re.compile("|".join(re.escape(k) for k in ALLOWED_KEYWORDS))


class GuardError(ValueError):
    """Raised when output would contain text that the data rules forbid. Message has no text."""


def contains_forbidden_arabic(text: str) -> bool:
    """True if ``text`` holds Arabic outside the allow-listed keywords, or an escaped Arabic char."""
    if _ARABIC_ESCAPE_RE.search(text):
        return True
    stripped = _ALLOWED_RE.sub(" ", text)
    return _ARABIC_CHAR_RE.search(stripped) is not None


def check_text(text: str) -> None:
    if contains_forbidden_arabic(text):
        raise GuardError("output refused: Arabic text outside the keyword allow-list")


def _is_safe_string(value: str) -> bool:
    if value in ALLOWED_KEYWORDS:
        return True
    return len(value) <= MAX_SAFE_STRING and _SAFE_STRING_RE.fullmatch(value) is not None


def check_structure(obj: Any, depth: int = 0) -> None:
    """Every key and string value must be short plain ASCII (or an allow-listed keyword)."""
    if depth > 12:
        raise GuardError("output refused: summary nested too deeply")
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str) or not _is_safe_string(key):
                raise GuardError("output refused: unsafe summary key")
            check_structure(value, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            check_structure(item, depth + 1)
    elif isinstance(obj, str):
        if not _is_safe_string(obj):
            raise GuardError("output refused: unsafe summary string")
    elif obj is not None and not isinstance(obj, (int, float, bool)):
        raise GuardError("output refused: unsupported summary value type")


def render_summary(summary: dict[str, Any]) -> str:
    """Serialize and check a summary. Raises GuardError instead of returning unsafe output."""
    check_structure(summary)
    text = json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True)
    check_text(text)
    return text + "\n"


def write_summary(path: Path, summary: dict[str, Any]) -> None:
    text = render_summary(summary)  # raises before anything is written
    path.write_text(text, encoding="utf-8")


class GuardedLog:
    """Run log: every line is checked before it is printed or appended to the log file."""

    def __init__(self, path: Path | None) -> None:
        self._path = path
        if path is not None:
            path.write_text("", encoding="utf-8")

    def __call__(self, message: str) -> None:
        check_text(message)
        if not _SAFE_STRING_RE.fullmatch(message.replace("|", " ").replace("[", "(").replace("]", ")")):
            raise GuardError("log line refused: unexpected characters")
        print(message, flush=True)
        if self._path is not None:
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(message + "\n")
