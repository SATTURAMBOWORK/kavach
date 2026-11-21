"""Phase 6: phone/UPI/link checks, community reports, rate limiting and /reports."""

import base64
import json
from datetime import UTC, datetime

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.agent.graph import follow_ups, plan_checks_for
from app.api.reports import get_limiter, get_store
from app.core.config import get_settings
from app.core.identifiers import normalise, normalise_phone, normalise_upi, normalise_url_domain
from app.core.ratelimit import Limit, RateLimiter, RateLimitUnavailable
from app.ingest.text import normalise_text
from app.main import app
from app.reports.store import ReportSummary
from app.tools.base import ToolResult
from app.tools.phone import check_phone_number
from app.tools.upi import check_upi_handle
from app.tools.url_reputation import SafeBrowsing, URLhaus, VirusTotal, check_url_reputation


class FakeReports:
    def __init__(self, counts: dict | None = None, fail: bool = False):
        self.counts = counts or {}
        self.fail = fail
        self.lookups = []

    async def lookup(self, kind, value):
        self.lookups.append((kind, value))
        if self.fail:
            raise OSError("db down")
        n, scam_type = self.counts.get((kind, value), (0, None))
        last = datetime(2026, 11, 20, tzinfo=UTC) if n else None
        return ReportSummary(reporters=n, last_reported=last, top_scam_type=scam_type)


# --- identifiers ---


@pytest.mark.parametrize(
    "raw,e164",
    [
        ("98765 43210", "+919876543210"),
        ("+91-98765-43210", "+919876543210"),
        ("09876543210", "+919876543210"),
        ("+92 300 1234567", "+923001234567"),
        ("98XXXXXX21", None),  # masked: letters must not become keypad digits
        ("12", None),
    ],
)
def test_normalise_phone(raw, e164):
    assert normalise_phone(raw) == e164


def test_normalise_upi_and_url():
    assert normalise_upi(" Rohan.Help@YBL ") == "rohan.help@ybl"
    assert normalise_upi("someone@gmail.com") is None
    assert normalise_url_domain("https://login.sbi-kyc.in/a?b=c") == "sbi-kyc.in"
    assert normalise_url_domain("not a link") is None
    assert normalise("url", "SBI-KYC.in/x") == "sbi-kyc.in"


# --- phone ---


async def test_indian_mobile(make_ctx):
    r = await check_phone_number("+919876543210", make_ctx())
    assert r.ok and r.data["region"] == "IN" and r.data["line_type"] == "mobile"
    assert not r.data["foreign"]
    assert "foreign" not in r.summary


async def test_foreign_number_is_called_out(make_ctx):
    r = await check_phone_number("+923001234567", make_ctx())
    assert r.data["foreign"] and r.data["country"] == "Pakistan"
    assert "do not call or message from foreign numbers" in r.summary


async def test_invalid_number(make_ctx):
    r = await check_phone_number("+915555555555", make_ctx())
    assert r.ok and not r.data["valid"]
    assert "not a valid" in r.summary


async def test_unparseable_number(make_ctx):
    r = await check_phone_number("call me", make_ctx())
    assert not r.ok


async def test_reports_count_only_above_threshold(make_ctx):
    ctx = make_ctx()
    ctx.reports = FakeReports({("phone", "+919876543210"): (2, "fake_kyc")})
    r = await check_phone_number("9876543210", ctx)
    assert r.data["reporters"] == 2 and not r.data["reported"]
    assert "too few reports" in r.summary

    ctx.reports = FakeReports({("phone", "+919876543210"): (5, "fake_kyc")})
    r = await check_phone_number("9876543210", ctx)
    assert r.data["reported"]
    assert "Reported as a scam by 5 Kavach users as fake kyc" in r.summary


async def test_report_lookup_failure_does_not_fail_the_check(make_ctx):
    ctx = make_ctx()
    ctx.reports = FakeReports(fail=True)
    r = await check_phone_number("+919876543210", ctx)
    assert r.ok and r.data["reports_error"]


# --- UPI ---


async def test_upi_known_provider(make_ctx):
    r = await check_upi_handle("Rahul.k@okicici", make_ctx())
    assert r.data["provider"] == "Google Pay" and r.data["bait_words"] == []
    assert r.summary == "rahul.k@okicici is a UPI ID on Google Pay."


async def test_upi_bait_words_and_unknown_handle(make_ctx):
    r = await check_upi_handle("rbi.cashback@xyzpay", make_ctx())
    assert r.data["provider"] is None
    assert r.data["bait_words"] == ["cashback", "rbi"]
    assert "not one Kavach recognises" in r.summary and "never ask you to pay" in r.summary


async def test_upi_invalid(make_ctx):
    r = await check_upi_handle("user@gmail.com", make_ctx())
    assert r.data == {"valid": False}


async def test_upi_reports(make_ctx):
    ctx = make_ctx()
    ctx.reports = FakeReports({("upi", "rohanhelp@ybl"): (4, None)})
    r = await check_upi_handle("rohanhelp@ybl", ctx)
    assert r.data["reported"] and "Reported as a scam by 4 Kavach users" in r.summary


