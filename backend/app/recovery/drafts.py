"""Build the evidence timeline, the cybercrime complaint and the bank dispute letter.

Templates, not an LLM: these documents go to the police and a bank, so every sentence comes
from a fact the user gave. Anything unknown becomes a visible "[add: ...]" placeholder for the
user to fill in while reviewing. Drafts are in English (what banks and the portal expect); the
user's own words are quoted as they wrote them.
"""

from datetime import date, datetime

from app.recovery.extract import IST
from app.recovery.models import CaseDetails, Drafts, RecoveryCase, TimelineEntry

_METHOD_NAMES = {
    "upi": "UPI", "debit_card": "debit card", "credit_card": "credit card",
    "net_banking": "net banking", "bank_transfer": "bank transfer", "wallet": "mobile wallet",
    "cash_deposit": "cash deposit", "crypto": "cryptocurrency", "gift_card": "gift cards",
    "other": "other means",
}  # fmt: skip

# Suggested sub-category on cybercrime.gov.in ("Report financial fraud"). The user picks the
# closest option on the portal; the names there may change.
_SUBCATEGORY = {
    "upi": "UPI related fraud", "debit_card": "Debit/credit card fraud",
    "credit_card": "Debit/credit card fraud", "net_banking": "Internet banking related fraud",
    "bank_transfer": "Internet banking related fraud", "wallet": "E-wallet related fraud",
}  # fmt: skip

_LOSS_SENTENCES = {
    "otp_or_pin_shared": "I was tricked into sharing an OTP/PIN.",
    "card_details_shared": "I was tricked into sharing my card details.",
    "bank_login_shared": "I was tricked into sharing my net-banking login details.",
    "remote_access_app": "On their instructions, I installed a remote-access app on my phone.",
    "identity_documents_shared": "I shared copies of my identity documents (such as Aadhaar or "
    "PAN) with them.",
    "intimate_images": "The person is threatening to share private images of me unless I pay.",
}

_BANKING = {"money_sent", "otp_or_pin_shared", "card_details_shared", "bank_login_shared"}


def add(what: str) -> str:
    return f"[add: {what}]"


def rupees(amount: float) -> str:
    """Indian digit grouping: 150000 -> ₹1,50,000."""
    whole, paise = divmod(round(amount * 100), 100)
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join([head, *groups, tail]) if head else ",".join([*groups, tail])
    return f"₹{s}" + (f".{paise:02d}" if paise else "")


