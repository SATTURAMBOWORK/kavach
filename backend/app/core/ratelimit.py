"""Fixed-window rate limits on Redis, e.g. "10 reports per hour per IP"."""

import time
from dataclasses import dataclass

from redis.asyncio import Redis


class RateLimitUnavailable(Exception):
    """Redis is down. Callers protecting writes should refuse rather than allow unlimited use."""


@dataclass(frozen=True)
class Limit:
    count: int
    window_s: int


class RateLimiter:
    def __init__(self, redis: Redis, prefix: str = "kavach:rl:") -> None:
        self._redis = redis
        self._prefix = prefix

    async def hit(self, name: str, subject: str, limits: list[Limit]) -> int | None:
        """Count one use. Returns None if allowed, else seconds until the caller may retry.
        Every limit is counted even when one is exceeded, so hammering doesn't help."""
        now = int(time.time())
        retry_after: int | None = None
        try:
            pipe = self._redis.pipeline()
            keys = []
            for limit in limits:
                window = now // limit.window_s
                key = f"{self._prefix}{name}:{limit.window_s}:{window}:{subject}"
                keys.append(key)
                pipe.incr(key)
                pipe.expire(key, limit.window_s, nx=True)
            results = await pipe.execute()
        except Exception as exc:
            raise RateLimitUnavailable(repr(exc)) from exc
        for i, limit in enumerate(limits):
            used = results[i * 2]
            if used > limit.count:
                wait = limit.window_s - now % limit.window_s
                retry_after = max(retry_after or 0, wait)
        return retry_after
