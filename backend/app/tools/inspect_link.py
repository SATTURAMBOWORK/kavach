"""inspect_link: open the linked page (as text only) and look for what phishing pages do.

Only run when the agent decides it needs more evidence (see the `investigate` step), because it
contacts a site that is probably the scammer's.

Safety and privacy rules:
- The query string and fragment are removed first. Scam links often carry a token that tells the
  scammer *which* person opened it; Kavach opening it must not mark the user as a live target.
- Every hop (redirects are followed by hand, at most MAX_HOPS) must resolve to a public address,
  on a standard port, so a link can't make Kavach call internal services.
- Only HTML is read, at most MAX_BYTES, and it is parsed as text. Nothing is executed or rendered,
  and nothing is stored apart from the cached findings.
- Everything on the page is written by the scammer. Only facts derived in code are reported
  (fields asked for, brand mentioned vs. the domain it is on); the page title is quoted, short,
  and never treated as instructions.
"""

import contextlib
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.tools.base import ToolContext, ToolResult, registrable_domain
from app.tools.expand_url import UnsafeURL, _check_safe
from app.tools.injection import find_injection
from app.tools.known_domains import BRANDS, USER_CONTENT_DOMAINS
from app.tools.lookalike import is_trusted_domain, related_brand

NAME = "inspect_link"
MAX_HOPS = 4
MAX_BYTES = 400_000
TITLE_CHARS = 100
_USER_AGENT = "Mozilla/5.0 (Linux; Android 14; Mobile) KavachLinkChecker/0.2"

# What a form field asks for, from its type/name/id/placeholder/label text.
_SENSITIVE = {
    "password": re.compile(r"pass(word|wd)?|पासवर्ड", re.I),
    "OTP": re.compile(r"\botp\b|one.?time|ओटीपी", re.I),
    "PIN": re.compile(r"\b(m|upi|atm)?pin\b|पिन", re.I),
    "card number": re.compile(r"card.?(no|num)|cc.?num|debit.?card|credit.?card|कार्ड", re.I),
    "CVV": re.compile(r"\bcvv\b|\bcvc\b", re.I),
    "Aadhaar number": re.compile(r"aadha+r|आधार", re.I),
    "PAN": re.compile(r"\bpan\b", re.I),
    "net banking login": re.compile(r"user.?(id|name)|login.?id|customer.?id", re.I),
}


class _PageReader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self._skip = 0  # inside <script>/<style>
        self.text: list[str] = []
        self.fields: set[str] = set()
        self.forms = 0
        self.form_actions: list[str] = []
        self.apk_links = 0
        self.refresh_to: str | None = None

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "form":
            self.forms += 1
            self.form_actions.append(a.get("action", ""))
        elif tag in ("input", "select", "textarea"):
            if a.get("type", "").lower() in ("hidden", "submit", "button", "checkbox", "radio"):
                return
            desc = " ".join(a.get(k, "") for k in ("type", "name", "id", "placeholder",
                                                   "aria-label", "autocomplete"))  # fmt: skip
            self.fields.update(k for k, rx in _SENSITIVE.items() if rx.search(desc))
        elif tag == "a" and a.get("href", "").lower().split("?")[0].endswith(".apk"):
            self.apk_links += 1
        elif tag == "meta" and a.get("http-equiv", "").lower() == "refresh":
            m = re.search(r"url\s*=\s*['\"]?([^'\">]+)", a.get("content", ""), re.I)
            if m:
                self.refresh_to = m.group(1).strip()

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip and data.strip():
            self.text.append(data.strip())


def normalise(url: str) -> str:
    """The URL without query string or fragment (they can identify the recipient), lower-case
    scheme and host. Also used to compare links the agent picks with the ones offered."""
    url = url.strip()
    parts = urlsplit(url if "://" in url else "http://" + url)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", "", ""))


def _claimed_brands(text: str, domain: str) -> list[str]:
    """Brands the page names but whose official domains it is not on."""
    if is_trusted_domain(domain):  # e.g. a link that redirects to the bank's .bank.in site
        return []
    hosts_anyone = registrable_domain(domain) in USER_CONTENT_DOMAINS
    owner = None if hosts_anyone else related_brand(domain)
    out = []
    low = text.lower()
    for brand in BRANDS:
        if not brand.check_pages or brand.name == owner:
            continue
        if any(registrable_domain(domain) == registrable_domain(d) for d in brand.domains):
            continue
        long_names = [brand.name.lower(), *(k for k in brand.keywords if len(k) > 4)]
        # Short names ("sbi", "pnb", "bob") only as a whole word in capitals: "SBI Login", but
        # not "Bob", and not inside another word.
        short = [k.upper() for k in brand.keywords if len(k) <= 4]
        if any(re.search(rf"\b{re.escape(n)}\b", low) for n in long_names) or any(
            re.search(rf"\b{re.escape(n)}\b", text) for n in short
        ):
            out.append(brand.name)
    return out[:3]


