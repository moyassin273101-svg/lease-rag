"""The permission catalogue and the fixed identifiers of the system roles.

Every code here is checked somewhere in the code or in an RLS policy; the ``app.permissions``
table holds exactly these rows (seeded by migrations 0002, 0013, 0033 and 0036, compared by a test).
Permissions are never created at runtime. Authorization is decided by these codes, never by a
role name (CLAUDE.md rule 6).
"""

from enum import StrEnum
from typing import Final
from uuid import UUID


class Permission(StrEnum):
    CONTRACT_READ = "contract:read"
    CONTRACT_READ_ALL = "contract:read_all"
    CONTRACT_ASSIGN_CITY = "contract:assign_city"
    CONTRACT_CONFIRM_TERMS = "contract:confirm_terms"
    CONTRACT_CHANGE_CITY = "contract:change_city"
    CONTRACT_ARCHIVE = "contract:archive"
    CONTRACT_REPROCESS = "contract:reprocess"
    # P-23 (0036). The admin contracts table; it widens no row access.
    CONTRACT_READ_DETAILS = "contract:read_details"
    # P-23 (0036). Uploading contract files (OPEN-31).
    CONTRACT_UPLOAD = "contract:upload"
    # Held only by the service principal (migration 0013); never grantable through the API.
    CONTRACT_INGEST = "contract:ingest"
    USER_MANAGE = "user:manage"
    USER_MANAGE_CITIES = "user:manage_cities"
    CITY_MANAGE = "city:manage"


# Role rows created by migration 0013 with fixed IDs (docs/design/phase3b-plan.md section 5).
# Code refers to a role by ID only to grant it (seed, bootstrap); access decisions use Permission.
ROLE_ADMINISTRATOR: Final = UUID("00000000-0000-0000-0001-000000000001")
ROLE_READER_ALL: Final = UUID("00000000-0000-0000-0001-000000000002")
ROLE_CITY_READER: Final = UUID("00000000-0000-0000-0001-000000000003")
ROLE_INGESTION_SERVICE: Final = UUID("00000000-0000-0000-0001-000000000004")
# Migration 0036: holds contract:upload only; given and taken with `can_upload` of a user.
ROLE_CONTRACT_UPLOADER: Final = UUID("00000000-0000-0000-0001-000000000005")

# The service principal of the folder sync (Phase 4), as which the loader acts.
SERVICE_FOLDER_SYNC: Final = UUID("00000000-0000-0000-0002-000000000001")