# --- link reputation ---


def sb_handler(matches):
    def handler(req):
        assert req.url.host == "safebrowsing.googleapis.com"
        assert req.url.params["key"] == "sb-key"
        body = json.loads(req.content)
        assert body["threatInfo"]["threatEntries"] == [{"url": "http://evil.in/x"}]
        return httpx.Response(200, json={"matches": matches} if matches else {})

    return handler


async def test_safe_browsing_match(make_ctx):
    ctx = make_ctx(sb_handler([{"threatType": "SOCIAL_ENGINEERING"}]))
    ctx.url_checkers = [SafeBrowsing("sb-key")]
    r = await check_url_reputation("evil.in/x", ctx)
    assert r.ok and r.data["flagged"]
    assert "listed by Google Safe Browsing (social engineering)" in r.summary


async def test_clean_result_is_not_called_safe(make_ctx):
    ctx = make_ctx(sb_handler([]))
    ctx.url_checkers = [SafeBrowsing("sb-key")]
    r = await check_url_reputation("http://evil.in/x", ctx)
    assert not r.data["flagged"]
    assert "does not mean it is safe" in r.summary


async def test_virustotal_lookup_only_never_submits(make_ctx):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"data": {"attributes": {"last_analysis_stats": {
            "malicious": 3, "suspicious": 1, "harmless": 60, "undetected": 10}}}})  # fmt: skip

    ctx = make_ctx(handler)
    ctx.url_checkers = [VirusTotal("vt-key")]
    r = await check_url_reputation("http://evil.in/x", ctx)
    [req] = seen
    assert req.method == "GET" and req.headers["x-apikey"] == "vt-key"
    url_id = base64.urlsafe_b64encode(b"http://evil.in/x").decode().rstrip("=")
    assert req.url.path == f"/api/v3/urls/{url_id}"
    assert r.data["flagged"] and "4 of 74 security vendors" in r.summary


async def test_virustotal_single_vendor_is_not_enough(make_ctx):
    stats = {"malicious": 1, "suspicious": 0, "harmless": 70}
    ctx = make_ctx(lambda req: httpx.Response(
        200, json={"data": {"attributes": {"last_analysis_stats": stats}}}))  # fmt: skip
    ctx.url_checkers = [VirusTotal("k")]
    r = await check_url_reputation("http://x.in", ctx)
    assert not r.data["flagged"]


async def test_virustotal_unknown_url(make_ctx):
    ctx = make_ctx(lambda req: httpx.Response(404))
    ctx.url_checkers = [VirusTotal("k")]
    r = await check_url_reputation("http://x.in", ctx)
    assert r.ok and not r.data["flagged"]
    assert r.data["providers"][0]["found"] is False


async def test_urlhaus(make_ctx):
    def handler(req):
        assert req.headers["auth-key"] == "uh-key"
        return httpx.Response(200, json={"query_status": "ok", "threat": "malware_download",
                                         "url_status": "online"})  # fmt: skip

    ctx = make_ctx(handler)
    ctx.url_checkers = [URLhaus("uh-key")]
    r = await check_url_reputation("http://x.in/a.apk", ctx)
    assert "listed by URLhaus (malware download, online)" in r.summary


async def test_results_are_cached(make_ctx):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(200, json={})

    ctx = make_ctx(handler)
    ctx.url_checkers = [SafeBrowsing("k")]
    await check_url_reputation("http://x.in", ctx)
    await check_url_reputation("http://x.in", ctx)
    assert len(calls) == 1


async def test_failed_provider_is_reported_and_others_still_count(make_ctx):
    def handler(req):
        if "virustotal" in req.url.host:
            return httpx.Response(500)
        return httpx.Response(200, json={"matches": [{"threatType": "MALWARE"}]})

    ctx = make_ctx(handler)
    ctx.url_checkers = [SafeBrowsing("k"), VirusTotal("k")]
    r = await check_url_reputation("http://x.in", ctx)
    assert r.ok and r.data["flagged"]
    assert "Could not reach: VirusTotal" in r.summary


async def test_reports_only_mode_looks_up_the_domain(make_ctx):
    ctx = make_ctx()
    ctx.reports = FakeReports({("url", "sbi-kyc.in"): (3, "fake_kyc")})
    r = await check_url_reputation("https://login.sbi-kyc.in/x", ctx)
    assert r.ok and r.data["flagged"]
    assert "Its website sbi-kyc.in: reported as a scam by 3" in r.summary


async def test_nothing_available_is_a_failed_check(make_ctx):
    r = await check_url_reputation("http://x.in", make_ctx())
    assert not r.ok


# --- planning ---


