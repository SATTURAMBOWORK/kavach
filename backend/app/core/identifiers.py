"""One canonical form per phone number, UPI ID and link, shared by `/reports` and the lookup
tools, so a report always matches a later lookup of the same thing however it was written."""

import re
from typing import Literal
from urllib.parse import urlsplit

import phonenumbers

from app.tools.base import registrable_domain

ReportKind = Literal["phone", "upi", "url"]

_UPI = re.compile(r"^[a-z0-9][a-z0-9._-]{1,255}@[a-z][a-z0-9]{1,63}$")
_PHONE_CHARS = re.compile(r"\+?[\d\s().-]{5,25}")


def parse_phone(raw: str, default_region: str = "IN") -> phonenumbers.PhoneNumber | None:
    # Digits and separators only: phonenumbers would read letters as keypad digits, turning a
    # masked "98XXXXXX21" into a real-looking number.
    if not _PHONE_CHARS.fullmatch(raw.strip()):
        return None
    try:
        number = phonenumbers.parse(raw.strip(), default_region)
    except phonenumbers.NumberParseException:
        return None
    return number if phonenumbers.is_possible_number(number) else None


def normalise_phone(raw: str) -> str | None:
    """E.164 (`+919876543210`), or None if it can't be a phone number."""
    number = parse_phone(raw)
    if number is None:
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def normalise_upi(raw: str) -> str | None:
    value = raw.strip().lower()
    return value if _UPI.fullmatch(value) else None


def url_host(raw: str) -> str | None:
    raw = raw.strip()
    host = urlsplit(raw if "://" in raw else "http://" + raw).hostname
    return host.lower().rstrip(".") if host else None


def normalise_url_domain(raw: str) -> str | None:
    """Links are reported and looked up by registrable domain (`login.sbi-kyc.in/x` ->
    `sbi-kyc.in`): scammers change paths and subdomains, rarely the domain."""
    host = url_host(raw)
    return registrable_domain(host) if host else None


def normalise(kind: ReportKind, raw: str) -> str | None:
    return {"phone": normalise_phone, "upi": normalise_upi, "url": normalise_url_domain}[kind](raw)