def nice_date(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        return date.fromisoformat(iso).strftime("%d %b %Y")
    except ValueError:
        return iso


def _when(d: CaseDetails) -> str:
    day = nice_date(d.incident_date) or add("date of the incident")
    return f"{day}, {d.incident_time}" if d.incident_time else day


def _mode(d: CaseDetails) -> str:
    return _METHOD_NAMES[d.payment_method] if d.payment_method else add("UPI/card/...")


def _list(items: list[str], placeholder: str) -> str:
    return ", ".join(items) if items else add(placeholder)


def _contacted_sentence(d: CaseDetails, with_date: bool = True) -> str:
    s = f"On {_when(d)}, I was contacted" if with_date else "I was contacted"
    if d.contact_channel:
        s += f" via {d.contact_channel}"
    # Numbers go in the suspect details, not here: the user may not have said which number
    # the contact came from (it may have been in the SMS).
    s += " by a person"
    if d.claimed_identity:
        s += f" who claimed to be {d.claimed_identity}"
    return s + "."


def _money_sentence(d: CaseDetails) -> str | None:
    if not d.money_lost:
        return None
    amount = rupees(d.total_amount) if d.total_amount is not None else add("amount lost")
    s = f"As a result, I lost {amount}"
    if d.payment_method:
        s += f" through {_METHOD_NAMES[d.payment_method]}"
    s += f" from my {d.victim_bank} account" if d.victim_bank else f" from my {add('bank')} account"
    return s + "."


def build_timeline(case: RecoveryCase) -> list[TimelineEntry]:
    d = case.details
    when = _when(d)
    events = [TimelineEntry(when=when, what=_contacted_sentence(d, with_date=False))]
    for loss in d.losses:
        if loss in _LOSS_SENTENCES:
            events.append(TimelineEntry(when=when, what=_LOSS_SENTENCES[loss]))
    if money := _money_sentence(d):
        what = money.removeprefix("As a result, ")
        if d.transaction_ids:
            what += f" Transaction IDs/UTR: {', '.join(d.transaction_ids)}."
        events.append(TimelineEntry(when=when, what=what[0].upper() + what[1:]))
    events.append(
        TimelineEntry(
            when=stamp(case.created_at), what="Started the recovery checklist with Kavach."
        )
    )
    if case.approved_at:
        events.append(
            TimelineEntry(when=stamp(case.approved_at), what="Reviewed and approved the drafts.")
        )
    return events


def stamp(dt: datetime) -> str:
    return dt.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def _suspect_block(d: CaseDetails) -> list[str]:
    return [
        f"- Phone number(s): {_list(d.scammer_phones, 'if known')}",
        f"- UPI ID(s): {_list(d.scammer_upi_ids, 'if known')}",
        f"- Website link(s): {_list(d.scammer_links, 'if known')}",
        f"- Bank account the money went to: {add('if shown in your bank statement')}",
    ]


def complaint_text(case: RecoveryCase, today: date) -> str:
    d = case.details
    subject = "Complaint of online fraud"
    if d.money_lost and d.total_amount is not None:
        subject += f": loss of {rupees(d.total_amount)}"
    story = [_contacted_sentence(d)]
    story += [_LOSS_SENTENCES[x] for x in d.losses if x in _LOSS_SENTENCES]
    if money := _money_sentence(d):
        story.append(money)

    lines = [f"Subject: {subject}", "", " ".join(story), "", "Details of the suspect:"]
    lines += _suspect_block(d)
    if d.money_lost:
        lines += [
            "",
            "Transaction details:",
            f"- Amount: {rupees(d.total_amount) if d.total_amount is not None else add('amount')}",
            f"- Mode: {_mode(d)}",
            f"- From: {d.victim_bank or add('your bank or app')}",
            f"- Transaction ID(s)/UTR: {_list(d.transaction_ids, 'from your bank SMS or app')}",
        ]
    if case.statements:
        lines += ["", "In my own words:", f'"{case.statements[0]}"']
    if case.scam_message:
        lines += ["", "The message I received:", f'"{case.scam_message}"']
    request = "register my complaint and take action against the suspect"
    if d.money_lost:
        request += ", and help freeze and recover my money"
    lines += [
        "",
        f"I request you to {request}. I can provide screenshots and other evidence.",
        "",
        add("your full name"),
        add("your mobile number"),
        add("your address"),
        f"Date: {today.strftime('%d %b %Y')}",
    ]
    return "\n".join(lines)


def bank_letter(case: RecoveryCase, today: date) -> str | None:
    d = case.details
    if not set(d.losses) & _BANKING:
        return None
    bank = d.victim_bank or add("bank name")
    amount = rupees(d.total_amount) if d.total_amount is not None else add("amount")
    if d.money_lost:
        subject = f"Report of fraudulent transaction(s) of {amount} and request for action"
    else:
        subject = "Report of fraud: my banking details were compromised"
    lines = [
        "To,",
        "The Branch Manager / Grievance Redressal Officer,",
        bank,
        "",
        f"Subject: {subject}",
        "",
        "Dear Sir/Madam,",
        "",
        f"I, {add('your full name')}, hold account/card number ending {add('last 4 digits')} "
        f"with {bank}. I am writing to report that I was defrauded on {_when(d)}.",
        "",
        " ".join(
            [_contacted_sentence(d)]
            + [_LOSS_SENTENCES[x] for x in d.losses if x in _LOSS_SENTENCES]
            + ([m] if (m := _money_sentence(d)) else [])
        ),
    ]
    if d.money_lost:
        lines += [
            "",
            "Transaction details:",
            f"- Amount: {amount}",
            f"- Mode: {_mode(d)}",
            f"- Transaction ID(s)/UTR: {_list(d.transaction_ids, 'from your bank SMS or app')}",
            f"- Beneficiary (where the money went): "
            f"{_list(d.scammer_upi_ids, 'UPI ID or account number, if known')}",
        ]
    lines += [
        f"- Cybercrime complaint / 1930 acknowledgement number: {add('once you have it')}",
        "",
        "I request you to:",
        "1. Block my card, UPI and net-banking access to prevent any further loss, if not "
        "already done.",
    ]
    if d.money_lost:
        lines += [
            "2. Raise a dispute for the above transaction(s) and contact the beneficiary bank to "
            "put a hold on the credited amount.",
            "3. Provide the transaction details and statement needed for the police complaint.",
            "4. Examine my case under the RBI's directions on limiting customer liability in "
            "unauthorised electronic banking transactions (6 July 2017).",
        ]
    else:
        lines.append("2. Watch my account for unauthorised transactions and inform me at once.")
    lines += [
        "",
        "Enclosed: copy of my cybercrime complaint acknowledgement, screenshots of the messages "
        "and transactions.",
        "",
        "Yours faithfully,",
        add("your full name"),
        add("your mobile number"),
        f"Date: {today.strftime('%d %b %Y')}",
    ]
    return "\n".join(lines)


def complaint_fields(case: RecoveryCase) -> dict[str, str]:
    """Answers for the cybercrime.gov.in form, ready to copy. Empty values are left out."""
    d = case.details
    financial = bool(set(d.losses) & _BANKING)
    fields = {
        "Category (suggested)": "Online financial fraud" if financial else "Other cyber crime",
        "Sub-category (suggested)": _SUBCATEGORY.get(d.payment_method or "", "")
        if financial
        else "",
        "Date of incident": nice_date(d.incident_date) or "",
        "Approximate time": d.incident_time or "",
        "How you were contacted": d.contact_channel or "",
        "Suspect claimed to be": d.claimed_identity or "",
        "Suspect phone number(s)": ", ".join(d.scammer_phones),
        "Suspect UPI ID(s)": ", ".join(d.scammer_upi_ids),
        "Suspect website(s)": ", ".join(d.scammer_links),
        "Amount lost": rupees(d.total_amount) if d.total_amount is not None else "",
        "Payment mode": _METHOD_NAMES[d.payment_method] if d.payment_method else "",
        "Your bank / app": d.victim_bank or "",
        "Transaction ID(s) / UTR": ", ".join(d.transaction_ids),
    }
    return {k: v for k, v in fields.items() if v}


def build_drafts(case: RecoveryCase, today: date) -> Drafts:
    return Drafts(
        complaint_text=complaint_text(case, today),
        bank_letter=bank_letter(case, today),
        complaint_fields=complaint_fields(case),
        timeline=build_timeline(case),
    )
