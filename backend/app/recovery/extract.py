"""Read the user's free-text answers into CaseDetails.

The LLM proposes values; code decides what to keep. Contacts and transaction IDs are only kept
if they literally appear in what the user wrote, so the model can attribute but never invent them.
"""

import logging
import re
from datetime import date, datetime, timedelta, timezone

from pydantic import BaseModel, Field

from app.agent.prompts import UNTRUSTED_RULES, wrap_untrusted
from app.core.identifiers import normalise_phone, normalise_upi, normalise_url_domain
from app.core.llm import LLMClient, LLMError
from app.ingest.text import extract_entities
from app.recovery.models import LOSS_KINDS, PAYMENT_METHODS, CaseDetails, QuestionKey
from app.tools import lookalike

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
MAX_FIELD_CHARS = 120
MAX_LIST = 10

EXTRACT_SYSTEM = f"""\
You help Kavach, a service in India that guides people who have just been defrauded, record the \
facts of their case. Read what the user wrote and return ONLY facts they clearly stated. Leave a \
field null or empty when they didn't state it. Never guess.

Fields:
- losses: what happened to the user. Any of: money_sent (paid, transferred, approved a UPI \
collect request, or money was debited), otp_or_pin_shared (OTP, UPI PIN, ATM PIN or CVV), \
card_details_shared, bank_login_shared (net-banking or banking-app user ID/password), \
remote_access_app (installed AnyDesk, TeamViewer or an APK, or shared their screen), \
identity_documents_shared (Aadhaar, PAN, photos of documents), intimate_images (being \
blackmailed with private photos or videos), other.
- incident_date: YYYY-MM-DD. Work out relative dates ("yesterday", "last Monday", "कल", \
"परसों") from today's date, which is given in the request. null if no date or day was given.
- incident_time: the time of day as stated, e.g. "around 6 pm".
- total_amount: total rupees that left the user's account, as a number ("5k" = 5000, \
"1.5 lakh" = 150000, "पाँच हज़ार" = 5000). Add up several payments. null if not stated.
- payment_method: one of {", ".join(PAYMENT_METHODS)}.
- victim_bank: the user's OWN bank or payment app the money or details came from \
(e.g. "SBI", "PhonePe").
- transaction_ids: transaction IDs, UTR or reference numbers, copied exactly.
- scammer_contacts: phone numbers, UPI IDs and website links used by the SCAMMER, copied \
exactly as written. Not the user's own number, official helplines or official bank websites.
- claimed_identity: who the scammer pretended to be (e.g. "SBI customer care", "Mumbai police").
- contact_channel: how they contacted the user (phone call, WhatsApp, SMS, Telegram, email...).

If the user only says "skip", "don't know", "नहीं पता" or similar, return all fields empty.

{UNTRUSTED_RULES}"""


class CaseUpdate(BaseModel):
    # Plain strings, filtered in code: one unexpected value shouldn't fail the whole answer.
    losses: list[str] = Field(default_factory=list)
    incident_date: str | None = None
    incident_time: str | None = None
    total_amount: float | None = None
    payment_method: str | None = None
    victim_bank: str | None = None
    transaction_ids: list[str] = Field(default_factory=list)
    scammer_contacts: list[str] = Field(default_factory=list)
    claimed_identity: str | None = None
    contact_channel: str | None = None


def today_ist() -> date:
    return datetime.now(IST).date()


async def extract_update(
    llm: LLMClient, text: str, question: str | None, today: date
) -> CaseUpdate | None:
    """None if the model call failed; the caller falls back to rule-based extraction."""
    user = f"Today's date: {today.isoformat()}\n"
    if question:
        user += f"The user is answering this question: {question}\n"
    user += f"\nWhat the user wrote:\n{wrap_untrusted(text)}"
    try:
        return await llm.complete_json(EXTRACT_SYSTEM, user, CaseUpdate)
    except LLMError as exc:
        logger.warning("recovery extraction failed", extra={"error": str(exc)})
        return None


def _short(value: str | None) -> str | None:
    value = (value or "").strip()
    return value[:MAX_FIELD_CHARS] if value else None


