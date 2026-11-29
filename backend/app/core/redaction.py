"""Redact OTPs/PINs/CVVs, and card, bank account, Aadhaar and PAN numbers.

Runs on every text input before it is logged, cached or sent to an LLM. Phone numbers, UPI IDs,
links and transaction references are deliberately kept, because they are what Kavach investigates.

Two kinds of rule:
- Direct: the value's own format and checksum, or a keyword right next to it.
- Same sentence: a keyword further away ("OTP for your transaction is 482913"). Numbers that are
  clearly something else (an amount, a reference, a helpline, part of a link) are skipped.

Measured by evals/redaction.py. Pattern matching can't catch every wording.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

# Whitespace is bounded so hostile input can't cause heavy backtracking.
# Words that can sit between a keyword and its number: "number is", "no. :", "नंबर".
# (?!\w) instead of \b: Hindi vowel signs don't count as word characters in Python's `re`.
_NUMBER_WORD = r"(?:\s{0,5}(?:numbers?|num|no|नंबर|नम्बर|संख्या)(?!\w)\.?)?"
_LINK = r"\s{0,5}(?:(?:is|hai|है)(?!\w)\s{0,5})?[:\-#=]?\s{0,5}"

# A run of 13+ digits, optionally grouped with spaces/dashes. `_find_card` finds the card inside
# it, because an expiry date or CVV often follows the number.
_CARD_RUN = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,}(?!\d)")
_CARD_SHAPES = re.compile(
    r"(?<!\d)(?:\d{4}([ -])\d{4}\1\d{4}\1\d{4}|\d{4}([ -])\d{6}\2\d{5}|\d{13,19})(?!\d)"
)
# "card number ..." hides the number even if a typo breaks the checksum.
_CARD_LABELLED = re.compile(
    rf"(?i)((?<![\w\[])(?:card|कार्ड){_NUMBER_WORD}{_LINK})"
    r"(\d{4}([ -]?)\d{4}\3\d{4}\3\d{4}|\d{4}([ -]?)\d{6}\4\d{5})(?!\d)"
)

# 12 digits, first digit 2–9, optionally grouped 4-4-4. Confirmed with the Verhoeff checksum.
_AADHAAR = re.compile(r"(?<!\d)[2-9२-९]\d{3}([ -]?)\d{4}\1\d{4}(?!\d)")
_AADHAAR_CONTEXT = re.compile(r"(?i)aadha+r|\buid\b|आधार")
# "Aadhaar number ..." hides the number even if a typo breaks the checksum.
_AADHAAR_LABELLED = re.compile(
    rf"(?i)((?:aadha+r|\buid|आधार)(?:\s{{0,5}}(?:card|कार्ड))?{_NUMBER_WORD}{_LINK})"
    r"(\d{4}([ -]?)\d{4}\3\d{4})(?!\d)"
)

# ABCPK1234L: the fourth letter is the holder type. Not inside a link, UPI ID or GSTIN.
_PAN = re.compile(r"(?i)(?<![\w/@.=])[A-Z]{3}[ABCFGHJLPT][A-Z][0-9]{4}[A-Z](?![\w/@]|\.\w)")

# "[" before it means it's one of our own placeholders, e.g. "[ACCOUNT ending 9012]".
_ACCOUNT_WORD = r"(?<![\w\[])(?:a/c|acct?|account|khaa?ta|खाता|खाते)(?!\w)"
# 9–18 digits right after "account"/"a/c". Short masked forms like "A/c XX1234" are left alone.
_ACCOUNT = re.compile(rf"(?i)({_ACCOUNT_WORD}{_NUMBER_WORD}{_LINK})(\d[\d ]{{7,20}}\d)(?!\d)")
_ACCOUNT_KEYWORD = re.compile(rf"(?i){_ACCOUNT_WORD}")
_LONG_NUMBER = re.compile(r"(?<![\w.,/@+-])(?<!\d )\d(?:[ -]?\d){8,17}(?![\w@]|[ -]\d)")
_HAS_NUMBER_WORD = re.compile(r"(?i)(?<!\w)(?:number|num|no|नंबर|नम्बर|संख्या)(?!\w)")
# Mobile or toll-free: never treated as an account number because of a distant keyword.
_PHONE_LIKE = re.compile(r"(?:91|0)?[6-9६-९]\d{9}|1800\d{6,7}")

# Words that announce a code. "PIN code" / "पिन कोड" is a postal code.
_CODE_WORD = (
    r"(?<![\w\[])(?:otp|one[\s-]?time[\s-]?(?:password|passcode|pin)|"
    r"(?:verification|login|security)\s+code|[mt]-?pin|pin(?!\s*-?code)|cvv|cvc|"
    r"ओटीपी|पिन(?!\s*कोड)|सीवीवी)"
)
_CODE_KEYWORD = re.compile(rf"(?i){_CODE_WORD}(?!\w)")
# A code as people write it: 482913, "482 913", "48 29 13" or "4 8 2 9 1 3".
_CODE = r"(?:\d{3}[ -]\d{3}|\d{2} \d{2} \d{2}|\d(?:[ -]\d){3,7}|\d{3,8})(?!\d)"
_NOT_PHONE = r"(?!(?:\+?91[ -]?|0)?[6-9६-९]\d{4}[ -]?\d{5}(?!\d))"
# A code right after a code word, or after a plain "code" that isn't another kind of code.
_OTP = re.compile(
    rf"(?i)((?:{_CODE_WORD}|(?<!pin )(?<!error )(?<!status )(?<!promo )(?<!coupon )\bcode)"
    rf"{_NUMBER_WORD}\W{{0,3}}(?:(?:is|है)(?!\w)|:|-|=)?\W{{0,3}}){_NOT_PHONE}({_CODE})"
)
# The common bank-SMS form with the code first: "482913 is your OTP", "482913 आपका ओटीपी है".
_OTP_FIRST = re.compile(
    r"(?i)(?<![\d.,/])(?<!\d[ -])(\d{4,8})"
    r"(\s+(?:is|as|your|aapka|apka|ye|yeh|आपका|यह)\s+(?:[^\s\d.,!?।]+\s+){0,3}?"
    rf"(?:{_CODE_WORD}|(?:login\s+)?code)(?!\w))"
)
_CODE_NUMBER = re.compile(
    r"(?<![\w@*/])(?<!\d[.,/: -])(?:\d{3}[ -]\d{3}|\d{3,8})(?![\w@]|[ .,/:-]\d)"
)

# How far after its keyword a number may start, within one sentence.
_REACH = 90
_SEGMENT = _REACH + 45  # room for a whole number (and what follows it) that starts at _REACH
_SENTENCE_END = re.compile(r"(?i)(?<!\brs)(?<!\bno)[.!?](?=\s|$)|[।\n]|\[OTP\]")
# The number is introduced as the value itself: "... is 482913", "... था 482913".
_INTRODUCED = re.compile(r"(?i)(?:(?<!\w)(?:is|was|hai|tha|thi|है|था|थी)|[:=])\s*$")
# The number is labelled as something else.
_OTHER_LABEL = re.compile(
    r"(?i)(?:₹|(?<!\w)(?:(?:rs|inr|rupees|amount|ref|reference|utr|call|dial|helpline|"
    r"pin ?code|ending|पिन कोड|राशि)|"
    # These need "ID"/"number" before "is": "OTP for your order is 482913" gives the OTP.
    r"(?:order|ticket|invoice|txn|transaction|consumer)"
    r"(?=[\s.:#-]*(?:\d|$|(?:numbers?|no|ids?)(?!\w)))))"
    r"(?:[\s.:#-]|(?:numbers?|no|ids?|is|was|of|at|hai|है)(?!\w))*$"
)
# The number is an amount or a duration.
_OTHER_UNIT = re.compile(
    r"(?i)\s*(?:/-|%|₹|(?:rupees?|rupaye|rupay|rs|lakh|minutes?|mins?|seconds?|hours?|days?|"
    r"रुपये|रुपए|मिनट)(?!\w))"
)
_HELPLINES = {"100", "112", "1930", "155260"}
_YEAR = re.compile(r"(?:19|20)\d{2}")
# Links and UPI IDs/emails are evidence, so the same-sentence rules never touch them.
_PROTECTED = re.compile(r"(?i)://|www\.|@|\w\.[a-z]{2,24}/")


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


def _find_card(run: str) -> tuple[int, int] | None:
    """Where the card number is inside a run of digits, or None. Card-shaped groups are tried
    before the whole run, so a trailing expiry date or CVV isn't taken as part of the number."""
    for m in _CARD_SHAPES.finditer(run):
        if _luhn_ok(_digits(m.group(0))):
            return m.span()
    digits = _digits(run)
    return (0, len(run)) if len(digits) <= 19 and _luhn_ok(digits) else None


