"""Health endpoints for the process supervisor and the load balancer.

They return no version, host, or configuration detail.
"""

from typing import Literal

from fastapi import APIRouter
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
async def ready() -> HealthStatus:
    """Report that the process can serve requests.

    No dependency is checked yet; the database check is added in Phase 3.
    """
    return HealthStatus()
