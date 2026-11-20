"""Redact OTPs, card numbers, bank account numbers and Aadhaar numbers.

Runs on every user input before it is logged, cached or sent to an LLM. Phone numbers, UPI IDs and
URLs are deliberately kept, because they are what Kavach investigates.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

# 13–19 digits, optionally grouped with spaces/dashes. Confirmed with the Luhn checksum.
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")

# 12 digits, first digit 2–9, optionally grouped 4-4-4. Confirmed with the Verhoeff checksum.
_AADHAAR = re.compile(r"(?<!\d)[2-9]\d{3}([ -]?)\d{4}\1\d{4}(?!\d)")
_AADHAAR_CONTEXT = re.compile(r"(?i)aadha+r|aadhar|\buid\b|आधार")

# A 3–8 digit code shortly after a word like OTP / code / PIN / CVV.
_OTP = re.compile(
    r"(?i)\b(otp|one[\s-]?time[\s-]?password|verification\s+code|(?<!pin )code|pin|cvv|mpin|ओटीपी)"
    r"(\W{0,3}(?:is|:|-|=|है)?\W{0,3})(\d{3,8})(?!\d)"
)
# The common bank-SMS form with the code first: "482913 is your OTP for ...".
_OTP_FIRST = re.compile(
    r"(?i)(?<!\d)(\d{4,8})(\s+is\s+(?:your|the)\s+(?:otp|one[\s-]?time[\s-]?password|"
    r"verification\s+code|login\s+code|code)\b)"
)

# 9–18 digits shortly after "account"/"a/c". Short masked forms like "A/c XX1234" are left alone.
_ACCOUNT = re.compile(
    r"(?i)(\ba/c|\bacct|\baccount)((?:\s*(?:no|number|num)\.?)?\s*[:\-#]?\s*)"
    r"(\d[\d ]{7,20}\d)(?!\d)"
)


@dataclass
class RedactionResult:
    text: str
    counts: Counter = field(default_factory=Counter)

    @property
    def redacted_any(self) -> bool:
        return bool(self.counts)


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _luhn_ok(number: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def _verhoeff_ok(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def redact(text: str) -> RedactionResult:
    counts: Counter = Counter()

    def otp(m: re.Match) -> str:
        counts["otp"] += 1
        return f"{m.group(1)}{m.group(2)}[OTP]"

    def account(m: re.Match) -> str:
        counts["account_number"] += 1
        return f"{m.group(1)}{m.group(2)}[ACCOUNT ending {_digits(m.group(3))[-4:]}]"

    def card(m: re.Match) -> str:
        digits = _digits(m.group(0))
        if not (13 <= len(digits) <= 19 and _luhn_ok(digits)):
            return m.group(0)
        counts["card_number"] += 1
        return f"[CARD ending {digits[-4:]}]"

    def aadhaar(m: re.Match) -> str:
        digits = _digits(m.group(0))
        # 12-digit UPI transaction refs are common, so a bare 12-digit number only counts as
        # Aadhaar when it passes the checksum AND is grouped 4-4-4 or mentioned with "Aadhaar".
        grouped = bool(m.group(1))
        window = text[max(0, m.start() - 40) : m.end() + 10]
        if _verhoeff_ok(digits) and (grouped or _AADHAAR_CONTEXT.search(window)):
            counts["aadhaar"] += 1
            return "[AADHAAR]"
        return m.group(0)

    def otp_first(m: re.Match) -> str:
        counts["otp"] += 1
        return f"[OTP]{m.group(2)}"

    out = _OTP_FIRST.sub(otp_first, text)
    out = _OTP.sub(otp, out)
    out = _ACCOUNT.sub(account, out)
    out = _CARD.sub(card, out)
    out = _AADHAAR.sub(aadhaar, out)
    return RedactionResult(text=out, counts=counts)
