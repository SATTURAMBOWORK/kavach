"""expand_short_url: follow a short link's redirects to see where it really goes.

Safety rules: only the redirect headers are read (the page body is never downloaded or rendered),
every hop is checked so a link can't make us call internal/private addresses, and the number of
hops is capped.
"""

from urllib.parse import urljoin, urlsplit

import httpx

from app.tools.base import ToolContext, ToolResult, is_public_ip, registrable_domain

NAME = "expand_short_url"
MAX_HOPS = 5
_USER_AGENT = "Mozilla/5.0 (compatible; KavachLinkChecker/0.1)"


class UnsafeURL(Exception):
    pass


def _normalise(url: str) -> str:
    url = url.strip()
    return url if "://" in url else "http://" + url


async def _check_safe(url: str, ctx: ToolContext) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UnsafeURL(f"unsupported URL: {url}")
    if parts.port not in (None, 80, 443):
        raise UnsafeURL(f"non-standard port {parts.port}")
    ips = await ctx.resolver(parts.hostname)
    if not ips or not all(is_public_ip(ip) for ip in ips):
        raise UnsafeURL(f"{parts.hostname} does not resolve to a public address")


async def expand_short_url(url: str, ctx: ToolContext) -> ToolResult:
    start = _normalise(url)
    cache_key = f"expand:{start}"
    if cached := await ctx.cache.get(cache_key):
        return ToolResult.model_validate(cached)

    hops = [start]
    current = start
    try:
        for _ in range(MAX_HOPS):
            await _check_safe(current, ctx)
            request = ctx.http.build_request("GET", current, headers={"User-Agent": _USER_AGENT})
            resp = await ctx.http.send(request, stream=True, follow_redirects=False)
            await resp.aclose()  # headers only — never read the body
            location = resp.headers.get("location")
            if not (resp.is_redirect and location):
                break
            current = urljoin(current, location)
            hops.append(current)
        else:
            return ToolResult(
                tool=NAME,
                input=url,
                ok=True,
                summary=f"Link redirects more than {MAX_HOPS} times (gave up)",
                data={
                    "final_url": current,
                    "hops": hops,
                    "too_many_redirects": True,
                    "final_domain": urlsplit(current).hostname,
                },
            )
    except UnsafeURL as exc:
        return ToolResult(
            tool=NAME,
            input=url,
            ok=False,
            summary="Link points to an address Kavach will not contact",
            data={"hops": hops},
            error=str(exc),
        )
    except httpx.HTTPError as exc:
        return ToolResult(
            tool=NAME,
            input=url,
            ok=False,
            summary="Could not reach the link to follow its redirects",
            data={"hops": hops},
            error=repr(exc),
        )

    final_host = urlsplit(current).hostname or ""
    redirected = len(hops) > 1
    summary = (
        f"Link redirects to {current} (domain {registrable_domain(final_host) or final_host})"
        if redirected
        else f"Link does not redirect (stays on {final_host})"
    )
    result = ToolResult(
        tool=NAME,
        input=url,
        ok=True,
        summary=summary,
        data={
            "final_url": current,
            "final_domain": final_host,
            "hops": hops,
            "redirected": redirected,
        },
    )
    await ctx.cache.set(cache_key, result.model_dump(), ctx.cache_ttl)
    return result
