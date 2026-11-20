import pytest

from app.tools.lookalike import check_lookalike_domain, is_trusted_domain


@pytest.mark.parametrize("domain", ["sbi.co.in", "retail.onlinesbi.sbi", "www.hdfcbank.com"])
async def test_official_domains(domain):
    r = await check_lookalike_domain(domain)
    assert r.ok and r.data["is_official"] is True
    assert r.data["suspicious"] is False


@pytest.mark.parametrize("domain", ["incometax.gov.in", "portal.something.gov.in", "sbi.bank.in"])
async def test_restricted_zones_are_trusted(domain):
    r = await check_lookalike_domain(domain)
    assert r.data["is_official"] is True
    assert is_trusted_domain(domain)


async def test_misspelled_bank_domain():
    r = await check_lookalike_domain("hdfcbannk.com")
    assert r.data["suspicious"] is True
    assert r.data["lookalike_of"] == "HDFC Bank"


async def test_digit_swapped_for_letter():
    r = await check_lookalike_domain("1cicibank.com")
    assert r.data["lookalike_of"] == "ICICI Bank"


async def test_brand_name_inside_unofficial_domain():
    r = await check_lookalike_domain("sbi-kyc-update.in")
    assert r.data["suspicious"] is True
    assert r.data["lookalike_of"] == "State Bank of India"


async def test_official_name_with_wrong_ending():
    r = await check_lookalike_domain("hdfcbank.co")
    assert r.data["lookalike_of"] == "HDFC Bank"
    assert "unofficial ending" in r.summary


async def test_punycode_homoglyph():
    fake = "hdfcbаnk.com".encode("idna").decode()  # Cyrillic "а"
    assert fake.startswith("xn--")
    r = await check_lookalike_domain(fake)
    assert r.data["suspicious"] is True
    assert any("lookalike characters" in reason for reason in r.data["reasons"])


async def test_fake_government_domain():
    r = await check_lookalike_domain("incometax-gov-refund.in")
    assert r.data["suspicious"] is True
    assert any(".gov.in" in reason for reason in r.data["reasons"])


@pytest.mark.parametrize("domain", ["kodak.com", "example.com", "zomato.com"])
async def test_unrelated_domains_not_flagged(domain):
    r = await check_lookalike_domain(domain)
    assert r.ok and r.data["suspicious"] is False


async def test_invalid_domain():
    r = await check_lookalike_domain("localhost")
    assert r.ok is False
