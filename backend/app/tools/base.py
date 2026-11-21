import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import tldextract
from pydantic import BaseModel, Field

from app.core.cache import Cache
from app.core.llm import LLMClient

# Offline: uses the public-suffix snapshot bundled with tldextract, never downloads at runtime.
_extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


class ToolResult(BaseModel):
    tool: str
    input: str
    ok: bool
    summary: str = Field(description="One-line human-readable finding, used as evidence")
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


Resolver = Callable[[str], Awaitable[list[str]]]


async def resolve_host(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return addr.is_global and not addr.is_multicast


@dataclass
class ToolContext:
    http: httpx.AsyncClient
    cache: Cache
    llm: LLMClient
    cache_ttl: int = 24 * 60 * 60
    resolver: Resolver = resolve_host
    # Community reports (Postgres). None: report lookups are skipped.
    reports: Any = None
    # Link-reputation providers that have API keys (see tools/url_reputation.py).
    url_checkers: list[Any] = field(default_factory=list)
    # A value counts as "reported" once this many different people reported it.
    report_min_reporters: int = 3


def registrable_domain(host: str) -> str | None:
    """`login.sbi-kyc.in` -> `sbi-kyc.in`. None if it isn't a real domain (e.g. `e.g`)."""
    host = host.strip().strip(".").lower()
    ext = _extract(host)
    if not ext.suffix or not ext.domain:
        return None
    return ext.top_domain_under_public_suffix


def split_domain(host: str) -> tuple[str, str, str]:
    """Returns (subdomain, domain label, public suffix)."""
    ext = _extract(host.strip().strip(".").lower())
    return ext.subdomain, ext.domain, ext.suffix
