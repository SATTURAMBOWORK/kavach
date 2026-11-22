"""GET /stats: latency, token use and failure rates, from the recent request summaries in Redis.
GET /stats/dashboard: the same as a page. Both are off unless STATS_TOKEN is set, and /stats needs
it as a Bearer token. Nothing here is personal: routes, timings, token counts and labels only."""

import hmac
import secrets
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from app.core.config import get_settings
from app.core.telemetry import Stats

router = APIRouter(tags=["stats"])

_DASHBOARD = Path(__file__).with_name("stats_dashboard.html")


def _enabled() -> str:
    token = get_settings().stats_token
    if token is None or not token.get_secret_value():
        raise HTTPException(404, "Not Found")
    return token.get_secret_value()


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 1)


def _latency(values: list[float]) -> dict[str, float | None]:
    return {
        "p50": _percentile(values, 0.5),
        "p95": _percentile(values, 0.95),
        "max": round(max(values), 1) if values else None,
    }


def aggregate(rows: list[dict[str, Any]], since: float) -> dict[str, Any]:
    """Summarise request summaries newer than `since` (unix time)."""
    rows = [r for r in rows if r.get("ts", 0) >= since]
    by_route: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_route[r["route"]].append(r)

    routes = {}
    for route, rs in sorted(by_route.items()):
        ok_ms = [r["ms"] for r in rs if r["outcome"] == "ok"]
        routes[route] = {
            "requests": len(rs),
            "outcomes": dict(Counter(r["outcome"] for r in rs)),
            "latency_ms": _latency(ok_ms),
            "tokens": sum(r.get("tokens_in", 0) + r.get("tokens_out", 0) for r in rs),
        }

    steps: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        for s in r.get("steps", []):
            steps[(s["kind"], s["name"])].append(s)
    step_stats = [
        {
            "kind": kind,
            "name": name,
            "calls": len(ss),
            "failed": sum(1 for s in ss if not s["ok"]),
            "latency_ms": _latency([s["ms"] for s in ss]),
        }
        for (kind, name), ss in sorted(steps.items(), key=lambda kv: -len(kv[1]))
    ]

    analyses = [r for r in rows if r["route"].startswith("POST /analyze")]
    tokens_per = [r["tokens_in"] + r["tokens_out"] for r in analyses if r["outcome"] == "ok"]
    return {
        "requests": len(rows),
        "routes": routes,
        "steps": step_stats,
        "analyses": {
            "count": len(analyses),
            "labels": dict(Counter(r["label"] for r in analyses if r.get("label"))),
            "sources": dict(Counter(r["source"] for r in analyses if r.get("source"))),
            "tokens_per_analysis": {
                "mean": round(sum(tokens_per) / len(tokens_per)) if tokens_per else None,
                "p95": _percentile([float(t) for t in tokens_per], 0.95),
            },
        },
        "tokens": {
            "input": sum(r.get("tokens_in", 0) for r in rows),
            "output": sum(r.get("tokens_out", 0) for r in rows),
        },
    }


@router.get("/stats")
async def stats(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    hours: Annotated[float, Query(gt=0, le=24 * 7)] = 24,
) -> dict[str, Any]:
    """Latency, tokens and failures over the last `hours` (from the most recent requests)."""
    token = _enabled()
    given = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(401, "Missing or wrong stats token.")
    store: Stats | None = getattr(request.app.state, "stats", None)
    if store is None:
        raise HTTPException(503, "Stats are unavailable.")
    settings = get_settings()
    try:
        rows = await store.recent()
        by_day = await store.tokens_by_day(7)
    except Exception as exc:
        raise HTTPException(503, "Stats are unavailable (Redis).") from exc
    out = aggregate(rows, since=time.time() - hours * 3600)
    today = by_day[Stats.day()]
    slots = getattr(request.app.state, "slots", None)
    out.update(
        hours=hours,
        kept=len(rows),
        oldest=min((r["ts"] for r in rows), default=None),
        tokens_by_day=by_day,
        budget={
            "model": settings.llm_model,
            "daily_tokens": settings.llm_daily_token_budget,
            "used_today": today,
            "used_today_pct": round(100 * today / settings.llm_daily_token_budget, 1)
            if settings.llm_daily_token_budget
            else None,
            # Groq's free tier: no money is spent. Tokens are the cost that matters.
            "cost_usd": 0,
        },
        running_analyses=slots.in_use if slots else None,
    )
    return out


@router.get("/stats/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def dashboard() -> HTMLResponse:
    _enabled()
    nonce = secrets.token_urlsafe(16)
    html = _DASHBOARD.read_text(encoding="utf-8").replace("{{NONCE}}", nonce)
    return HTMLResponse(
        html,
        headers={
            "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'; "
            f"style-src 'nonce-{nonce}'; connect-src 'self'; frame-ancestors 'none'",
            "Cache-Control": "no-store",
        },
    )
