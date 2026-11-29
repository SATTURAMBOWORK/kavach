import pytest
from evals.lookalike import checker, load_cases, wrong

from app.tools import lookalike
from app.tools.known_domains import (
    BRANDS,
    OFFICIAL,
    RELATED_DOMAINS,
    USER_CONTENT_DOMAINS,
)
from app.tools.lookalike import _edit_distance, check_lookalike_domain, is_trusted_domain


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


@pytest.mark.parametrize(
    ("domain", "brand"),
    [
        ("bankofindia-support.info", "Bank of India"),
        ("airteloffer.top", "Airtel"),
        ("jio-customer-care.top", "Jio"),
        ("netfilx.com", "Netflix"),  # two letters swapped
        ("amazon.xyz", "Amazon"),
        ("bl\u1d1ceda\u027et.com", "Blue Dart"),  # small capital U, fishhook R
        ("\u1e0d\u0127l.com", "DHL"),  # short names count when the domain isn't plain English
    ],
)
async def test_imitations_are_flagged(domain, brand):
    r = await check_lookalike_domain(domain.encode("idna").decode())
    assert r.data["suspicious"] is True
    assert r.data["lookalike_of"] == brand


@pytest.mark.parametrize(
    "domain",
    [
        # Other companies and banks with similar names
        "citibank.com", "fabindia.com", "kotaku.com", "resbank.co.za", "unionbankofindia.co.in",
        "southindianbank.com", "nubank.com.br", "delivery.com",
        # Other countries' governments
        "gov.kr", "incometax.gov.bd",
        # Names written entirely in another script are normal
        "\u0939\u093f\u0902\u0926\u0940.com", "\u0434\u043e\u043c.com",
    ],
)  # fmt: skip
async def test_genuine_domains_are_not_flagged(domain):
    r = await check_lookalike_domain(domain.encode("idna").decode())
    assert r.data["suspicious"] is False


@pytest.mark.parametrize(
    "domain", ["icicidirect.com", "amazonaws.com", "google.co.in", "amazon.de", "p.paytm.me"]
)
async def test_related_sites_are_not_imitations_but_not_trusted(domain):
    r = await check_lookalike_domain(domain)
    assert r.data["suspicious"] is False and r.data["related_to"]
    assert r.data["is_official"] is False
    assert not is_trusted_domain(domain)  # age, blocklist and page checks still run


async def test_sbi_top_level_domain_is_trusted_but_lookalikes_of_it_are_not():
    assert is_trusted_domain("yono.sbi")
    assert not is_trusted_domain("yono-sbi.com") and not is_trusted_domain("fake.sbi.in")


def test_swapped_neighbours_count_as_one_change():
    assert _edit_distance("netfilx", "netflix") == 1
    assert _edit_distance("citibank", "icicibank") == 2


async def test_domain_list_is_consistent():
    names = {b.name for b in BRANDS}
    assert set(RELATED_DOMAINS.values()) <= names
    assert not set(RELATED_DOMAINS) & set(OFFICIAL)
    assert set(RELATED_DOMAINS) >= USER_CONTENT_DOMAINS
    for domain in [*OFFICIAL, *RELATED_DOMAINS]:
        assert (await check_lookalike_domain(domain)).data["suspicious"] is False, domain


def test_dev_genuine_domains_are_never_flagged():
    # Only `dev`: rules may be tuned on it. `heldout` is reported by evals/lookalike.py.
    cases = [c for c in load_cases("dev") if c["expected"] == "genuine"]
    assert cases and wrong(cases, checker(lookalike)) == []


def test_dataset_is_valid():
    cases = load_cases()
    assert len({c["id"] for c in cases}) == len({c["domain"] for c in cases}) == len(cases)
    assert {c["expected"] for c in cases} == {"fake", "genuine"}
    assert {c["split"] for c in cases} == {"dev", "heldout"}
