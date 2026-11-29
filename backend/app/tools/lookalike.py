"""check_lookalike_domain: is this domain pretending to be a real bank, brand or government site?"""

import re
import unicodedata

from app.tools.base import ToolResult, registrable_domain, split_domain
from app.tools.known_domains import (
    BRANDS,
    COUNTRY_SITES,
    GOVERNMENT_SUFFIXES,
    OFFICIAL,
    RELATED_DOMAINS,
    RESTRICTED_SUFFIXES,
    UNRELATED_NAMES,
)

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
        "ə": "e",
        "ŋ": "n",
        "ı": "i",
        "0": "o",
        "1": "l",
        "3": "e",
        "5": "s",
    }
)
# "LATIN LETTER SMALL CAPITAL U", "LATIN SMALL LETTER R WITH FISHHOOK": which letter it is based on.
_LATIN_NAME = re.compile(
    r"LATIN (?:SMALL |CAPITAL )?LETTER (?:SMALL CAPITAL )?([A-Z])(?: WITH .+)?"
)
_MULTI_GLYPHS = (("rn", "m"), ("vv", "w"), ("uv", "w"), ("cl", "d"))

# Labels of every official domain, e.g. "hdfcbank", "onlinesbi", "incometax". Labels shorter than
# 6 letters are skipped for spelling checks: too many real words are one letter away from them
# (kotak/kodak, paytm/paytv).
_ALL_LABELS = {split_domain(d)[1]: name for d, name in OFFICIAL.items()}
_OFFICIAL_LABELS = {label: name for label, name in _ALL_LABELS.items() if len(label) >= 6}
# Latin letters together with Cyrillic or Greek ones, e.g. "hdfcb\u0430nk". A name written
# entirely in Hindi, Russian, Thai... is normal.
_CYRILLIC_OR_GREEK = re.compile("[\u0370-\u03ff\u0400-\u052f]")


def _decode(label: str) -> str:
    try:
        return label.encode("ascii").decode("idna")
    except (UnicodeError, ValueError):
        return label


def _plain_letter(ch: str) -> str:
    """The plain letter a Latin letter variant (accented, small capital...) is based on."""
    if ch.isascii():
        return ch
    m = _LATIN_NAME.fullmatch(unicodedata.name(ch, ""))
    return m.group(1).lower() if m else ch


def _skeleton(label: str) -> str:
    s = "".join(_plain_letter(ch) for ch in label.lower()).translate(_HOMOGLYPHS)
    for a, b in _MULTI_GLYPHS:
        s = s.replace(a, b)
    return s.replace("-", "")


def _edit_distance(a: str, b: str) -> int:
    """Letters added, removed or changed; swapping two neighbours counts as one change."""
    before: list[int] = []
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            d = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                d = min(d, before[j - 2] + 1)
            cur.append(d)
        before, prev = prev, cur
    return prev[-1]


def _max_typos(official_label: str, idn: bool) -> int:
    """Two changes only for long names: citibank is two from icicibank, fabindia from pnbindia.
    Short names are compared only for internationalised domains (`idn`), where an ordinary word
    can't be one letter away by chance."""
    if len(official_label) >= 10:
        return 2
    return 0 if idn and len(official_label) < 4 else 1


def _restricted_zone(host: str) -> str | None:
    for suffix, owner in RESTRICTED_SUFFIXES.items():
        if host == suffix or host.endswith("." + suffix):
            return owner
    return None


def related_brand(domain: str) -> str | None:
    """The brand whose group runs this site, if it's a known one. It isn't an imitation, but it
    isn't trusted either: the other checks still run."""
    host = domain.strip().strip(".").lower()
    registrable = registrable_domain(host)
    if brand := RELATED_DOMAINS.get(registrable or ""):
        return brand
    _, label, suffix = split_domain(host)
    return COUNTRY_SITES.get(label) if len(suffix.rsplit(".", 1)[-1]) == 2 else None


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
    other_government = suffix.split(".")[0] == "gov"  # another country's, e.g. x.gov.bd
    if (brand := related_brand(host)) or other_government or label in UNRELATED_NAMES:
        if brand:
            summary = f"{registrable} is run by the same group as {brand}, not an imitation"
        else:
            summary = f"{registrable} does not imitate any known bank, brand or government domain"
        return _result(
            domain,
            summary,
            registrable=registrable,
            is_official=False,
            related_to=brand,
            lookalike_of=None,
            suspicious=False,
            reasons=[],
        )

    decoded = _decode(label)
    idn = decoded != label
    plain = decoded.lower().replace("-", "")
    skeleton = _skeleton(decoded)
    tokens = set(re.split(r"[^a-z]+", decoded.lower())) - {""}
    reasons: list[str] = []
    lookalike_of: str | None = None

    if idn and re.search("[a-z]", decoded.lower()) and _CYRILLIC_OR_GREEK.search(decoded):
        reasons.append(f"mixes in foreign lookalike characters ({decoded!r})")

    for official_label, brand in (_ALL_LABELS if idn else _OFFICIAL_LABELS).items():
        dist = _edit_distance(skeleton, official_label)
        if dist == 0 and plain == official_label:
            reasons.append(f"uses the {brand} name with an unofficial ending (.{suffix})")
        elif dist == 0:
            reasons.append(f"swaps letters for lookalike characters to imitate {official_label}")
        elif dist <= _max_typos(official_label, idn):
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
            ) or next((p for p in b.prefixes if skeleton.startswith(p)), None)
            if kw:
                lookalike_of = b.name
                reasons.append(f'contains "{kw}" but is not an official {b.name} domain')
                break

    # "gov" on its own under a country ending (gov.kr) is that country's government.
    foreign_gov = label == "gov" and len(suffix) == 2
    if "gov" in tokens and suffix not in GOVERNMENT_SUFFIXES and not foreign_gov:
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
    """Official brand domain or restricted zone (.gov.in, .bank.in, .sbi)."""
    host = domain.strip().strip(".").lower()
    return registrable_domain(host) in OFFICIAL or _restricted_zone(host) is not None
