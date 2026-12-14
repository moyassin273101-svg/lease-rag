#!/usr/bin/env python3
"""Documentation consistency checks for Lease-RAG (stdlib only, Python 3.12).

Checks:
  1. Every relative Markdown link and #anchor in docs/, CLAUDE.md, HANDOFF.md, .claude/skills/,
     and README.md (if present) resolves.
  2. Every OPEN-n / ARCH-n reference is defined exactly once (a table row starting "| OPEN-n |" in
     docs/security/database-security.md, "| ARCH-n |" in
     docs/architecture/architecture-and-build-plan.md),
     and every ADR-nnnn reference matches exactly one file docs/adr/nnnn-*.md.
  3. The T-numbers in database-security.md section 15 are unique and gapless from T1.
  4. CLAUDE.md has fewer than 120 lines.

Usage: python scripts/ci/check_docs.py [repo_root]
Exit code 0 when all checks pass, 1 otherwise. Messages name the file and line.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

CLAUDE_MD_MAX_LINES = 120  # CLAUDE.md must stay under this many lines
DB_SECURITY = Path("docs/security/database-security.md")
ARCHITECTURE = Path("docs/architecture/architecture-and-build-plan.md")
ADR_DIR = Path("docs/adr")
TESTS_SECTION = re.compile(r"^##\s+15\.\s")

FENCE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
REF = re.compile(r"\b(OPEN|ARCH)-(\d+)\b")
ADR_REF = re.compile(r"\bADR-(\d{4})\b")
DEF_ROW = re.compile(r"^\|\s*(OPEN|ARCH)-(\d+)\s*\|")
T_ROW = re.compile(r"^\|\s*T(\d+)\s*\|")


def markdown_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for name in ("CLAUDE.md", "HANDOFF.md", "README.md"):
        if (root / name).is_file():
            files.append(root / name)
    for folder in ("docs", ".claude/skills"):
        if (root / folder).is_dir():
            files.extend(sorted((root / folder).rglob("*.md")))
    return files


def prose_lines(text: str) -> list[tuple[int, str]]:
    """Lines outside fenced code blocks, with inline code removed. 1-based line numbers."""
    out: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append((number, INLINE_CODE.sub("", line)))
    return out


def slugify(heading: str) -> str:
    """GitHub-style anchor: strip markup, lowercase, drop punctuation, spaces to hyphens."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)  # links -> their text
    text = text.replace("`", "").replace("*", "")
    text = re.sub(r"<[^>]+>", "", text).strip().lower()
    kept = []
    for ch in text:
        if ch in (" ", "-", "_") or unicodedata.category(ch)[0] in ("L", "N", "M"):
            kept.append(ch)
    return "".join(kept).replace(" ", "-")


def anchors_of(path: Path, cache: dict[Path, set[str]]) -> set[str]:
    if path not in cache:
        seen: dict[str, int] = {}
        result: set[str] = set()
        in_fence = False
        for line in path.read_text(encoding="utf-8").splitlines():
            if FENCE.match(line):
                in_fence = not in_fence
                continue
            match = None if in_fence else HEADING.match(line)
            if match:
                base = slugify(match.group(2))
                count = seen.get(base, 0)
                seen[base] = count + 1
                result.add(base if count == 0 else f"{base}-{count}")
        cache[path] = result
    return cache[path]


def check_links(root: Path, files: list[Path]) -> list[str]:
    errors: list[str] = []
    cache: dict[Path, set[str]] = {}
    for file in files:
        rel = file.relative_to(root).as_posix()
        for number, line in prose_lines(file.read_text(encoding="utf-8")):
            for match in LINK.finditer(line):
                link = match.group(1)
                if SCHEME.match(link) or link.startswith("//"):
                    continue  # external links are not checked (no network in this job)
                target, _, fragment = link.partition("#")
                target_path = (file.parent / target).resolve() if target else file.resolve()
                if not target_path.exists():
                    errors.append(f"{rel}:{number}: broken link '{link}' (file not found)")
                    continue
                if (
                    fragment
                    and target_path.suffix.lower() == ".md"
                    and fragment.lower() not in anchors_of(target_path, cache)
                ):
                    errors.append(f"{rel}:{number}: broken anchor '{link}' (no such heading)")
    return errors


