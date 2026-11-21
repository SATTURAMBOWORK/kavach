"""check_url_reputation: is this link on a known blocklist, or reported by Kavach users?

Providers (each used only if its free API key is set):
- Google Safe Browsing (phishing, malware)
- VirusTotal (70+ security vendors; free tier: 4 lookups/min, 500/day)
- URLhaus by abuse.ch (malware distribution)

Lookups only: nothing is ever submitted for scanning (on VirusTotal that would make the link,
which may contain a victim's details, public). Results are cached for 24 h.

A clean result is weak evidence: new scam sites are often not on any list yet.
"""

import asyncio
import base64
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.identifiers import normalise_url_domain
from app.tools.base import ToolContext, ToolResult
from app.tools.community import report_finding

logger = logging.getLogger(__name__)

NAME = "check_url_reputation"


@dataclass
class Finding:
    provider: str
    flagged: bool
    found: bool  # the provider had a record of this URL (flagged or not)
    detail: str


class UrlChecker(Protocol):
    name: str

    async def check(self, url: str, http: httpx.AsyncClient) -> Finding: ...


def full_url(url: str) -> str:
    return url if "://" in url else "http://" + url


class SafeBrowsing:
    name = "Google Safe Browsing"
    URL = "https://safebrowsing.googleapis.com/v4/threatMatches:find"
    THREATS = ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE",
               "POTENTIALLY_HARMFUL_APPLICATION"]  # fmt: skip

    def __init__(self, api_key: str) -> None:
        self._key = api_key

    async def check(self, url: str, http: httpx.AsyncClient) -> Finding:
        body = {
            "client": {"clientId": "kavach", "clientVersion": "0.1"},
            "threatInfo": {
                "threatTypes": self.THREATS,
                "platformTypes": ["ANY_PLATFORM"],
                "threatEntryTypes": ["URL"],
                "threatEntries": [{"url": url}],
            },
        }
        resp = await http.post(self.URL, params={"key": self._key}, json=body)
        resp.raise_for_status()
        threats = sorted({m["threatType"] for m in resp.json().get("matches", [])})
        if threats:
            kinds = ", ".join(t.replace("_", " ").lower() for t in threats)
            return Finding(self.name, True, True, f"listed by {self.name} ({kinds})")
        return Finding(self.name, False, False, f"not listed by {self.name}")


class VirusTotal:
    name = "VirusTotal"
    URL = "https://www.virustotal.com/api/v3/urls/{id}"

    def __init__(self, api_key: str, min_detections: int = 2) -> None:
        self._key = api_key
        self._min = min_detections  # one vendor alone is often a false positive

    async def check(self, url: str, http: httpx.AsyncClient) -> Finding:
        url_id = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        resp = await http.get(self.URL.format(id=url_id), headers={"x-apikey": self._key})
        if resp.status_code == 404:
            return Finding(self.name, False, False, f"no {self.name} record")
        resp.raise_for_status()
        stats = resp.json()["data"]["attributes"].get("last_analysis_stats", {})
        bad = stats.get("malicious", 0) + stats.get("suspicious", 0)
        total = sum(stats.values())
        flagged = bad >= self._min
        detail = f"{bad} of {total} security vendors on {self.name} flag it"
        return Finding(self.name, flagged, True, detail)


class URLhaus:
    name = "URLhaus"
    URL = "https://urlhaus-api.abuse.ch/v1/url/"

    def __init__(self, auth_key: str) -> None:
        self._key = auth_key

    async def check(self, url: str, http: httpx.AsyncClient) -> Finding:
        resp = await http.post(self.URL, data={"url": url}, headers={"Auth-Key": self._key})
        resp.raise_for_status()
        data = resp.json()
        if data.get("query_status") != "ok":
            return Finding(self.name, False, False, f"not listed by {self.name}")
        threat = (data.get("threat") or "malware").replace("_", " ")
        status = data.get("url_status") or "unknown"
        return Finding(self.name, True, True, f"listed by {self.name} ({threat}, {status})")


async def _cached_check(checker, url: str, ctx: ToolContext, limit_s: float) -> Finding | None:
    key = f"urlrep:{checker.name}:{url}"
    cached = await ctx.cache.get(key)
    if cached is not None:
        return Finding(**cached)
    try:
        async with asyncio.timeout(limit_s):
            finding = await checker.check(url, ctx.http)
    except Exception as exc:
        logger.warning("url reputation lookup failed",
                       extra={"provider": checker.name, "error": repr(exc)})  # fmt: skip
        return None
    await ctx.cache.set(key, finding.__dict__, ctx.cache_ttl)
    return finding


async def check_url_reputation(url: str, ctx: ToolContext, limit_s: float = 6.0) -> ToolResult:
    target = full_url(url.strip())
    domain = normalise_url_domain(target)
    results = await asyncio.gather(
        *(_cached_check(c, target, ctx, limit_s) for c in ctx.url_checkers)
    )
    findings = [f for f in results if f is not None]
    failed = [c.name for c, f in zip(ctx.url_checkers, results, strict=True) if f is None]

    report_note, report_data = await report_finding(ctx, "url", domain) if domain else ("", {})
    if not findings and not report_note:
        return ToolResult(
            tool=NAME, input=url, ok=False, summary="Could not check the link's reputation",
            error="all lookups failed" if failed else "no providers configured",
        )  # fmt: skip

    flagged = [f for f in findings if f.flagged]
    parts = []
    if flagged:
        parts.append("This link is " + "; ".join(f.detail for f in flagged) + ".")
    elif findings:
        names = ", ".join(f.provider for f in findings)
        parts.append(
            f"Not on known blocklists ({names}). New scam sites are often not listed yet, so "
            "this does not mean it is safe."
        )
    if report_note:
        parts.append(f"Its website {domain}: {report_note[0].lower()}{report_note[1:]}")
    if failed:
        parts.append(f"Could not reach: {', '.join(failed)}.")
    return ToolResult(
        tool=NAME,
        input=url,
        ok=True,
        summary=" ".join(parts),
        data={
            "url": target,
            "domain": domain,
            "flagged": bool(flagged) or bool(report_data.get("reported")),
            "providers": [f.__dict__ for f in findings],
            **report_data,
        },
    )
