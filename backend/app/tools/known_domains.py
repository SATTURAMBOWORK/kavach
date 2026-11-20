"""Curated list of genuine domains for brands that scammers commonly impersonate in India.

Only list domains you have verified. A domain missing from here is not treated as fake, but a
domain that *looks like* one of these and isn't on the list is flagged.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Brand:
    name: str
    domains: tuple[str, ...]
    # Words that, inside an unofficial domain, suggest impersonation. Short words (<= 4 chars)
    # are matched as whole tokens only (e.g. "sbi" in "sbi-kyc" but not in "sbiz").
    keywords: tuple[str, ...]


BRANDS: tuple[Brand, ...] = (
    Brand(
        "State Bank of India",
        ("sbi.co.in", "onlinesbi.sbi", "sbicard.com"),
        ("sbi", "onlinesbi", "yonosbi", "yono"),
    ),
    Brand("HDFC Bank", ("hdfcbank.com",), ("hdfc", "hdfcbank")),
    Brand("ICICI Bank", ("icicibank.com",), ("icici", "icicibank")),
    Brand("Axis Bank", ("axisbank.com",), ("axisbank",)),
    Brand("Kotak Mahindra Bank", ("kotak.com",), ("kotak",)),
    Brand("Punjab National Bank", ("pnbindia.in",), ("pnb", "pnbindia")),
    Brand("Bank of Baroda", ("bankofbaroda.in",), ("bankofbaroda", "bob")),
    Brand("Reserve Bank of India", ("rbi.org.in",), ("rbi",)),
    Brand("NPCI / UPI", ("npci.org.in", "bhimupi.org.in"), ("npci", "bhim", "bhimupi")),
    Brand("India Post", ("indiapost.gov.in",), ("indiapost",)),
    Brand("Income Tax Department", ("incometax.gov.in", "incometaxindia.gov.in"), ("incometax",)),
    Brand("UIDAI / Aadhaar", ("uidai.gov.in",), ("uidai", "aadhaar", "aadhar")),
    Brand("EPFO", ("epfindia.gov.in",), ("epfo", "epfindia")),
    Brand("GST", ("gst.gov.in",), ("gst",)),
    Brand("Parivahan / Transport", ("parivahan.gov.in",), ("parivahan", "echallan")),
    Brand("National Cyber Crime Portal", ("cybercrime.gov.in",), ("cybercrime",)),
    Brand("IRCTC", ("irctc.co.in",), ("irctc",)),
    Brand("Amazon", ("amazon.in", "amazon.com"), ("amazon",)),
    Brand("Flipkart", ("flipkart.com",), ("flipkart",)),
    Brand("Paytm", ("paytm.com",), ("paytm",)),
    Brand("PhonePe", ("phonepe.com",), ("phonepe",)),
    Brand("Google Pay", ("pay.google.com", "google.com"), ("gpay", "googlepay")),
    Brand("WhatsApp", ("whatsapp.com", "wa.me"), ("whatsapp",)),
)

# Registrable official domains -> brand name, for fast lookup.
OFFICIAL: dict[str, str] = {d: b.name for b in BRANDS for d in b.domains}

# Public suffixes only government bodies can register.
GOVERNMENT_SUFFIXES = ("gov.in", "nic.in")

# Zones with a restricted registry: only verified government bodies / RBI-regulated banks can
# register names here, so a brand name under them is not treated as impersonation.
RESTRICTED_SUFFIXES = {
    "gov.in": "an Indian government body",
    "nic.in": "an Indian government body",
    "bank.in": "an RBI-verified bank",
}

URL_SHORTENERS = frozenset(
    {
        "bit.ly", "tinyurl.com", "t.ly", "cutt.ly", "is.gd", "rb.gy", "goo.gl", "ow.ly",
        "shorturl.at", "tiny.cc", "s.id", "t.co", "buff.ly", "rebrand.ly", "bl.ink", "short.io",
        "v.gd", "shorte.st", "adf.ly", "lnkd.in", "surl.li", "u.to",
    }
)  # fmt: skip