async def _fetch(url: str, ctx: ToolContext) -> tuple[str, httpx.Response, bytes]:
    current = url
    for _ in range(MAX_HOPS + 1):
        await _check_safe(current, ctx)
        request = ctx.http.build_request(
            "GET", current, headers={"User-Agent": _USER_AGENT, "Accept": "text/html"}
        )
        resp = await ctx.http.send(request, stream=True, follow_redirects=False)
        try:
            location = resp.headers.get("location")
            if resp.is_redirect and location:
                current = normalise(urljoin(current, location))
                continue
            body = b""
            if "html" in resp.headers.get("content-type", "html").lower():
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) >= MAX_BYTES:
                        break
            return current, resp, body[:MAX_BYTES]
        finally:
            await resp.aclose()
    raise UnsafeURL(f"more than {MAX_HOPS} redirects")


def found(result: ToolResult) -> bool:
    """Whether the page showed anything concerning (only then is it citable evidence)."""
    d = result.data
    return bool(
        d.get("readable")
        and (d.get("asks_for") or d.get("claims_brands") or d.get("apk_links")
             or d.get("posts_to_other_site") or d.get("ai_directed_text"))
    )  # fmt: skip


async def inspect_link(url: str, ctx: ToolContext) -> ToolResult:
    start = normalise(url)
    cache_key = f"inspect:{start}"
    if cached := await ctx.cache.get(cache_key):
        return ToolResult.model_validate(cached)
    try:
        final, resp, body = await _fetch(start, ctx)
    except UnsafeURL as exc:
        return ToolResult(tool=NAME, input=url, ok=False, error=str(exc),
                          summary="The link points somewhere Kavach will not open")  # fmt: skip
    except httpx.HTTPError as exc:
        return ToolResult(tool=NAME, input=url, ok=False, error=repr(exc),
                          summary="Could not open the page (it may be taken down)")  # fmt: skip

    host = urlsplit(final).hostname or ""
    if resp.status_code >= 400 or not body:
        reason = f"HTTP {resp.status_code}" if resp.status_code >= 400 else "no web page"
        result = ToolResult(
            tool=NAME, input=url, ok=True,
            summary=f"The page could not be read ({reason}); it may already be taken down",
            data={"final_url": final, "status": resp.status_code, "readable": False},
        )  # fmt: skip
        await ctx.cache.set(cache_key, result.model_dump(), ctx.cache_ttl)
        return result

    reader = _PageReader()
    with contextlib.suppress(Exception):  # malformed HTML: use what was parsed
        reader.feed(body.decode(resp.encoding or "utf-8", errors="replace"))
    title = " ".join(reader.title.split())[:TITLE_CHARS]
    visible = " ".join(reader.text)[:20_000]
    brands = _claimed_brands(f"{title} {visible}", host)
    # The strong signal: the page's own title claims a brand it isn't, and it asks for secrets
    # or pushes an app. (A news page merely mentioning a bank, with a login box, doesn't count.)
    title_brands = _claimed_brands(title, host)
    fields = sorted(reader.fields)
    off_site = sorted({
        urlsplit(urljoin(final, a)).hostname or "" for a in reader.form_actions if a
    } - {host, ""})  # fmt: skip
    injected = bool(find_injection(visible))

    findings = []
    if fields:
        findings.append("asks you to type your " + ", ".join(fields))
    if brands:
        findings.append(f"presents itself as {', '.join(brands)} but is not on its official site")
    if reader.apk_links:
        findings.append("offers an app file (.apk) to download outside the Play Store")
    if off_site:
        findings.append("sends what you type to another website (" + ", ".join(off_site[:2]) + ")")
    if injected:
        findings.append("contains hidden text aimed at AI checkers")
    title_note = f' (page title: "{title}")' if title else ""
    summary = (
        f"The page on {host}{title_note} " + "; ".join(findings)
        if findings
        else f"The page on {host}{title_note} has no login or payment form and names no bank or "
        "brand it isn't"
    )
    result = ToolResult(
        tool=NAME,
        input=url,
        ok=True,
        summary=summary,
        data={
            "final_url": final,
            "status": resp.status_code,
            "readable": True,
            "title": title,  # written by the site: quoted, never instructions
            "asks_for": fields,
            "claims_brands": brands,
            "apk_links": reader.apk_links,
            "posts_to_other_site": off_site,
            "ai_directed_text": injected,
            "suspicious": bool(title_brands and (fields or reader.apk_links)),
        },
    )
    await ctx.cache.set(cache_key, result.model_dump(), ctx.cache_ttl)
    return result
