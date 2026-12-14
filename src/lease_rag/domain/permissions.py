"""The permission catalogue.

Every code here is checked somewhere in the code or in an RLS policy; the ``app.permissions``
table holds exactly these rows (seeded by migration 0002, compared by a test). Permissions are
never created at runtime. Authorization is decided by these codes, never by a role name
(CLAUDE.md rule 6).
"""

from enum import StrEnum


class Permission(StrEnum):
    CONTRACT_READ = "contract:read"
    CONTRACT_READ_ALL = "contract:read_all"
    CONTRACT_ASSIGN_CITY = "contract:assign_city"
    CONTRACT_CHANGE_CITY = "contract:change_city"
    USER_MANAGE = "user:manage"
    USER_MANAGE_CITIES = "user:manage_cities"
    CITY_MANAGE = "city:manage"
