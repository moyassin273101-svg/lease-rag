"""The employee sheet for the user import (ADR-0015): parsing and validation, no database.

The sheet is a CSV file in UTF-8 (Excel "CSV UTF-8"; a byte order mark is accepted) with the
columns ``employee_number``, ``name``, ``cities`` and ``role``. It holds personal data: it stays
on the operator's machine, and nothing here logs or prints a name or an employee number. Errors
name the row and a reason code only.

- ``employee_number`` is the login name: 3 to 64 characters of ``a-z 0-9 _ . -`` after trimming
  and lower-casing. Shorter numbers are refused, not padded (collisions).
- ``cities``: Arabic city names separated by «،» or «,», or «الكل» alone (every city active at
  import time; the database resolves the names).
- ``role``: ``admin`` or ``user``.
"""

import csv
import io
import re
from dataclasses import dataclass, field, replace
from typing import Final

COLUMNS: Final = ("employee_number", "name", "cities", "role")
ALL_CITIES: Final = "الكل"
ROLES: Final = frozenset({"admin", "user"})
MAX_ROWS: Final = 1000
# The csv module could not read the row. Its default field size limit is kept on purpose.
UNREADABLE: Final = "unreadable_row"
_NUMBER: Final = re.compile(r"[a-z0-9_.-]{3,64}")
_CITY_SEPARATOR: Final = re.compile(r"[،,]")


@dataclass(frozen=True)
class Employee:
    employee_number: str
    name: str
    role: str
    all_cities: bool
    cities: tuple[str, ...]
    # The row of the file (the header is row 1); blank lines are skipped, so it is not the
    # position in the list. Not part of the employee's identity.
    row: int = field(default=0, compare=False)


@dataclass(frozen=True)
class RowError:
    """A refused row: its number in the file (the header is row 1) and a reason code."""

    row: int
    reason: str

    def __str__(self) -> str:
        return f"row {self.row}: {self.reason}"


def parse(content: bytes) -> tuple[list[Employee], list[RowError]]:
    """Every row of the sheet, or every error found. The rows count only when there is no error:
    the import applies all of them or none."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], [RowError(1, "not_utf8")]
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader, None)
    except csv.Error:
        return [], [RowError(1, UNREADABLE)]
    if header is None or tuple(h.strip().lower() for h in header) != COLUMNS:
        return [], [RowError(1, "bad_header")]
    employees: list[Employee] = []
    errors: list[RowError] = []
    seen: set[str] = set()
    rows = enumerate(reader, start=2)
    row_number = 1
    while True:
        try:
            item = next(rows, None)
        except csv.Error:
            # The csv module refused the row (a field over its size limit): the row after the
            # last one read. Reading stops here; nothing of the sheet is applied.
            errors.append(RowError(row_number + 1, UNREADABLE))
            break
        if item is None:
            break
        row_number, row = item
        if not any(cell.strip() for cell in row):
            continue  # a blank line
        if len(employees) + len(errors) >= MAX_ROWS:
            errors.append(RowError(row_number, "too_many_rows"))
            break
        employee, reason = _employee(row)
        if employee is not None and employee.employee_number in seen:
            reason = "duplicate"
        if reason is not None or employee is None:
            errors.append(RowError(row_number, reason or "invalid_row"))
            continue
        seen.add(employee.employee_number)
        employees.append(replace(employee, row=row_number))
    if not employees and not errors:
        errors.append(RowError(2, "no_rows"))
    return (employees if not errors else []), errors


def _employee(row: list[str]) -> tuple[Employee | None, str | None]:
    if len(row) != len(COLUMNS):
        return None, "wrong_column_count"
    if any("\x00" in cell for cell in row):
        # The csv module accepts a NUL; the database's jsonb does not. Refused here, with the
        # row number, not later as a database error.
        return None, UNREADABLE
    number, name, cities, role = (cell.strip() for cell in row)
    number = number.lower()
    if not _NUMBER.fullmatch(number):
        return None, "bad_employee_number"
    if not 1 <= len(name) <= 200:
        return None, "bad_name"
    role = role.lower()
    if role not in ROLES:
        return None, "unknown_role"
    names = tuple(n.strip() for n in _CITY_SEPARATOR.split(cities) if n.strip())
    if not names:
        return None, "no_cities"
    if ALL_CITIES in names:
        if len(names) != 1:
            return None, "all_cities_with_others"
        return Employee(number, name, role, all_cities=True, cities=()), None
    if len(set(names)) != len(names) or any(len(n) > 100 for n in names):
        return None, "bad_cities"
    return Employee(number, name, role, all_cities=False, cities=names), None
