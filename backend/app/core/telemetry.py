"""Tracing: what each request did, how long each step took, and how many tokens it used.

One `Trace` per request (started by `TelemetryMiddleware`) collects an `Observation` for every
LLM call, transcription, tool call and knowledge-base search. The current trace lives in a
context variable, so deep code (the LLM client, the agent's tool runner) can record into it
without being passed anything; with no trace active, recording is a no-op.

When the request ends the trace goes to two places, both optional and both never fatal:
- `Stats` (Redis): a compact summary per request, read back by GET /stats and the dashboard.
- `LangfuseExporter`: the full trace, if Langfuse keys are set.

Privacy: a trace holds no IPs and, unless `content` is enabled, no message text: only names,
timings, token counts, ok/failed and the verdict label. With `content` enabled, LLM prompts and
answers are included; they are already redacted (OTPs, cards, account and Aadhaar numbers).
"""

import asyncio
import base64
import contextlib
import json
import logging
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from redis.asyncio import Redis

logger = logging.getLogger(__name__)


@dataclass
class Observation:
    kind: Literal["generation", "span"]
    name: str  # e.g. "VerdictDraft", "check_lookalike_domain"
    start: float  # unix time, seconds
    end: float
    ok: bool = True
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    error: str | None = None
    input: Any = None  # only kept when content is enabled
    output: Any = None

    @property
    def ms(self) -> float:
        return round((self.end - self.start) * 1000, 1)


@dataclass
class Trace:
    name: str  # route, e.g. "POST /analyze"
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    start: float = field(default_factory=time.time)
    end: float | None = None
    status: int | None = None
    # Set by the endpoint: "ok" | "busy" | "timeout" | "error" | "rejected" | "rate_limited"
    outcome: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)  # e.g. source, label, intent
    observations: list[Observation] = field(default_factory=list)
    content: bool = False

    @property
    def ms(self) -> float:
        return round(((self.end or time.time()) - self.start) * 1000, 1)

    def tokens(self) -> tuple[int, int]:
        gens = [o for o in self.observations if o.kind == "generation"]
        return (
            sum(o.input_tokens or 0 for o in gens),
            sum(o.output_tokens or 0 for o in gens),
        )

    def summary(self) -> dict[str, Any]:
        """The compact form kept in Redis for /stats."""
        tin, tout = self.tokens()
        return {
            "ts": round(self.start, 3),
            "route": self.name,
            "status": self.status,
            "outcome": self.outcome or _outcome_from_status(self.status),
            "ms": self.ms,
            "tokens_in": tin,
            "tokens_out": tout,
            **{k: v for k, v in self.meta.items() if k in ("source", "label", "intent")},
            "steps": [
                {"kind": o.kind, "name": o.name, "ms": o.ms, "ok": o.ok} for o in self.observations
            ],
        }


def _outcome_from_status(status: int | None) -> str:
    if status is None:
        return "error"
    if status < 400:
        return "ok"
    if status == 429:
        return "rate_limited"
    if status == 503:
        return "busy"
    if status == 504:
        return "timeout"
    if status < 500:
        return "rejected"
    return "error"


_current: ContextVar[Trace | None] = ContextVar("kavach_trace", default=None)


def current_trace() -> Trace | None:
    return _current.get()


def annotate(**meta: Any) -> None:
    """Attach facts about the request to the current trace (no-op without one)."""
    trace = _current.get()
    if trace is not None:
        for key, value in meta.items():
            if key == "outcome":
                trace.outcome = value
            else:
                trace.meta[key] = value


def content_enabled() -> bool:
    trace = _current.get()
    return bool(trace and trace.content)


def record(obs: Observation) -> None:
    trace = _current.get()
    if trace is not None:
        if not trace.content:
            obs.input = obs.output = None
        trace.observations.append(obs)


class span:
    """`async with span("check_lookalike_domain") as s: ...` records how long the block took,
    and whether it raised. Set `s.ok = False` for a failure that didn't raise."""

    def __init__(self, name: str) -> None:
        self.obs = Observation(kind="span", name=name, start=0.0, end=0.0)

    @property
    def ok(self) -> bool:
        return self.obs.ok

    @ok.setter
    def ok(self, value: bool) -> None:
        self.obs.ok = value

    async def __aenter__(self) -> "span":
        self.obs.start = time.time()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.obs.end = time.time()
        if exc is not None:
            self.obs.ok = False
            self.obs.error = type(exc).__name__
        record(self.obs)


# --- sinks ---


class Stats:
    """Most recent request summaries in a capped Redis list, plus a per-day token counter."""

    def __init__(self, redis: Redis, keep: int = 2000, prefix: str = "kavach:stats:") -> None:
        self._redis = redis
        self._keep = keep
        self._list = prefix + "requests"
        self._tokens = prefix + "tokens:"

    @staticmethod
    def day(ts: float | None = None) -> str:
        return datetime.fromtimestamp(ts or time.time(), UTC).strftime("%Y-%m-%d")

    async def add(self, trace: Trace) -> None:
        summary = trace.summary()
        tokens = summary["tokens_in"] + summary["tokens_out"]
        pipe = self._redis.pipeline()
        pipe.lpush(self._list, json.dumps(summary, separators=(",", ":")))
        pipe.ltrim(self._list, 0, self._keep - 1)
        if tokens:
            key = self._tokens + self.day(trace.start)
            pipe.incrby(key, tokens)
            pipe.expire(key, 8 * 86400)
        await pipe.execute()

    async def recent(self) -> list[dict[str, Any]]:
        return [json.loads(x) for x in await self._redis.lrange(self._list, 0, -1)]

    async def tokens_by_day(self, days: int = 7) -> dict[str, int]:
        now = time.time()
        keys = [self.day(now - i * 86400) for i in range(days)]
        values = await self._redis.mget([self._tokens + k for k in keys])
        return {k: int(v or 0) for k, v in zip(keys, values, strict=True)}


