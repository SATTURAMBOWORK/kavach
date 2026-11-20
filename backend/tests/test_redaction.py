from app.core.redaction import redact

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
