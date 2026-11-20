"""get_domain_age: when was this domain registered? Brand-new domains are a strong scam signal.

Uses RDAP (the JSON successor to WHOIS) via the rdap.org bootstrap service, which redirects to the
right registry for each TLD.
"""

import asyncio
from datetime import UTC, datetime

import httpx

from app.tools.base import ToolContext, ToolResult, registrable_domain

NAME = "get_domain_age"
RDAP_URL = "https://rdap.org/domain/{domain}"
YOUNG_DAYS = 30


def _registration_date(rdap: dict) -> datetime | None:
    for event in rdap.get("events", []):
        if event.get("eventAction") == "registration" and event.get("eventDate"):
            return datetime.fromisoformat(event["eventDate"].replace("Z", "+00:00"))
    return None


async def _fetch_rdap(ctx: ToolContext, domain: str, attempts: int = 3) -> httpx.Response:
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = await ctx.http.get(
                RDAP_URL.format(domain=domain),
                headers={"Accept": "application/rdap+json"},
                follow_redirects=True,  # rdap.org is a trusted bootstrap redirector
            )
            if resp.status_code < 500 and resp.status_code != 429:
                return resp
            last = httpx.HTTPStatusError(f"{resp.status_code}", request=resp.request, response=resp)
        except httpx.TransportError as exc:
            last = exc
        if attempt < attempts - 1:
            await asyncio.sleep(0.5 * 2**attempt)
    raise last or RuntimeError("rdap lookup failed")


async def get_domain_age(domain: str, ctx: ToolContext, now: datetime | None = None) -> ToolResult:
    registrable = registrable_domain(domain)
    if registrable is None:
        return ToolResult(
            tool=NAME, input=domain, ok=False, summary="Not a valid domain", error="invalid_domain"
        )

    cache_key = f"domain_age:{registrable}"
    created_iso = await ctx.cache.get(cache_key)
    if created_iso is None:
        try:
            resp = await _fetch_rdap(ctx, registrable)
        except Exception as exc:
            return ToolResult(
                tool=NAME,
                input=domain,
                ok=False,
                summary=f"Could not look up registration date for {registrable}",
                error=repr(exc),
            )
        if resp.status_code == 404:
            return ToolResult(
                tool=NAME,
                input=domain,
                ok=True,
                summary=f"No registration record found for {registrable}",
                data={"registrable": registrable, "found": False},
            )
        if resp.status_code != 200:
            return ToolResult(
                tool=NAME,
                input=domain,
                ok=False,
                summary=f"Registry lookup for {registrable} failed",
                error=f"rdap status {resp.status_code}",
            )
        created = _registration_date(resp.json())
        if created is None:
            return ToolResult(
                tool=NAME,
                input=domain,
                ok=False,
                summary=f"Registry did not publish a creation date for {registrable}",
                error="no_registration_event",
            )
        created_iso = created.isoformat()
        await ctx.cache.set(cache_key, created_iso, ctx.cache_ttl)

    created = datetime.fromisoformat(created_iso)
    age_days = ((now or datetime.now(UTC)) - created).days
    young = age_days < YOUNG_DAYS
    summary = f"{registrable} was registered {age_days} days ago (on {created.date()})"
    if young:
        summary += f" — less than {YOUNG_DAYS} days old"
    return ToolResult(
        tool=NAME,
        input=domain,
        ok=True,
        summary=summary,
        data={
            "registrable": registrable,
            "found": True,
            "created": created.date().isoformat(),
            "age_days": age_days,
            "young": young,
        },
    )
