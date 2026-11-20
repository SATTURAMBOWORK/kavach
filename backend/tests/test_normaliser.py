from app.ingest.text import detect_language, extract_entities, normalise_text


def test_extracts_full_url_and_domain():
    e = extract_entities("Update KYC at http://sbi-kyc.in/login now!")
    assert e.urls == ["http://sbi-kyc.in/login"]
    assert e.domains == ["sbi-kyc.in"]


def test_extracts_bare_domain_and_strips_trailing_punctuation():
    e = extract_entities("Verify at hdfcbannk.com/verify.")
    assert e.urls == ["hdfcbannk.com/verify"]
    assert e.domains == ["hdfcbannk.com"]


def test_ignores_things_that_only_look_like_domains():
    e = extract_entities("Pay Rs.500 today, e.g. via UPI. Thanks.Bye")
    assert e.domains == []


def test_upi_id_vs_email():
    e = extract_entities("Pay to refund.desk123@ybl or email help@sbi.co.in")
    assert e.upi_ids == ["refund.desk123@ybl"]
    # The email's domain is not picked up as a link either.
    assert "sbi.co.in" not in e.domains


def test_phone_numbers_normalised():
    e = extract_entities("Call 98765-43210 or +91 91234 56789 or 1800 123 4567")
    assert e.phone_numbers == ["+919876543210", "+919123456789", "18001234567"]


def test_amounts():
    e = extract_entities("Pay ₹4,999 now or Rs. 10000 fine, refund of 250 rupees")
    assert e.amounts == ["₹4,999", "₹10000", "₹250"]


def test_organisations():
    e = extract_entities("This is Mumbai Police. Your SBI account and Aadhaar are linked")
    assert {"Police", "SBI", "UIDAI / Aadhaar"} <= set(e.organisations)


def test_language_detection():
    assert detect_language("आपका खाता बंद हो जाएगा") == "hi"
    assert detect_language("Your account will be blocked") == "en"
    assert detect_language("aapka account block ho jayega") == "en"


def test_normalise_redacts_before_extracting():
    n = normalise_text("Your OTP is 482913. Visit sbi-kyc.in")
    assert "482913" not in n.text
    assert n.redactions == {"otp": 1}
    assert n.entities.domains == ["sbi-kyc.in"]


def test_explicit_language_wins():
    assert normalise_text("hello", lang="hi").language == "hi"
