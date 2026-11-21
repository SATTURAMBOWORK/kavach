"""check_phone_number: where is this number from, what kind of line is it, and has anyone
reported it? Offline parsing (Google's libphonenumber data) plus community reports."""

import phonenumbers
from phonenumbers import PhoneNumberType, geocoder

from app.core.identifiers import parse_phone
from app.tools.base import ToolContext, ToolResult
from app.tools.community import report_finding

NAME = "check_phone_number"

_TYPES = {
    PhoneNumberType.MOBILE: "mobile",
    PhoneNumberType.FIXED_LINE: "landline",
    PhoneNumberType.FIXED_LINE_OR_MOBILE: "mobile or landline",
    PhoneNumberType.TOLL_FREE: "toll-free",
    PhoneNumberType.PREMIUM_RATE: "premium-rate",
    PhoneNumberType.SHARED_COST: "shared-cost",
    PhoneNumberType.VOIP: "internet (VoIP)",
    PhoneNumberType.PERSONAL_NUMBER: "personal",
    PhoneNumberType.PAGER: "pager",
    PhoneNumberType.UAN: "company (UAN)",
    PhoneNumberType.VOICEMAIL: "voicemail",
}


async def check_phone_number(number: str, ctx: ToolContext) -> ToolResult:
    parsed = parse_phone(number)
    if parsed is None:
        return ToolResult(
            tool=NAME, input=number, ok=False, summary="Not a phone number", error="unparseable"
        )
    e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    valid = phonenumbers.is_valid_number(parsed)
    region = phonenumbers.region_code_for_number(parsed)
    country = geocoder.country_name_for_number(parsed, "en") or region or "unknown country"
    line = _TYPES.get(phonenumbers.number_type(parsed)) if valid else None
    foreign = region != "IN"

    parts = []
    if not valid:
        parts.append(f"{e164} is not a valid, assigned phone number format.")
    else:
        parts.append(f"{e164} is {_article(line)} {line or 'phone'} number from {country}.")
        if foreign:
            parts.append(
                "It is a foreign number: Indian banks, police and government offices do not call "
                "or message from foreign numbers."
            )
        if line in ("internet (VoIP)", "premium-rate"):
            parts.append(f"It is a {line} line.")

    note, report_data = await report_finding(ctx, "phone", e164)
    if note:
        parts.append(note)
    return ToolResult(
        tool=NAME,
        input=number,
        ok=True,
        summary=" ".join(parts),
        data={
            "e164": e164,
            "valid": valid,
            "country": country,
            "region": region,
            "line_type": line,
            "foreign": foreign,
            **report_data,
        },  # fmt: skip
    )


def _article(word: str | None) -> str:
    return "an" if word and word[0] in "aeiou" else "a"