class LangfuseExporter:
    """Sends traces to Langfuse's public ingestion API in small batches, in the background.
    Plain HTTP (no SDK): a trace-create event plus one span/generation event per step."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        host: str,
        public_key: str,
        secret_key: str,
        flush_every: float = 5.0,
        max_queue: int = 1000,
    ) -> None:
        self._http = http
        self._url = host.rstrip("/") + "/api/public/ingestion"
        token = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}"}
        self._queue: list[dict] = []
        self._max_queue = max_queue
        self._flush_every = flush_every
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        await self.flush()

    def add(self, trace: Trace) -> None:
        events = trace_events(trace)
        if len(self._queue) + len(events) > self._max_queue:
            logger.warning("langfuse queue full, dropping trace")
            return
        self._queue.extend(events)

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._flush_every)
            await self.flush()

    async def flush(self) -> None:
        while self._queue:
            batch, self._queue = self._queue[:100], self._queue[100:]
            try:
                resp = await self._http.post(
                    self._url, json={"batch": batch}, headers=self._headers, timeout=10
                )
                if resp.status_code >= 400:
                    logger.warning(
                        "langfuse ingestion failed",
                        extra={"status": resp.status_code, "body": resp.text[:200]},
                    )
            except httpx.HTTPError as exc:
                logger.warning("langfuse unreachable", extra={"error": repr(exc)})
                return  # keep nothing: traces are best-effort


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat().replace("+00:00", "Z")


def trace_events(trace: Trace) -> list[dict]:
    """A trace in Langfuse's ingestion format."""
    end = trace.end or time.time()

    def event(kind: str, body: dict) -> dict:
        return {"id": uuid.uuid4().hex, "timestamp": _iso(end), "type": kind, "body": body}

    summary = trace.summary()
    events = [
        event(
            "trace-create",
            {
                "id": trace.id,
                "timestamp": _iso(trace.start),
                "name": trace.name,
                "metadata": {
                    "status": trace.status,
                    "outcome": summary["outcome"],
                    "duration_ms": trace.ms,
                    **trace.meta,
                },
                "tags": [t for t in (summary["outcome"], trace.meta.get("source")) if t],
            },
        )
    ]
    for obs in trace.observations:
        body: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "traceId": trace.id,
            "name": obs.name,
            "startTime": _iso(obs.start),
            "endTime": _iso(obs.end),
            "level": "DEFAULT" if obs.ok else "ERROR",
        }
        if obs.error:
            body["statusMessage"] = obs.error
        if obs.input is not None:
            body["input"] = obs.input
        if obs.output is not None:
            body["output"] = obs.output
        if obs.kind == "generation":
            body["model"] = obs.model
            body["usage"] = {
                "input": obs.input_tokens or 0,
                "output": obs.output_tokens or 0,
                "unit": "TOKENS",
            }
            events.append(event("generation-create", body))
        else:
            events.append(event("span-create", body))
    return events


@dataclass
class Telemetry:
    stats: Stats | None = None
    langfuse: LangfuseExporter | None = None
    content: bool = False

    async def finish(self, trace: Trace) -> None:
        trace.end = trace.end or time.time()
        if self.stats is not None:
            try:
                await self.stats.add(trace)
            except Exception as exc:
                logger.warning("stats write failed", extra={"error": repr(exc)})
        if self.langfuse is not None:
            self.langfuse.add(trace)


# Requests worth tracing: the ones that do real work. Health checks and PDF downloads are not.
_TRACED = (("POST", "/analyze"), ("POST", "/cases/"), ("POST", "/reports"))


class TelemetryMiddleware:
    """Pure ASGI (not BaseHTTPMiddleware) so a streamed response is traced until its last
    event, and so the trace's context variable is visible inside the endpoint."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        telemetry: Telemetry | None = None
        if scope["type"] == "http":
            telemetry = getattr(scope["app"].state, "telemetry", None)
        method, path = scope.get("method", ""), scope.get("path", "")
        if telemetry is None or not any(method == m and path.startswith(p) for m, p in _TRACED):
            await self.app(scope, receive, send)
            return

        trace = Trace(name=f"{method} {_route_name(path)}", content=telemetry.content)
        token = _current.set(trace)

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                trace.status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            # A streamed body may finish in another context; the trace is done either way.
            with contextlib.suppress(ValueError):
                _current.reset(token)
            trace.end = time.time()
            await telemetry.finish(trace)


def _route_name(path: str) -> str:
    """Drop case IDs so routes group together: /cases/<id>/recovery/reply."""
    parts = path.split("/")
    if len(parts) > 2 and parts[1] == "cases":
        parts[2] = "{id}"
    return "/".join(parts)
