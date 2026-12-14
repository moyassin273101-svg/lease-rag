"""The development data set: synthetic users, cities, and contracts.

Everything here is made up (CLAUDE.md rule 15). User names end in "(dev)", addresses use the
reserved ``.invalid`` domain, contract numbers start with ``SYN-``. City names are public
geography. Arabic text is written as code-point escapes so that the file reads the same in
every editor.

These are development assumptions, not business decisions: the real roles, administrators, and
holders of ``contract:read_all`` are decided elsewhere (OPEN-15, OPEN-16).
"""

from dataclasses import dataclass
from typing import Final
from uuid import UUID, uuid5

from lease_rag.domain.permissions import Permission

_NAMESPACE: Final = UUID("6f1d1c5e-3b7a-4c53-9d0e-5a1e2f3b4c5d")
UNASSIGNED_CITY_ID: Final = UUID("00000000-0000-0000-0000-000000000001")
DEV_SUBJECT_PREFIX: Final = "dev:"


def dev_id(kind: str, name: str) -> UUID:
    """A stable ID for a seeded row, so the seed can be repeated."""
    return uuid5(_NAMESPACE, f"{kind}:{name}")


@dataclass(frozen=True)
class DevCity:
    code: str
    name: str
    name_ar: str


@dataclass(frozen=True)
class DevRole:
    name: str
    description: str
    permissions: tuple[Permission, ...]


@dataclass(frozen=True)
class DevUser:
    username: str
    display_name: str
    roles: tuple[str, ...]
    cities: tuple[str, ...] = ()
    is_active: bool = True

    @property
    def external_subject(self) -> str:
        return f"{DEV_SUBJECT_PREFIX}{self.username}"

    @property
    def email(self) -> str:
        return f"{self.username}@dev.invalid"


@dataclass(frozen=True)
class DevContract:
    number: str
    city: str | None  # None: unassigned
    status: str
    effective_from: str
    effective_to: str
    pages: int
    ocr_pages: tuple[int, ...] = ()
    renews: str | None = None
    suggested_city: str | None = None


# Spelling variants are not seeded: the administrator adds them with authz.add_city_variant.
CITIES: Final = (
    DevCity("RIYADH", "Riyadh", "\u0627\u0644\u0631\u064a\u0627\u0636"),
    DevCity("JEDDAH", "Jeddah", "\u062c\u062f\u0629"),
    DevCity("MAKKAH", "Makkah", "\u0645\u0643\u0629 \u0627\u0644\u0645\u0643\u0631\u0645\u0629"),
    DevCity(
        "MADINAH",
        "Madinah",
        "\u0627\u0644\u0645\u062f\u064a\u0646\u0629 \u0627\u0644\u0645\u0646\u0648\u0631\u0629",
    ),
    DevCity("DAMMAM", "Dammam", "\u0627\u0644\u062f\u0645\u0627\u0645"),
    DevCity("KHOBAR", "Khobar", "\u0627\u0644\u062e\u0628\u0631"),
    DevCity("TAIF", "Taif", "\u0627\u0644\u0637\u0627\u0626\u0641"),
    DevCity("TABUK", "Tabuk", "\u062a\u0628\u0648\u0643"),
    DevCity("ABHA", "Abha", "\u0623\u0628\u0647\u0627"),
    DevCity("BURAIDAH", "Buraidah", "\u0628\u0631\u064a\u062f\u0629"),
)

ROLES: Final = (
    DevRole(
        "administrator",
        "User, role, and city management; contract city assignment (rent department manager)",
        (
            Permission.CONTRACT_READ,
            Permission.CONTRACT_ASSIGN_CITY,
            Permission.CONTRACT_CHANGE_CITY,
            Permission.USER_MANAGE,
            Permission.USER_MANAGE_CITIES,
            Permission.CITY_MANAGE,
        ),
    ),
    DevRole(
        "reader_all",
        "Reads every contract, including unassigned ones",
        (Permission.CONTRACT_READ, Permission.CONTRACT_READ_ALL),
    ),
    DevRole(
        "city_reader", "Reads the contracts of the granted cities", (Permission.CONTRACT_READ,)
    ),
)

USERS: Final = (
    DevUser("admin", "Rent manager (dev)", ("administrator",)),
    DevUser("reader", "Read-all reader (dev)", ("reader_all",)),
    DevUser("city_a", "City user A (dev)", ("city_reader",), ("RIYADH", "JEDDAH")),
    DevUser("city_b", "City user B (dev)", ("city_reader",), ("DAMMAM",)),
    DevUser("nocity", "No-city user (dev)", ("city_reader",)),
    DevUser("inactive", "Inactive user (dev)", ("reader_all",), ("RIYADH",), is_active=False),
)

CONTRACTS: Final = (
    DevContract("SYN-0001", "RIYADH", "renewed", "2023-01-01", "2023-12-31", 3),
    DevContract("SYN-0002", "RIYADH", "active", "2024-01-01", "2024-12-31", 3, renews="SYN-0001"),
    DevContract("SYN-0003", "RIYADH", "active", "2024-03-01", "2026-02-28", 2, ocr_pages=(2,)),
    DevContract("SYN-0004", "JEDDAH", "active", "2024-06-01", "2025-05-31", 2),
    DevContract("SYN-0005", "JEDDAH", "expired", "2022-06-01", "2023-05-31", 2),
    DevContract("SYN-0006", "DAMMAM", "active", "2024-02-01", "2025-01-31", 3),
    DevContract("SYN-0007", "DAMMAM", "active", "2024-09-01", "2025-08-31", 2, ocr_pages=(1, 2)),
    DevContract("SYN-0008", "MAKKAH", "active", "2024-04-01", "2025-03-31", 2),
    DevContract("SYN-0009", None, "active", "2024-10-01", "2025-09-30", 2, suggested_city="JEDDAH"),
)
