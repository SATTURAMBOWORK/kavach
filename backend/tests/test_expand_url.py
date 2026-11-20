import httpx

from app.tools.expand_url import MAX_HOPS, expand_short_url
from tests.conftest import public_resolver


async def test_follows_redirect_without_reading_body(make_ctx):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "bit.ly":
            return httpx.Response(301, headers={"Location": "https://sbi-kyc.in/login"})
        return httpx.Response(200, text="<html>phishing page</html>")

    r = await expand_short_url("bit.ly/abc", make_ctx(handler))
    assert r.ok
    assert r.data["final_url"] == "https://sbi-kyc.in/login"
    assert r.data["final_domain"] == "sbi-kyc.in"
    assert r.data["hops"] == ["http://bit.ly/abc", "https://sbi-kyc.in/login"]
    assert "phishing page" not in r.model_dump_json()


async def test_no_redirect(make_ctx):
    r = await expand_short_url("https://example.com", make_ctx(lambda req: httpx.Response(200)))
    assert r.ok and r.data["redirected"] is False


async def test_refuses_private_addresses(make_ctx):
    ctx = make_ctx(resolver=public_resolver({"bit.ly": "127.0.0.1"}))
    r = await expand_short_url("http://bit.ly/x", ctx)
    assert r.ok is False
    assert "public address" in r.error


async def test_refuses_redirect_to_cloud_metadata_ip(make_ctx):
    def handler(req):
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"})

    ctx = make_ctx(handler, resolver=public_resolver({"169.254.169.254": "169.254.169.254"}))
    r = await expand_short_url("http://bit.ly/x", ctx)
    assert r.ok is False


async def test_refuses_non_web_schemes_and_ports(make_ctx):
    r = await expand_short_url("ftp://bit.ly/x", make_ctx())
    assert r.ok is False
    r = await expand_short_url("http://bit.ly:6379/x", make_ctx())
    assert r.ok is False


async def test_gives_up_after_max_hops(make_ctx):
    counter = iter(range(100))

    def handler(req):
        return httpx.Response(302, headers={"Location": f"https://loop.example/{next(counter)}"})

    r = await expand_short_url("https://bit.ly/loop", make_ctx(handler))
    assert r.data["too_many_redirects"] is True
    assert len(r.data["hops"]) == MAX_HOPS + 1


async def test_network_error_is_reported(make_ctx):
    def handler(req):
        raise httpx.ConnectError("boom")

    r = await expand_short_url("https://bit.ly/x", make_ctx(handler))
    assert r.ok is False
