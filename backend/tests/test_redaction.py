import time
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from evals.redaction import LANGS, TYPES, evaluate, is_hidden, load_cases, parse

from app.core.redaction import redact
from app.recovery.drafts import build_drafts
from app.recovery.models import CaseDetails, RecoveryCase

AADHAAR_LIKE = "234567890124"  # passes the Verhoeff checksum; not a real person's number


def test_redacts_otp():
    r = redact("Your OTP is 482913. Do not share it with anyone.")
    assert "482913" not in r.text
    assert "[OTP]" in r.text
    assert r.counts["otp"] == 1


def test_redacts_otp_written_before_the_word_otp():
    r = redact("482913 is your OTP for txn of Rs 1,250.00 at AMAZON. Do not share it.")
    assert "482913" not in r.text
    assert r.text.startswith("[OTP] is your OTP")
    assert r.counts["otp"] == 1


def test_redacts_otp_in_hinglish_and_hindi():
    assert "7781" not in redact("bhai otp 7781 bhej do").text
    assert "552190" not in redact("आपका ओटीपी 552190 है").text


def test_redacts_valid_card_number_keeping_last_four():
    r = redact("Card 4111 1111 1111 1111 has been blocked")
    assert "4111 1111 1111 1111" not in r.text
    assert "[CARD ending 1111]" in r.text


def test_keeps_16_digit_number_that_fails_luhn():
    assert redact("Ref 1234567812345678").text == "Ref 1234567812345678"


def test_redacts_grouped_aadhaar():
    grouped = f"{AADHAAR_LIKE[:4]} {AADHAAR_LIKE[4:8]} {AADHAAR_LIKE[8:]}"
    r = redact(f"My number is {grouped}")
    assert grouped not in r.text
    assert r.counts["aadhaar"] == 1


def test_redacts_ungrouped_aadhaar_only_with_context():
    assert "[AADHAAR]" in redact(f"Aadhaar: {AADHAAR_LIKE}").text
    # A bare 12-digit number is usually a UPI transaction reference — keep it.
    assert redact(f"UPI Ref No {AADHAAR_LIKE}").text == f"UPI Ref No {AADHAAR_LIKE}"


def test_redacts_full_account_number_but_not_masked_one():
    r = redact("Transfer from A/c no 123456789012 done")
    assert "123456789012" not in r.text
    assert "[ACCOUNT ending 9012]" in r.text
    masked = "Rs 500 debited from A/c XX1234"
    assert redact(masked).text == masked


def test_keeps_phone_numbers_urls_and_pincodes():
    text = "Call +91 98765 43210 or visit sbi-kyc.in, PIN code 110001, pay to x@ybl"
    assert redact(text).text == text


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("OTP for your transaction is 482913. Valid for 10 minutes.", "482913"),
        ("OTP for your order is 482913", "482913"),
        ("My ATM pin was 7390", "7390"),
        ("My account number is 50100234567891", "50100234567891"),
        ("My debit card number is 4111 1111 1111 1112", "4111 1111"),  # typo: fails Luhn
        ("Aadhaar number 234567890125", "234567890125"),  # typo: fails Verhoeff
    ],
)
def test_redacts_common_wordings(text, secret):
    assert secret not in redact(text).text


def test_card_followed_by_expiry_or_cvv_is_redacted():
    # The extra digits used to be read as part of the card number, so it failed the checksum.
    assert redact("4111 1111 1111 1111 12/27").text == "[CARD ending 1111] 12/27"
    assert redact("CVV 882 4111 1111 1111 1111").text == "CVV [OTP] [CARD ending 1111]"


def test_redacts_pan_but_not_inside_links_upi_ids_or_gstin():
    r = redact("My PAN is ABCPK1234L")
    assert r.text == "My PAN is [PAN]"
    assert r.counts["pan"] == 1
    text = "https://x.in/ABCPK1234L abcpk1234l@ybl 27ABCPK1234L1Z5"
    assert redact(text).text == text


@pytest.mark.parametrize(
    "text",
    [
        "Send the OTP to 98765 43210",
        "I shared the OTP and Rs. 4999 was debited, UTR 631245",
        "OTP shared, order number is 408712",
        "Give the OTP at https://x.in/482913 or pay 482913@ybl",
        "Never share your OTP. Call 1930",
        "Account debited, transaction ID is 631245908712",
        "Your account is blocked, our number is 9876543210",
    ],
)
def test_keeps_evidence_near_a_keyword(text):
    assert redact(text).text == text


def test_drafts_keep_their_evidence_when_redacted_again():
    """Approving a draft redacts the whole text, so its own wording must not trigger a rule."""
    case = RecoveryCase(
        case_id=uuid4(),
        language="en",
        details=CaseDetails(
            losses=["money_sent", "otp_or_pin_shared", "card_details_shared"],
            incident_date="2026-11-20",
            total_amount=4999,
            victim_bank="SBI",
            payment_method="upi",
            transaction_ids=["412345678901", "631245", "T2611291045123456"],
            scammer_phones=["+919876543210"],
            scammer_upi_ids=["refund.sbi@ybl"],
            scammer_links=["http://sbi-kyc.in/4829"],
        ),
        statements=["I paid after he asked for my account details."],
        created_at=datetime(2026, 11, 21, 12, 0, tzinfo=UTC),
    )
    drafts = build_drafts(case, date(2026, 11, 22))
    for text in (drafts.complaint_text, drafts.bank_letter):
        assert redact(text).text == text


def test_redacting_twice_changes_nothing():
    for case in load_cases("dev"):
        once = redact(parse(case["text"])[0]).text
        assert redact(once).text == once, case["id"]


def test_dev_set_has_no_misses():
    # Only `dev`: rules may be tuned on it. `heldout` is reported by evals/redaction.py.
    score = evaluate(load_cases("dev"), lambda t: redact(t).text)
    assert score.problems == []
    assert score.false_redactions == 0


def test_dataset_labels_are_valid():
    cases = load_cases()
    assert len({c["id"] for c in cases}) == len(cases)
    texts = [c["text"] for c in cases]
    assert len(set(texts)) == len(texts)
    for case in cases:
        plain, secrets, keep = parse(case["text"])
        assert "{{" not in plain and (secrets or keep), case["id"]
        assert {kind for kind, _ in secrets} <= set(TYPES), case["id"]
        assert case["split"] in ("dev", "heldout") and case["lang"] in LANGS


def test_eval_notices_partial_leaks_and_wrong_redactions():
    assert not is_hidden("482 913", "OTP [OTP] 913")
    assert is_hidden("4111 1111 1111 1111", "[CARD ending 1111]")
    case = {"id": "x", "lang": "en", "text": "{{otp|4829}} {{keep|1930}}"}
    score = evaluate([case], lambda _: "4829 [OTP]")
    assert (score.caught["all"], score.false_redactions, score.kept) == (0, 1, 0)


def test_hostile_input_is_fast():
    hostile = ["account" + " " * 4900, "otp " * 1250, "4 " * 2500, "a." * 2500, "123456 is " * 500]
    for text in hostile:
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 1, text[:20]
