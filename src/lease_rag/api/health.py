"""Health endpoints for the process supervisor and the load balancer.

They return no version, host, or configuration detail.
"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter(prefix="/health", tags=["health"])


class HealthStatus(BaseModel):
    """Body of both health endpoints."""

    status: Literal["ok"] = "ok"


@router.get("/live")
async def live() -> HealthStatus:
    """Report that the process is running."""
    return HealthStatus()


@router.get("/ready")
async def ready(request: Request) -> HealthStatus:
    """Report that the process can serve requests.

    When a database is configured, a connection must answer; otherwise ``503`` with the
    generic error body (no detail about the failure).
    """
    database = getattr(request.app.state, "database", None)
    if database is not None and not await database.is_ready():
        raise HTTPException(503)
    return HealthStatus()