def test_plan_adds_reputation_upi_and_phone_checks():
    inp = normalise_text(
        "Pay to refund.desk@ybl, call +92 300 1234567, visit sbi-kyc.in/x or sbi.co.in or bit.ly/a"
    )
    plan = plan_checks_for(inp, url_reputation=True)
    assert ("check_url_reputation", "sbi-kyc.in/x") in plan
    assert not any(t == "check_url_reputation" and "sbi.co.in" in a for t, a in plan)  # official
    assert not any(t == "check_url_reputation" and "bit.ly" in a for t, a in plan)  # expanded
    assert ("check_upi_handle", "refund.desk@ybl") in plan
    assert ("check_phone_number", "+923001234567") in plan
    assert not any(t == "check_url_reputation" for t, _ in plan_checks_for(inp))


def test_expanded_link_gets_a_reputation_check():
    r = ToolResult(tool="expand_short_url", input="bit.ly/a", ok=True, summary="",
                   data={"redirected": True, "final_domain": "sbi-kyc.in",
                         "final_url": "https://sbi-kyc.in/login"})  # fmt: skip
    assert ("check_url_reputation", "https://sbi-kyc.in/login") in follow_ups(r, True)
    assert all(t != "check_url_reputation" for t, _ in follow_ups(r, False))


# --- rate limiter ---


class FakePipeline:
    def __init__(self, store, fail=False):
        self.store, self.fail, self.ops = store, fail, []

    def incr(self, key):
        self.ops.append(("incr", key))

    def expire(self, key, ttl, nx=False):
        self.ops.append(("expire", key))

    async def execute(self):
        if self.fail:
            raise ConnectionError("redis down")
        out = []
        for op, key in self.ops:
            if op == "incr":
                self.store[key] = self.store.get(key, 0) + 1
                out.append(self.store[key])
            else:
                out.append(True)
        return out


class FakeRedis:
    def __init__(self, fail=False):
        self.store, self.fail = {}, fail

    def pipeline(self):
        return FakePipeline(self.store, self.fail)


async def test_rate_limiter_blocks_after_limit():
    rl = RateLimiter(FakeRedis())
    limits = [Limit(2, 3600)]
    assert await rl.hit("r", "1.2.3.4", limits) is None
    assert await rl.hit("r", "1.2.3.4", limits) is None
    wait = await rl.hit("r", "1.2.3.4", limits)
    assert wait is not None and 0 < wait <= 3600
    assert await rl.hit("r", "5.6.7.8", limits) is None  # per subject


async def test_rate_limiter_fails_closed():
    with pytest.raises(RateLimitUnavailable):
        await RateLimiter(FakeRedis(fail=True)).hit("r", "x", [Limit(1, 60)])


# --- /reports ---


class FakeStore:
    def __init__(self):
        self.added = []

    async def add(self, kind, value, scam_type, ip):
        new = (kind, value, ip) not in {(k, v, i) for k, v, _, i in self.added}
        self.added.append((kind, value, scam_type, ip))
        return new


@pytest.fixture
async def api():
    store, limiter = FakeStore(), RateLimiter(FakeRedis())
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_limiter] = lambda: limiter
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c, store
    app.dependency_overrides.clear()


async def test_report_is_normalised_and_deduplicated(api):
    client, store = api
    body = {"kind": "phone", "value": "098765 43210", "scam_type": "fake_kyc"}
    r1 = await client.post("/reports", json=body)
    assert r1.status_code == 201
    assert r1.json() == {"status": "recorded", "kind": "phone", "value": "+919876543210"}
    r2 = await client.post("/reports", json={**body, "value": "+91 98765 43210"})
    assert r2.status_code == 200 and r2.json()["status"] == "already_reported"


@pytest.mark.parametrize(
    "body,detail",
    [
        ({"kind": "phone", "value": "hello"}, "valid phone number"),
        ({"kind": "upi", "value": "me@gmail.com"}, "valid UPI ID"),
        ({"kind": "url", "value": "https://www.onlinesbi.sbi/login"}, "official website"),
        ({"kind": "upi", "value": "a.b@ybl", "scam_type": "made_up"}, "Unknown scam type"),
    ],
)
async def test_report_validation(api, body, detail):
    client, _ = api
    r = await client.post("/reports", json=body)
    assert r.status_code == 422 and detail in r.json()["detail"]


async def test_reports_are_rate_limited(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(get_settings(), "reports_per_hour", 2)
    for i in range(2):
        r = await client.post("/reports", json={"kind": "upi", "value": f"s{i}@ybl"})
        assert r.status_code == 201
    r = await client.post("/reports", json={"kind": "upi", "value": "s9@ybl"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


async def test_forwarded_for_is_ignored_unless_trusted(api):
    client, store = api
    await client.post(
        "/reports", json={"kind": "upi", "value": "x1@ybl"}, headers={"X-Forwarded-For": "9.9.9.9"}
    )
    assert store.added[-1][3] != "9.9.9.9"


async def test_reports_unavailable_when_redis_is_down(api):
    client, _ = api
    app.dependency_overrides[get_limiter] = lambda: RateLimiter(FakeRedis(fail=True))
    r = await client.post("/reports", json={"kind": "upi", "value": "x1@ybl"})
    assert r.status_code == 503
