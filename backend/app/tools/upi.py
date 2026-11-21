"""check_upi_handle: is the UPI ID well-formed, which app/bank is it on, does its name use bait
words, and has anyone reported it? Offline, plus community reports."""

import re

from app.core.identifiers import normalise_upi
from app.tools.base import ToolContext, ToolResult
from app.tools.community import report_finding

NAME = "check_upi_handle"

# Handle (after "@") -> app or bank. Common ones only; an unknown handle is not suspicious by
# itself (there are hundreds of bank handles).
HANDLES = {
    **dict.fromkeys(("ybl", "ibl", "axl"), "PhonePe"),
    **dict.fromkeys(("okaxis", "okhdfcbank", "okicici", "oksbi"), "Google Pay"),
    **dict.fromkeys(("paytm", "ptyes", "ptaxis", "pthdfc", "ptsbi"), "Paytm"),
    **dict.fromkeys(("apl", "yapl", "rapl"), "Amazon Pay"),
    **dict.fromkeys(("waicici", "waaxis", "wahdfcbank", "wasbi"), "WhatsApp Pay"),
    "upi": "BHIM",
    "axisb": "CRED",
    "ikwik": "MobiKwik",
    "fam": "FamPay",
    "jupiteraxis": "Jupiter",
    "freecharge": "Freecharge",
    "sbi": "State Bank of India",
    "icici": "ICICI Bank",
    "hdfcbank": "HDFC Bank",
    "axisbank": "Axis Bank",
    "kotak": "Kotak Mahindra Bank",
    "pnb": "Punjab National Bank",
    "barodampay": "Bank of Baroda",
    "idfcbank": "IDFC FIRST Bank",
    "yesbank": "Yes Bank",
    "federal": "Federal Bank",
    "indus": "IndusInd Bank",
    "aubank": "AU Small Finance Bank",
    "boi": "Bank of India",
    "cnrb": "Canara Bank",
    "unionbank": "Union Bank of India",
}

# Words that make a UPI ID look official or like a payout. Anyone can create a UPI ID with any
# name, and real refunds, prizes or government payments never ask you to pay or enter your PIN.
_BAIT = re.compile(
    r"refund|cashback|reward|prize|lottery|lucky|winner|kyc|helpline|helpdesk|support|"
    r"customer\W?care|care|rbi|govt|government|police|cbi|customs|income\W?tax|recovery|verify"
)


async def check_upi_handle(upi_id: str, ctx: ToolContext) -> ToolResult:
    value = normalise_upi(upi_id)
    if value is None:
        return ToolResult(
            tool=NAME,
            input=upi_id,
            ok=True,
            summary=f"{upi_id} is not a valid UPI ID format.",
            data={"valid": False},
        )
    name, handle = value.split("@")
    provider = HANDLES.get(handle)
    bait = sorted(set(_BAIT.findall(name)))

    parts = [
        f"{value} is a UPI ID on {provider}."
        if provider
        else f"{value} is a UPI ID on the '@{handle}' handle (not one Kavach recognises)."
    ]
    if bait:
        words = ", ".join(f'"{w}"' for w in bait)
        parts.append(
            f"Its name contains {words}. Anyone can create a UPI ID with any name; real refunds, "
            "prizes and government payments never ask you to pay or enter your UPI PIN."
        )
    note, report_data = await report_finding(ctx, "upi", value)
    if note:
        parts.append(note)
    return ToolResult(
        tool=NAME,
        input=upi_id,
        ok=True,
        summary=" ".join(parts),
        data={
            "valid": True,
            "upi_id": value,
            "handle": handle,
            "provider": provider,
            "bait_words": bait,
            **report_data,
        },  # fmt: skip
    )