def definitions(path: Path, kind: str) -> dict[int, list[int]]:
    found: dict[int, list[int]] = {}
    if not path.is_file():
        return found
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        match = DEF_ROW.match(line)
        if match and match.group(1) == kind:
            found.setdefault(int(match.group(2)), []).append(number)
    return found


def check_ids(root: Path, files: list[Path]) -> list[str]:
    errors: list[str] = []
    defined = {
        "OPEN": (definitions(root / DB_SECURITY, "OPEN"), DB_SECURITY.as_posix()),
        "ARCH": (definitions(root / ARCHITECTURE, "ARCH"), ARCHITECTURE.as_posix()),
    }
    for kind, (table, where) in defined.items():
        for n, lines in sorted(table.items()):
            if len(lines) > 1:
                errors.append(f"{where}: {kind}-{n} defined {len(lines)} times (lines {lines})")
    adr_files: dict[str, list[str]] = {}
    if (root / ADR_DIR).is_dir():
        for adr in (root / ADR_DIR).glob("[0-9][0-9][0-9][0-9]-*.md"):
            adr_files.setdefault(adr.name[:4], []).append(adr.name)
    for adr_number, names in sorted(adr_files.items()):
        if len(names) > 1:
            errors.append(
                f"{ADR_DIR.as_posix()}: ADR-{adr_number} has {len(names)} files {sorted(names)}"
            )
    for file in files:
        rel = file.relative_to(root).as_posix()
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
            for match in REF.finditer(line):
                kind, n = match.group(1), int(match.group(2))
                table, where = defined[kind]
                if n not in table:
                    errors.append(f"{rel}:{number}: {kind}-{n} is not defined in {where}")
            for match in ADR_REF.finditer(line):
                if match.group(1) == "0000":
                    continue  # template placeholder
                if match.group(1) not in adr_files:
                    errors.append(
                        f"{rel}:{number}: ADR-{match.group(1)} has no file in {ADR_DIR.as_posix()}/"
                    )
    return errors


def check_test_numbers(root: Path) -> list[str]:
    path = root / DB_SECURITY
    if not path.is_file():
        return [f"{DB_SECURITY.as_posix()}: file not found"]
    numbers: list[tuple[int, int]] = []
    in_section = False
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.startswith("## "):
            in_section = bool(TESTS_SECTION.match(line))
            continue
        match = T_ROW.match(line) if in_section else None
        if match:
            numbers.append((int(match.group(1)), line_no))
    where = f"{DB_SECURITY.as_posix()} section 15"
    if not numbers:
        return [f"{where}: no test rows (| Tn |) found"]
    errors: list[str] = []
    seen: dict[int, int] = {}
    for n, line_no in numbers:
        if n in seen:
            errors.append(f"{where}: T{n} duplicated (lines {seen[n]} and {line_no})")
        seen.setdefault(n, line_no)
    missing = sorted(set(range(1, max(seen) + 1)) - set(seen))
    if missing:
        errors.append(f"{where}: gap in T-numbers, missing {', '.join(f'T{n}' for n in missing)}")
    return errors


def check_claude_md(root: Path) -> list[str]:
    path = root / "CLAUDE.md"
    if not path.is_file():
        return ["CLAUDE.md: file not found"]
    count = len(path.read_text(encoding="utf-8").splitlines())
    if count >= CLAUDE_MD_MAX_LINES:
        return [f"CLAUDE.md: {count} lines; must stay under {CLAUDE_MD_MAX_LINES}"]
    return []


def run(root: Path) -> list[str]:
    files = markdown_files(root)
    return (
        check_links(root, files)
        + check_ids(root, files)
        + check_test_numbers(root)
        + check_claude_md(root)
    )


def main(argv: list[str]) -> int:
    root = Path(argv[1] if len(argv) > 1 else ".").resolve()
    errors = run(root)
    if errors:
        sys.stdout.write(f"check_docs: {len(errors)} problem(s) found:\n")
        for error in errors:
            sys.stdout.write(f"  - {error}\n")
        return 1
    sys.stdout.write(f"check_docs: OK ({len(markdown_files(root))} Markdown files checked)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
