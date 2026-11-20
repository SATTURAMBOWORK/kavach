from datetime import UTC, datetime

import httpx
import pytest

from app.tools import domain_age
from app.tools.domain_age import get_domain_age

NOW = datetime(2026, 11, 20, tzinfo=UTC)


def rdap(created: str) -> dict:
    return {"events": [{"eventAction": "registration", "eventDate": created}]}


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr(domain_age.asyncio, "sleep", instant)


async def test_young_domain_is_flagged(make_ctx):
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/domain/sbi-kyc.in"  # subdomain stripped
        return httpx.Response(200, json=rdap("2026-11-17T10:00:00Z"))

    r = await get_domain_age("login.sbi-kyc.in", make_ctx(handler), now=NOW)
    assert r.ok
    assert r.data["age_days"] == 2
    assert r.data["young"] is True
    assert "less than 30 days" in r.summary


async def test_old_domain(make_ctx):
    ctx = make_ctx(lambda req: httpx.Response(200, json=rdap("1999-03-01T00:00:00Z")))
    r = await get_domain_age("example.com", ctx, now=NOW)
    assert r.data["young"] is False


async def test_result_is_cached(make_ctx):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(200, json=rdap("2020-01-01T00:00:00Z"))

    ctx = make_ctx(handler)
    await get_domain_age("example.com", ctx, now=NOW)
    await get_domain_age("example.com", ctx, now=NOW)
    assert len(calls) == 1


async def test_not_found(make_ctx):
    r = await get_domain_age("nope-xyz.com", make_ctx(lambda req: httpx.Response(404)), now=NOW)
    assert r.ok and r.data["found"] is False


async def test_registry_errors_are_retried_then_reported(make_ctx):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(503)

    r = await get_domain_age("example.com", make_ctx(handler), now=NOW)
    assert r.ok is False
    assert len(calls) == 3


async def test_missing_registration_date(make_ctx):
    ctx = make_ctx(lambda req: httpx.Response(200, json={"events": []}))
    r = await get_domain_age("example.com", ctx, now=NOW)
    assert r.ok is False