def _is_other_number(segment: str, m: re.Match) -> bool:
    """Clearly an amount, reference, helpline or part of a link, not a secret."""
    before, after = segment[: m.start()], segment[m.end() :]
    # The unbroken chunk of text the number is part of: the whole link or UPI ID, if it's in one.
    chunk = re.split(r"\s", before)[-1] + m.group(0) + re.split(r"\s", after)[0]
    return bool(
        _digits(m.group(0)) in _HELPLINES
        or _OTHER_LABEL.search(before)
        or _OTHER_UNIT.match(after)
        or _PROTECTED.search(chunk)
    )


def _same_sentence(
    text: str,
    keyword: re.Pattern,
    number: re.Pattern,
    accept: Callable[[str, str], bool],
    replace: Callable[[str], str],
) -> str:
    """Replace the first acceptable number after each keyword, within the same sentence."""
    pos = 0
    while kw := keyword.search(text, pos):
        pos = kw.end()
        segment = text[pos : pos + _SEGMENT]
        if end := _SENTENCE_END.search(segment):
            segment = segment[: end.start()]
        for m in number.finditer(segment):
            if m.start() > _REACH:
                break
            if not _is_other_number(segment, m) and accept(segment[: m.start()], m.group(0)):
                text = text[: pos + m.start()] + replace(m.group(0)) + text[pos + m.end() :]
                break
    return text


