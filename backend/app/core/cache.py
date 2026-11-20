import json
import logging
from typing import Any

from redis.asyncio import Redis

logger = logging.getLogger(__name__)


class Cache:
    """JSON cache on Redis that fails open: if Redis is down, lookups just miss."""

    def __init__(self, redis: Redis | None, prefix: str = "kavach:") -> None:
        self._redis = redis
        self._prefix = prefix

    async def get(self, key: str) -> Any | None:
        if self._redis is None:
            return None
        try:
            raw = await self._redis.get(self._prefix + key)
        except Exception as exc:
            logger.warning("cache get failed", extra={"error": repr(exc)})
            return None
        return json.loads(raw) if raw is not None else None

    async def set(self, key: str, value: Any, ttl: int) -> None:
        if self._redis is None:
            return
        try:
            await self._redis.set(self._prefix + key, json.dumps(value), ex=ttl)
        except Exception as exc:
            logger.warning("cache set failed", extra={"error": repr(exc)})
