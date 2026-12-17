"""JSON logging with the standard library.

Rules (CLAUDE.md rule 11): log lines carry identifiers, counts, durations, and outcome codes.
They never carry request or response bodies, headers, query strings, or exception messages —
an exception message can contain data. Only the fields in ``_EXTRA_FIELDS`` are written.
"""

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Final

NO_REQUEST: Final = "-"
request_id_var: ContextVar[str] = ContextVar("request_id", default=NO_REQUEST)

_EXTRA_FIELDS: Final = (
    "method",
    "path",
    "status",
    "duration_ms",
    "error_type",
    "stack",
    "kind",
    "count",
)
_HANDLER_MARK: Final = "_lease_rag_handler"
# Loggers the server writes to. Its messages can quote a request target (for example when a
# WebSocket upgrade is rejected), so every record from them passes through QueryStringFilter.
_SERVER_LOGGERS: Final = ("uvicorn", "uvicorn.error", "uvicorn.asgi")
_QUERY_STRING: Final = re.compile(r"\?[^\s\"']*")


class QueryStringFilter(logging.Filter):
    """Removes query strings from a record's message before any handler sees it.

    Defence in depth: the server runs with WebSocket support off (``--ws none``), so an upgrade
    request is handled as plain HTTP and logged by the request middleware, path only. If a
    server logger ever quotes a request target anyway, everything from ``?`` to the next space
    or quote is dropped.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _QUERY_STRING.sub("", record.getMessage())
        record.args = None
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Exception text is deliberately not rendered."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        for field in _EXTRA_FIELDS:
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str) -> None:
    """Install the JSON handler on the root logger. Safe to call more than once."""
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_MARK, False):
            root.removeHandler(existing)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    setattr(handler, _HANDLER_MARK, True)
    root.addHandler(handler)
    root.setLevel(level)

    # Server messages go through the same formatter, without query strings.
    for name in _SERVER_LOGGERS:
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
        for existing_filter in list(server_logger.filters):
            if isinstance(existing_filter, QueryStringFilter):
                server_logger.removeFilter(existing_filter)
        server_logger.addFilter(QueryStringFilter())
    # The server's own access log writes the full request line, query string included.
    # It stays off; the request middleware writes an access line without the query string.
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.propagate = False
    access_logger.disabled = True
    # HTTP client libraries log the full request URL, query string included, at INFO.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
