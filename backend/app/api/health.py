import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from app.core.config import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

Check = Callable[[], Awaitable[None]]


def get_checks(request: Request) -> dict[str, Check]:
    """Dependency checks run by /ready. Each raises on failure."""
    db = request.app.state.db
    redis = request.app.state.redis

    async def postgres() -> None:
        pool = await db.pool()
        has_vector = await pool.fetchval("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        if not has_vector:
            raise RuntimeError("pgvector extension not installed")

    async def redis_ping() -> None:
        await redis.ping()

    return {"postgres": postgres, "redis": redis_ping}


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up. Does not touch dependencies."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    response: Response, checks: Annotated[dict[str, Check], Depends(get_checks)]
) -> dict:
    """Readiness: every dependency the API needs is reachable."""
    timeout = get_settings().ready_check_timeout

    async def run(name: str, check: Check) -> tuple[str, str]:
        try:
            async with asyncio.timeout(timeout):
                await check()
            return name, "ok"
        except Exception as exc:
            logger.warning("readiness check failed", extra={"check": name, "error": repr(exc)})
            return name, "unavailable"

    results = dict(await asyncio.gather(*(run(n, c) for n, c in checks.items())))
    is_ready = all(v == "ok" for v in results.values())
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if is_ready else "not_ready", "checks": results}