def _accept_code(before: str, value: str) -> bool:
    if _INTRODUCED.search(before):
        return True
    # Not introduced by "is", "was" etc.: only the usual OTP/PIN lengths, and not a year.
    digits = _digits(value)
    return len(digits) in (4, 6) and not _YEAR.fullmatch(digits)


def _accept_account(before: str, value: str) -> bool:
    if _PHONE_LIKE.fullmatch(_digits(value)):
        return False
    return bool(_INTRODUCED.search(before) or _HAS_NUMBER_WORD.search(before))


def redact(text: str) -> RedactionResult:
    counts: Counter = Counter()

    def hide_otp(_: str) -> str:
        counts["otp"] += 1
        return "[OTP]"

    def hide_account(value: str) -> str:
        counts["account_number"] += 1
        return f"[ACCOUNT ending {_digits(value)[-4:]}]"

    def hide_card(value: str) -> str:
        counts["card_number"] += 1
        return f"[CARD ending {_digits(value)[-4:]}]"

    def hide_aadhaar(_: str) -> str:
        counts["aadhaar"] += 1
        return "[AADHAAR]"

    def hide_pan(_: re.Match) -> str:
        counts["pan"] += 1
        return "[PAN]"

    def card(m: re.Match) -> str:
        run = m.group(0)
        span = _find_card(run)
        if span is None:
            return run
        return run[: span[0]] + hide_card(run[span[0] : span[1]]) + run[span[1] :]

    def aadhaar(m: re.Match) -> str:
        # 12-digit UPI transaction refs are common, so a bare 12-digit number only counts as
        # Aadhaar when it passes the checksum AND is grouped 4-4-4 or mentioned with "Aadhaar".
        grouped = bool(m.group(1))
        window = m.string[max(0, m.start() - 40) : m.end() + 10]
        if _verhoeff_ok(_digits(m.group(0))) and (grouped or _AADHAAR_CONTEXT.search(window)):
            return hide_aadhaar(m.group(0))
        return m.group(0)

    # Long numbers first, so a CVV next to a card number is seen as a number of its own.
    out = _PAN.sub(hide_pan, text)
    out = _ACCOUNT.sub(lambda m: m.group(1) + hide_account(m.group(2)), out)
    out = _CARD_RUN.sub(card, out)
    out = _CARD_LABELLED.sub(lambda m: m.group(1) + hide_card(m.group(2)), out)
    out = _AADHAAR.sub(aadhaar, out)
    out = _AADHAAR_LABELLED.sub(lambda m: m.group(1) + hide_aadhaar(m.group(2)), out)
    out = _same_sentence(out, _ACCOUNT_KEYWORD, _LONG_NUMBER, _accept_account, hide_account)
    out = _OTP_FIRST.sub(lambda m: hide_otp(m.group(1)) + m.group(2), out)
    out = _OTP.sub(lambda m: m.group(1) + hide_otp(m.group(2)), out)
    out = _same_sentence(out, _CODE_KEYWORD, _CODE_NUMBER, _accept_code, hide_otp)
    return RedactionResult(text=out, counts=counts)
