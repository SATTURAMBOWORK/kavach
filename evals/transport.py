"""HTTP transport for eval runs: caches model responses, paces requests, counts usage.

- **Cache:** responses to LLM and embedding calls are stored on disk, keyed by URL + request body
  (not the API key). Re-running an unchanged case costs nothing and gives the same answer, and
  after a prompt change only the calls that actually changed hit the API.
- **Pacing:** Groq's free tier allows ~8,000 tokens per minute. The transport reads the rate-limit
  headers, waits before a request that would exceed the limit, and waits out 429s itself, so the
  app's own retry logic never gives up mid-eval. A very long wait (the daily cap) is passed back
  as an error instead.
- **Usage:** tokens, waits and cache hits are added to the `Usage` of the current case, so
  latency can be reported without the time spent waiting on the free-tier limits.
"""

import asyncio
import contextvars
import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

_CACHED_PATHS = ("/chat/completions", "/embeddings", "/rerank")
_DURATION = re.compile(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?!s))?(?:(\d+(?:\.\d+)?)s)?"
                       r"(?:(\d+(?:\.\d+)?)ms)?")  # fmt: skip


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    cached_calls: int = 0
    waited_s: float = 0.0


current_usage: contextvars.ContextVar[Usage | None] = contextvars.ContextVar(
    "current_usage", default=None
)


def parse_duration(value: str | None) -> float:
    """Groq-style durations ("577ms", "7.66s", "1m26.4s", "2h3m") or plain seconds, to seconds."""
    if not value:
        return 0.0
    try:
        return float(value)
    except ValueError:
        pass
    m = _DURATION.fullmatch(value.strip())
    if not m or not any(m.groups()):
        return 0.0
    h, mins, s, ms = (float(g) if g else 0.0 for g in m.groups())
    return h * 3600 + mins * 60 + s + ms / 1000


class EvalTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        cache_dir: Path | None,
        inner: httpx.AsyncBaseTransport | None = None,
        max_wait_s: float = 90.0,
        attempts: int = 8,
    ) -> None:
        self._inner = inner or httpx.AsyncHTTPTransport()
        self._cache_dir = cache_dir
        self._max_wait = max_wait_s
        self._attempts = attempts
        self._locks: dict[str, asyncio.Lock] = {}
        # (host, model) -> (tokens remaining, monotonic time when the window resets)
        self._limits: dict[tuple[str, str], tuple[int, float]] = {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or not request.url.path.endswith(_CACHED_PATHS):
            return await self._inner.handle_async_request(request)
        body = await request.aread()
        key = hashlib.sha256(str(request.url).encode() + b"\n" + body).hexdigest()
        usage = current_usage.get()

        cached = self._read_cache(key)
        if cached is not None:
            if usage:
                usage.calls += 1
                usage.cached_calls += 1
                self._count_tokens(usage, cached)
            return httpx.Response(200, json=cached, request=request)

        # One request per API at a time, so the pacing below is accurate.
        lock = self._locks.setdefault(request.url.host, asyncio.Lock())
        async with lock:
            resp = await self._send_paced(request, body, usage)
        if resp.status_code == 200:
            data = resp.json()
            self._write_cache(key, data)
            if usage:
                usage.calls += 1
                self._count_tokens(usage, data)
        return resp

    async def _send_paced(self, request: httpx.Request, body: bytes, usage: Usage | None):
        try:
            model = str(json.loads(body).get("model", ""))
        except ValueError:
            model = ""
        bucket = (request.url.host, model)  # Groq limits are per model
        estimate = len(body) // 3 + 1500  # rough prompt tokens + room for the answer
        resp: httpx.Response | None = None
        for _ in range(self._attempts):
            remaining, reset_at = self._limits.get(bucket, (estimate, 0.0))
            if remaining < estimate and reset_at > time.monotonic():
                await self._wait(reset_at - time.monotonic() + 0.25, usage)
            raw = await self._inner.handle_async_request(request)
            await raw.aread()
            resp = _detach(raw, request)
            self._remember_limits(bucket, resp)
            if resp.status_code != 429:
                return resp
            wait = parse_duration(resp.headers.get("retry-after")) or 5.0
            if wait > self._max_wait:
                return resp  # daily cap: let the caller fail and stop the run
            await self._wait(wait + 0.25, usage)
        assert resp is not None
        return resp

    async def _wait(self, seconds: float, usage: Usage | None) -> None:
        if seconds <= 0:
            return
        if usage:
            usage.waited_s += seconds
        await asyncio.sleep(seconds)

    def _remember_limits(self, bucket: tuple[str, str], resp: httpx.Response) -> None:
        remaining = resp.headers.get("x-ratelimit-remaining-tokens")
        if remaining is None:
            return
        try:
            left = int(float(remaining))
        except ValueError:
            return
        reset = parse_duration(resp.headers.get("x-ratelimit-reset-tokens"))
        self._limits[bucket] = (left, time.monotonic() + reset)

    @staticmethod
    def _count_tokens(usage: Usage, data: dict) -> None:
        u = data.get("usage") or {}
        if "completion_tokens" in u:  # chat; embeddings tokens aren't LLM cost
            usage.prompt_tokens += u.get("prompt_tokens") or 0
            usage.completion_tokens += u.get("completion_tokens") or 0

    def _read_cache(self, key: str) -> dict | None:
        if self._cache_dir is None:
            return None
        path = self._cache_dir / key[:2] / f"{key}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write_cache(self, key: str, data: dict) -> None:
        if self._cache_dir is None:
            return
        path = self._cache_dir / key[:2] / f"{key}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    async def aclose(self) -> None:
        await self._inner.aclose()


def _detach(raw: httpx.Response, request: httpx.Request) -> httpx.Response:
    """A fresh, fully-read response. Drops encoding headers: the body is already decoded."""
    headers = [
        (k, v) for k, v in raw.headers.items()
        if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
    ]  # fmt: skip
    return httpx.Response(raw.status_code, headers=headers, content=raw.content, request=request)
