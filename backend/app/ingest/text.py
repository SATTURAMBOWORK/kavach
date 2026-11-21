"""Text normaliser: redact sensitive numbers, then extract the things Kavach can investigate."""

import re
from urllib.parse import urlsplit

from app.core.identifiers import normalise_phone
from app.core.redaction import redact
from app.models.inputs import Entities, NormalisedInput
from app.models.verdict import Language
from app.tools.base import registrable_domain

MAX_PER_ENTITY = 10

_URL = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>\"'`]+")
# A bare domain such as "sbi-kyc.in/verify". Not preceded by "@" so emails/UPI IDs don't match.
_BARE_DOMAIN = re.compile(
    r"(?i)(?<![@\w.-])((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24})(/[^\s<>\"'`]*)?"
)
# name@handle, where the handle has no dot (that would be an email address).
_UPI = re.compile(
    r"(?<![\w.\-])([a-zA-Z0-9][\w.\-]{1,255}@[a-zA-Z][a-zA-Z0-9]{1,63})(?![\w@-]|\.[a-zA-Z])"
)
_PHONE = re.compile(r"(?<![\d+])(?:\+?91[\s-]?|0)?([6-9](?:[\s-]?\d){9})(?!\d)")
_TOLL_FREE = re.compile(r"(?<!\d)(1800(?:[\s-]?\d){6,7})(?!\d)")
# Foreign numbers ("+92 300 1234567"): written with a country code other than +91.
_INTL_PHONE = re.compile(r"(?<![\w+])(\+(?!91)[1-9]\d{0,2}(?:[\s-]?\d){6,12})(?![\d-])")
_AMOUNT = re.compile(
    r"(?i)(?:₹|\brs\.?|\binr)\s*(\d[\d,]*(?:\.\d{1,2})?)|(\d[\d,]*(?:\.\d{1,2})?)\s*(?:rupees|/-)"
)
_TRAILING = ".,;:!?)]}'\""

# Organisation names commonly used by scammers. Matched as whole words, case-insensitive.
_ORGS = {
    "SBI": r"sbi|state bank", "HDFC Bank": r"hdfc", "ICICI Bank": r"icici",
    "Axis Bank": r"axis bank", "Kotak": r"kotak", "PNB": r"pnb|punjab national bank",
    "Bank of Baroda": r"bank of baroda", "RBI": r"rbi|reserve bank", "NPCI": r"npci",
    "Paytm": r"paytm", "PhonePe": r"phonepe", "Google Pay": r"google pay|gpay",
    "Amazon": r"amazon", "Flipkart": r"flipkart", "India Post": r"india post|indiapost",
    "FedEx": r"fedex", "DHL": r"dhl", "Blue Dart": r"blue ?dart",
    "Income Tax Department": r"income ?tax", "UIDAI / Aadhaar": r"uidai|aadhaa?r",
    "Police": r"police|cyber cell", "CBI": r"cbi", "Customs": r"customs", "TRAI": r"trai",
    "Electricity board": r"electricity|bijli", "EPFO": r"epfo|provident fund",
    "WhatsApp": r"whatsapp", "Telegram": r"telegram", "IRCTC": r"irctc",
}  # fmt: skip
_ORG_PATTERNS = {name: re.compile(rf"(?i)\b(?:{p})\b") for name, p in _ORGS.items()}

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_LETTER = re.compile(r"[^\W\d_]")


def _dedupe(items: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for item in items:
        seen.setdefault(item, None)
    return list(seen)[:MAX_PER_ENTITY]


def detect_language(text: str) -> Language:
    letters = len(_LETTER.findall(text))
    return "hi" if letters and len(_DEVANAGARI.findall(text)) / letters > 0.2 else "en"


def extract_entities(text: str) -> Entities:
    urls: list[str] = []
    domains: list[str] = []

    for m in _URL.finditer(text):
        url = m.group(0).rstrip(_TRAILING)
        host = urlsplit(url if "://" in url else "http://" + url).hostname
        if host and registrable_domain(host):
            urls.append(url)
            domains.append(host)

    # Look for bare domains in what's left after removing full URLs.
    rest = _URL.sub(" ", text)
    for m in _BARE_DOMAIN.finditer(rest):
        host = m.group(1).lower()
        if registrable_domain(host):
            urls.append((host + (m.group(2) or "")).rstrip(_TRAILING))
            domains.append(host)

    # Foreign numbers first, then blank them out so their digits aren't read as Indian ones.
    phones = [e164 for m in _INTL_PHONE.finditer(text) if (e164 := normalise_phone(m.group(1)))]
    local = _INTL_PHONE.sub(" ", text)
    phones += ["+91" + re.sub(r"\D", "", m.group(1)) for m in _PHONE.finditer(local)]
    phones += [re.sub(r"\D", "", m.group(1)) for m in _TOLL_FREE.finditer(local)]

    amounts = ["₹" + (m.group(1) or m.group(2)) for m in _AMOUNT.finditer(text)]

    return Entities(
        urls=_dedupe(urls),
        domains=_dedupe(domains),
        phone_numbers=_dedupe(phones),
        upi_ids=_dedupe([m.group(1).lower() for m in _UPI.finditer(text)]),
        amounts=_dedupe(amounts),
        organisations=[name for name, p in _ORG_PATTERNS.items() if p.search(text)],
    )


def normalise_text(raw: str, lang: Language | None = None) -> NormalisedInput:
    redacted = redact(raw.strip())
    return NormalisedInput(
        source="text",
        text=redacted.text,
        language=lang or detect_language(redacted.text),
        entities=extract_entities(redacted.text),
        redactions=dict(redacted.counts),
    )
