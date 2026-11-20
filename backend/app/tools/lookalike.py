"""check_lookalike_domain: is this domain pretending to be a real bank, brand or government site?"""

import re

from app.tools.base import ToolResult, registrable_domain, split_domain
from app.tools.known_domains import BRANDS, GOVERNMENT_SUFFIXES, OFFICIAL, RESTRICTED_SUFFIXES

NAME = "check_lookalike_domain"

# Characters that look like ASCII letters. Applied after punycode decoding.
_HOMOGLYPHS = str.maketrans(
    {
        "а": "a",
        "е": "e",
        "о": "o",
        "р": "p",
        "с": "c",
        "х": "x",
        "у": "y",
        "і": "i",
        "ј": "j",
        "ѕ": "s",
        "ԁ": "d",
        "ɡ": "g",
        "ⅼ": "l",
        "ο": "o",
        "α": "a",
        "ν": "v",
        "0": "o",
        "1": "l",
        "3": "e",
        "5": "s",
    }
)
_MULTI_GLYPHS = (("rn", "m"), ("vv", "w"))

# Labels of every official domain, e.g. "hdfcbank", "onlinesbi", "incometax". Labels shorter than
# 6 letters are skipped for spelling checks: too many real words are one letter away from them
# (kotak/kodak, paytm/paytv).
_OFFICIAL_LABELS = {
    label: name for d, name in OFFICIAL.items() if len(label := split_domain(d)[1]) >= 6
}


def _decode(label: str) -> str:
    try:
        return label.encode("ascii").decode("idna")
    except (UnicodeError, ValueError):
        return label


def _skeleton(label: str) -> str:
    s = label.lower().translate(_HOMOGLYPHS)
    for a, b in _MULTI_GLYPHS:
        s = s.replace(a, b)
    return s.replace("-", "")


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _restricted_zone(host: str) -> str | None:
    for suffix, owner in RESTRICTED_SUFFIXES.items():
        if host == suffix or host.endswith("." + suffix):
            return owner
    return None


def _result(domain: str, summary: str, **data) -> ToolResult:
    return ToolResult(tool=NAME, input=domain, ok=True, summary=summary, data=data)


async def check_lookalike_domain(domain: str) -> ToolResult:
    host = domain.strip().strip(".").lower()
    registrable = registrable_domain(host)
    if registrable is None:
        return ToolResult(
            tool=NAME, input=domain, ok=False, summary="Not a valid domain", error="invalid_domain"
        )

    if brand := OFFICIAL.get(registrable):
        return _result(
            domain,
            f"{registrable} is an official domain of {brand}",
            registrable=registrable,
            is_official=True,
            brand=brand,
            suspicious=False,
            reasons=[],
        )

    if owner := _restricted_zone(host):
        return _result(
            domain,
            f"{host} is in a restricted zone that only {owner} can register",
            registrable=registrable,
            is_official=True,
            brand=None,
            suspicious=False,
            reasons=[],
        )

    _, label, suffix = split_domain(host)
    decoded = _decode(label)
    plain = decoded.lower().replace("-", "")
    skeleton = _skeleton(decoded)
    tokens = set(re.split(r"[^a-z]+", decoded.lower())) - {""}
    reasons: list[str] = []
    lookalike_of: str | None = None

    if decoded != label:
        reasons.append(f"uses non-English lookalike characters ({decoded!r})")

    for official_label, brand in _OFFICIAL_LABELS.items():
        dist = _edit_distance(skeleton, official_label)
        if dist == 0 and plain == official_label:
            reasons.append(f"uses the {brand} name with an unofficial ending (.{suffix})")
        elif dist == 0:
            reasons.append(f"swaps letters for lookalike characters to imitate {official_label}")
        elif dist <= (1 if len(official_label) < 8 else 2):
            reasons.append(f"is spelled almost like the real {brand} site ({official_label})")
        else:
            continue
        lookalike_of = brand
        break

    # Brand name inside an unofficial domain, e.g. "sbi-kyc-update.in", "hdfcbank-rewards.com".
    if lookalike_of is None:
        for b in BRANDS:
            kw = next(
                (k for k in b.keywords if (k in tokens if len(k) <= 4 else k in skeleton)), None
            )
            if kw:
                lookalike_of = b.name
                reasons.append(f'contains "{kw}" but is not an official {b.name} domain')
                break

    if "gov" in tokens and suffix not in GOVERNMENT_SUFFIXES:
        reasons.append('contains "gov" but is not a .gov.in government domain')

    if reasons:
        summary = f"{registrable} looks suspicious: " + "; ".join(reasons)
    else:
        summary = f"{registrable} does not imitate any known bank, brand or government domain"
    return _result(
        domain,
        summary,
        registrable=registrable,
        is_official=False,
        lookalike_of=lookalike_of,
        suspicious=bool(reasons),
        reasons=reasons,
    )


def is_trusted_domain(domain: str) -> bool:
    """Official brand domain or restricted zone (.gov.in, .bank.in)."""
    host = domain.strip().strip(".").lower()
    return registrable_domain(host) in OFFICIAL or _restricted_zone(host) is not None
