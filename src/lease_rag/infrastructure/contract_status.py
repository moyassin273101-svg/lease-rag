"""The derived status of a contract: its one definition (OPEN-24,
docs/design/bulk-import-design.md section 5.0).

The status is never stored. Every statement that shows, filters or counts it is built from the
constants below at import time; nothing of a request is ever put into the SQL text (CLAUDE.md
rule 9). In a statement ``c`` is the contract. The fragments add no access rule: rows are
decided by RLS, and ``authz.renewal_states()`` (0040) answers for readable contracts only.

- ``renewed``      a confirmed renewal has started; or its start is not confirmed and this
                   contract's own end date has passed;
- ``not_started``  the start date is in the future; or it is not known and the confirmed term of
                   the contract it renews still runs;
- ``expired``      the end date has passed (also when a renewal starts later: the gap);
- ``active``       everything else, a contract without a known end date included.
"""

from typing import Final

STATUSES: Final = ("active", "expired", "renewed", "not_started")
# The three views of the contract list (section 5.1): every status is in exactly one.
VIEWS: Final[dict[str, tuple[str, ...]]] = {
    "current": ("active",),
    "upcoming": ("not_started",),
    "archive": ("expired", "renewed"),
}

# The day in Riyadh; the database runs in UTC, where the day changes at 03:00 in Riyadh.
TODAY: Final = "(now() AT TIME ZONE 'Asia/Riyadh')::date"


# The date read from the current document version, while no person confirmed the terms (F-136,
# F-139, P-21).
_READ_DATE: Final = (
    "LEFT JOIN LATERAL (SELECT ef.value_text::date AS day, ef.verified "
    "  FROM app.contract_fields ef "
    "  JOIN app.contract_documents ed ON ed.id = ef.document_id AND ed.is_current "
    "    AND ef.extraction_run_id = ed.current_run_id "
    "  WHERE ef.contract_id = c.id AND ef.field_name = '{field}' "
    "    AND c.terms_confirmed_at IS NULL "
    "    AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "  ORDER BY ef.confidence DESC, ef.id LIMIT 1) {alias} ON true "
)
# fs and fe: the dates read; rs: the renewal state.
_JOINS: Final = (
    _READ_DATE.replace("{field}", "start_date_gregorian").replace("{alias}", "fs")
    + _READ_DATE.replace("{field}", "end_date_gregorian").replace("{alias}", "fe")
    + "LEFT JOIN authz.renewal_states() rs ON rs.contract_id = c.id "
)
_START: Final = "COALESCE(c.effective_from, fs.day)"
_END: Final = "COALESCE(c.effective_to, fe.day)"
STATUS: Final = (
    "CASE WHEN rs.renewal = 'taken_over' "
    "       OR (rs.renewal = 'start_unknown' AND {end} < {today}) THEN 'renewed' "
    "     WHEN {start} > {today} "
    "       OR ({start} IS NULL AND rs.predecessor_running) THEN 'not_started' "
    "     WHEN {end} < {today} THEN 'expired' "
    "     ELSE 'active' END"
)
# The renewing contract as r, read under RLS: no row for a caller who cannot read it. starts_on
# is its confirmed start date only. own_access: whether the caller reads it without
# contract:read_all (for the audit).
_RENEWAL_JOIN: Final = (
    "LEFT JOIN LATERAL (SELECT n.id, n.contract_number, "
    "    CASE WHEN n.terms_confirmed_at IS NOT NULL THEN n.effective_from END AS starts_on, "
    "    (n.city_id IN (SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = {user}) "
    "     OR (n.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "         AND {assign_city}::boolean)) AS own_access "
    "  FROM app.contracts n "
    "  WHERE n.renews_contract_id = {contract} AND n.number_confirmed_at IS NOT NULL "
    "    AND NOT n.archived "
    "  ORDER BY n.created_at DESC, n.id LIMIT 1) r ON true "
)


def fill(template: str, user: str = "", assign_city: str = "", contract: str = "c.id") -> str:
    """The template with its marks replaced by the fragments above. Called at import time with
    constants only: ``user`` and ``assign_city`` are the placeholders ($n) of the statement for
    the caller's ID and for "holds contract:assign_city" (needed by ``{renewal_join}`` only),
    ``contract`` the column the renewing
    contract is looked up by.

    Marks: ``{status}``, ``{status_joins}``, ``{renewal_confirmed}`` (a confirmed renewal exists,
    also one the caller cannot read: it names nothing), ``{renewal_join}``, ``{end}``."""
    for mark, text in (
        ("{status}", STATUS),
        ("{status_joins}", _JOINS),
        ("{renewal_confirmed}", "(rs.renewal IS NOT NULL)"),
        ("{renewal_join}", _RENEWAL_JOIN),
        ("{contract}", contract),
        ("{user}", user),
        ("{assign_city}", assign_city),
        ("{start}", _START),
        ("{end}", _END),
        ("{today}", TODAY),
    ):
        template = template.replace(mark, text)
    return template
