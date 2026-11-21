import logging
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.identifiers import ReportKind, normalise
from app.core.ratelimit import Limit, RateLimiter, RateLimitUnavailable
from app.models.verdict import SCAM_TYPES
from app.reports.store import ReportStore
from app.tools import lookalike

logger = logging.getLogger(__name__)
router = APIRouter(tags=["reports"])


class ReportIn(BaseModel):
    kind: ReportKind = Field(description="What is being reported: phone, upi or url")
    value: str = Field(max_length=500, description="The number, UPI ID or link")
    scam_type: str | None = Field(default=None, description="Optional: one of the scam types")


class ReportOut(BaseModel):
    status: str  # "recorded" | "already_reported"
    kind: ReportKind
    value: str  # canonical form that was stored


def get_store(request: Request) -> ReportStore:
    return request.app.state.reports


def get_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


def client_ip(request: Request) -> str:
    """The caller's IP. Only trusts X-Forwarded-For when told the API is behind a proxy."""
    if get_settings().trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/reports", response_model=ReportOut, status_code=status.HTTP_201_CREATED)
async def create_report(
    report: ReportIn,
    request: Request,
    response: Response,
    store: Annotated[ReportStore, Depends(get_store)],
    limiter: Annotated[RateLimiter, Depends(get_limiter)],
) -> ReportOut:
    """Report a scammer's phone number, UPI ID or link. Reports are anonymous and unverified;
    Kavach only warns about a value once several different people have reported it."""
    settings = get_settings()
    value = normalise(report.kind, report.value)
    if value is None:
        raise HTTPException(422, f"That doesn't look like a valid {_LABELS[report.kind]}.")
    if report.kind == "url" and lookalike.is_trusted_domain(value):
        raise HTTPException(422, "That is an official website, so it can't be reported here.")
    if report.scam_type is not None and report.scam_type not in SCAM_TYPES:
        raise HTTPException(422, f"Unknown scam type. Use one of: {', '.join(SCAM_TYPES)}.")

    ip = client_ip(request)
    try:
        retry_after = await limiter.hit(
            "reports",
            ip,
            [
                Limit(settings.reports_per_hour, 3600),
                Limit(settings.reports_per_day, 86400),
            ],
        )
    except RateLimitUnavailable as exc:
        logger.error("rate limiter unavailable", extra={"error": str(exc)})
        raise HTTPException(503, "Reporting is unavailable right now. Please try later.") from exc
    if retry_after is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many reports from your connection. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        recorded = await store.add(report.kind, value, report.scam_type, ip)
    except (OSError, asyncpg.PostgresError) as exc:
        logger.error("report store failed", extra={"error": repr(exc)})
        raise HTTPException(503, "Reporting is unavailable right now. Please try later.") from exc
    logger.info("report", extra={"kind": report.kind, "recorded": recorded})
    if not recorded:
        response.status_code = status.HTTP_200_OK
    return ReportOut(
        status="recorded" if recorded else "already_reported", kind=report.kind, value=value
    )


_LABELS = {"phone": "phone number", "upi": "UPI ID", "url": "link"}
