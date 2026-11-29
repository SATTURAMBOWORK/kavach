"""Curated list of genuine domains for brands that scammers commonly impersonate in India.

Only list domains you have verified. A domain missing from here is not treated as fake, but a
domain that *looks like* one of these and isn't on the list is flagged, and that overrides a
"likely safe" verdict. So a new brand needs its other genuine domains listed too (run
`evals/lookalike.py --tranco` to find ones it would wrongly flag).

How to verify: the site's HTTPS certificate names the organisation (OV/EV), or the domain is on
the same certificate as a verified one. A redirect to the real site proves nothing (anyone can
redirect there), and neither does being popular. Brands added on 2026-11-29 were checked this way.
Brands whose certificates name nobody (e.g. Delhivery, DTDC, Canara Bank) still need a source.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Brand:
    name: str
    domains: tuple[str, ...]
    # Words that, inside an unofficial domain, suggest impersonation. Short words (<= 4 chars)
    # are matched as whole tokens only (e.g. "sbi" in "sbi-kyc" but not in "sbiz").
    keywords: tuple[str, ...] = ()
    # Like keywords, but only at the start of a domain. For names found inside other genuine
    # ones: "bankofindia" is inside unionbankofindia.co.in.
    prefixes: tuple[str, ...] = ()
    # Whether a linked page that names this brand counts as claiming to be it. False for brands
    # that other genuine sites name all the time (tracking, recharge, shopping, insurance agents)
    # and for names that are also ordinary phrases ("Indian bank").
    check_pages: bool = True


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
    Brand("Bank of Baroda", ("bankofbaroda.in", "bankofbaroda.co.in"), ("bankofbaroda", "bob")),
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
    # Banks. Their new .bank.in sites are covered by RESTRICTED_SUFFIXES.
    Brand(
        "Bank of India",
        ("bankofindia.co.in", "bankofindia.com"),
        prefixes=("bankofindia",),
        check_pages=False,
    ),
    Brand("Indian Bank", ("indianbank.in",), prefixes=("indianbank",), check_pages=False),
    Brand(
        "IDBI Bank",
        ("idbibank.in", "idbibank.com", "idbibank.co.in", "idbi.com", "idbi.co.in"),
        ("idbi", "idbibank"),
    ),
    Brand("Yes Bank", ("yesbank.in",), prefixes=("yesbank",)),
    Brand("IndusInd Bank", ("indusind.com",), ("indusind",)),
    Brand("IDFC First Bank", ("idfcfirstbank.com",), ("idfc", "idfcfirst")),
    Brand("Federal Bank", ("federalbank.co.in",), prefixes=("federalbank",), check_pages=False),
    Brand("RBL Bank", ("rblbank.com",), ("rbl", "rblbank")),
    # Finance and insurance
    Brand(
        "Bajaj Finserv",
        ("bajajfinserv.in", "bajajfinservmarkets.in"),
        ("bajajfinserv",),
        check_pages=False,
    ),
    Brand("LIC", ("licindia.in",), prefixes=("licindia",), check_pages=False),
    Brand("MobiKwik", ("mobikwik.com",), ("mobikwik",), check_pages=False),
    Brand("Angel One", ("angelone.in",), prefixes=("angelone",), check_pages=False),
    Brand("NSE", ("nseindia.com", "nse.co.in"), prefixes=("nseindia",), check_pages=False),
    Brand("BSE", ("bseindia.com",), prefixes=("bseindia",), check_pages=False),
    # Telecom and electricity
    Brand("Jio", ("jio.com",), ("jio",), check_pages=False),
    Brand("Airtel", ("airtel.in", "airtel.com"), ("airtel",), check_pages=False),
    Brand("Vi", ("myvi.in",), ("myvi",), check_pages=False),
    Brand("BSNL", ("bsnl.co.in",), ("bsnl",), check_pages=False),
    Brand("Tata Power", ("tatapower.com",), ("tatapower",), check_pages=False),
    # Couriers
    Brand("Blue Dart", ("bluedart.com",), ("bluedart",), check_pages=False),
    Brand("FedEx", ("fedex.com",), prefixes=("fedex",), check_pages=False),
    Brand("DHL", ("dhl.com",), ("dhl",), check_pages=False),
    # Shopping, food and streaming
    Brand("Myntra", ("myntra.com",), ("myntra",), check_pages=False),
    Brand("Meesho", ("meesho.com",), ("meesho",), check_pages=False),
    Brand("Swiggy", ("swiggy.com",), ("swiggy",), check_pages=False),
    Brand("Zomato", ("zomato.com",), ("zomato",), check_pages=False),
    Brand("Netflix", ("netflix.com", "netflix.ca"), ("netflix",), check_pages=False),
)

# Genuine sites of the same group: not imitations, but not trusted like the brand's main site.
# Every other check still runs on them.
RELATED_DOMAINS: dict[str, str] = {
    "icicidirect.com": "ICICI Bank",
    "icicilombard.com": "ICICI Bank",
    "iciciprulife.com": "ICICI Bank",
    "icicipruamc.com": "ICICI Bank",
    "kotaksecurities.com": "Kotak Mahindra Bank",
    "kotakmf.com": "Kotak Mahindra Bank",
    "kotaklife.com": "Kotak Mahindra Bank",
    "kotakneo.com": "Kotak Mahindra Bank",
    "hdfclife.com": "HDFC Bank",
    "sbilife.co.in": "State Bank of India",
    "axisbankuk.co.uk": "Axis Bank",
    "bankofindia.co.nz": "Bank of India",
    "bankofindia.com.hk": "Bank of India",
    "bankofindia.fr": "Bank of India",
    "bankofindiaantwerp.be": "Bank of India",
    "bankofindiavn.com.vn": "Bank of India",
    "paytm.me": "Paytm",  # short links on Paytm's own pages (paytm.com/latest-news-updates)
    "paytmmoney.com": "Paytm",
    "paytmbank.com": "Paytm",
    "irctc.com": "IRCTC",
    "irctctourism.com": "IRCTC",
    "whatsapp.net": "WhatsApp",
    "whatsappbusiness.com": "WhatsApp",
    "flipkart.net": "Flipkart",
    "amazon.co.in": "Amazon",
    "amazonaws.com": "Amazon",
    "amazon.jobs": "Amazon",
    "amazonmusic.com": "Amazon",
    "media-amazon.com": "Amazon",
    "ssl-images-amazon.com": "Amazon",
    "whatsappbrand.com": "WhatsApp",
    "airtel.co.tz": "Airtel",
    "airtelkenya.com": "Airtel",
    "tatapower-ddl.com": "Tata Power",
}

# Related domains where anyone can host a page. The name isn't an imitation, but a page there
# that claims to be a brand (even the owner) may well be a scam.
USER_CONTENT_DOMAINS = frozenset({"amazonaws.com"})

# Companies that run a site under most countries' endings (google.co.in, amazon.de). Same rule as
# RELATED_DOMAINS: not an imitation, not trusted. Other endings (amazon.xyz) are still flagged.
COUNTRY_SITES = {"google": "Google Pay", "amazon": "Amazon"}

# Real names that happen to contain, or be one letter away from, a brand.
UNRELATED_NAMES = frozenset({"kotaku", "tomato", "resbank"})  # resbank: South Africa's central bank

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
    "sbi": "State Bank of India",  # its own top-level domain (IANA root zone database)
}

URL_SHORTENERS = frozenset(
    {
        "bit.ly", "tinyurl.com", "t.ly", "cutt.ly", "is.gd", "rb.gy", "goo.gl", "ow.ly",
        "shorturl.at", "tiny.cc", "s.id", "t.co", "buff.ly", "rebrand.ly", "bl.ink", "short.io",
        "v.gd", "shorte.st", "adf.ly", "lnkd.in", "surl.li", "u.to",
    }
)  # fmt: skip