def _compact(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", s).upper()


def _union(old: list[str], new: list[str]) -> list[str]:
    out = list(old)
    for item in new:
        if item not in out:
            out.append(item)
    return out[:MAX_LIST]


_ID_TOKEN = re.compile(r"[A-Za-z0-9]{6,35}")


def _transaction_ids(proposed: list[str], text: str) -> list[str]:
    """Reference numbers from the model, reduced to the ID itself ("Ref no 6332..." -> "6332...")
    and kept only if they appear in the text."""
    compact_text = _compact(text)
    out = []
    for raw in proposed:
        for token in _ID_TOKEN.findall(raw):
            if any(c.isdigit() for c in token) and token.upper() in compact_text:
                out.append(token)
    return out


def _valid_date(value: str | None, today: date) -> str | None:
    try:
        d = date.fromisoformat((value or "").strip())
    except ValueError:
        return None
    # Not in the future, and not absurdly old.
    return d.isoformat() if today - timedelta(days=3 * 365) <= d <= today else None


def _contacts_in(text: str) -> dict[str, set[str]]:
    """Phone numbers, UPI IDs and links that really appear in the text, in canonical form.
    Official websites (banks, government) are never the scammer's."""
    e = extract_entities(text)
    return {
        "phone": {p for n in e.phone_numbers if (p := normalise_phone(n))},
        "upi": {u for x in e.upi_ids if (u := normalise_upi(x))},
        "url": {
            url
            for url in e.urls
            if (d := normalise_url_domain(url)) and not lookalike.is_trusted_domain(d)
        },
    }


def _attribute_contacts(proposed: list[str], present: dict[str, set[str]]) -> dict[str, list[str]]:
    """Keep the model's scammer contacts only if they appear in the text."""
    url_domains = {normalise_url_domain(u): u for u in present["url"]}
    out: dict[str, list[str]] = {"phone": [], "upi": [], "url": []}
    for raw in proposed:
        raw = raw.strip()
        if (u := normalise_upi(raw)) and u in present["upi"]:
            out["upi"].append(u)
        elif (p := normalise_phone(raw)) and p in present["phone"]:
            out["phone"].append(p)
        elif (d := normalise_url_domain(raw)) and d in url_domains:
            out["url"].append(url_domains[d])
    return out


def merge(
    details: CaseDetails,
    update: CaseUpdate | None,
    text: str,
    today: date,
    pending: QuestionKey | None = None,
) -> CaseDetails:
    """Apply what was learned from `text` (already redacted) to the case details."""
    d = details.model_copy(deep=True)
    present = _contacts_in(text)

    if update is None:
        # Model unavailable: keep what rules can find. Contacts are only attributed to the
        # scammer when the user was asked about them, or in the first description.
        if pending in (None, "scammer_contacts"):
            d.scammer_phones = _union(d.scammer_phones, sorted(present["phone"]))
            d.scammer_upi_ids = _union(d.scammer_upi_ids, sorted(present["upi"]))
            d.scammer_links = _union(d.scammer_links, sorted(present["url"]))
        return d

    d.losses = _union(d.losses, [x for x in update.losses if x in LOSS_KINDS])  # type: ignore[arg-type]
    if date_ := _valid_date(update.incident_date, today):
        d.incident_date = date_
    d.incident_time = _short(update.incident_time) or d.incident_time
    if update.total_amount is not None and 0 < update.total_amount < 1e10:
        d.total_amount = round(update.total_amount, 2)
        if "money_sent" not in d.losses:
            d.losses = _union(d.losses, ["money_sent"])  # type: ignore[list-item]
    if update.payment_method:
        method = update.payment_method.strip().lower()
        d.payment_method = method if method in PAYMENT_METHODS else "other"  # type: ignore[assignment]
    d.victim_bank = _short(update.victim_bank) or d.victim_bank
    d.claimed_identity = _short(update.claimed_identity) or d.claimed_identity
    d.contact_channel = _short(update.contact_channel) or d.contact_channel

    d.transaction_ids = _union(d.transaction_ids, _transaction_ids(update.transaction_ids, text))

    contacts = _attribute_contacts(update.scammer_contacts, present)
    d.scammer_phones = _union(d.scammer_phones, contacts["phone"])
    d.scammer_upi_ids = _union(d.scammer_upi_ids, contacts["upi"])
    d.scammer_links = _union(d.scammer_links, contacts["url"])
    return d
