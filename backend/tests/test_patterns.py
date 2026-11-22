from datetime import date

from app.rag.retrieve import Match
from app.tools.patterns import Cutoffs, search_scam_patterns

CERTIN = "https://www.csk.gov.in/documents/CERT-In-NCSAM-Book_2025-10-01.pdf"


def match(kind="advisory", similarity=0.8, keyword_hit=False, **kw) -> Match:
    base = dict(
        chunk_id=1, kind=kind, title="Cyber Security Best Practices for Senior Citizens",
        section="Smishing (SMS phishing)", content="Avoid clicking unfamiliar links...",
        source_url=CERTIN if kind == "advisory" else None, publisher="CERT-In",
        published=date(2025, 10, 1), scam_types=["fake_kyc"], label=None,
        similarity=similarity, keyword_hit=keyword_hit, score=0.03,
    )  # fmt: skip
    base.update(kw)
    return Match(**base)


class FakeRetriever:
    def __init__(self, matches):
        self.matches = matches
        self.queries = []

    async def search(self, text, k=5):
        self.queries.append((text, k))
        return self.matches


async def test_reports_advisories_and_examples():
    retriever = FakeRetriever([
        match(),
        match(kind="example", chunk_id=2, label="scam", scam_types=["fake_kyc"], similarity=0.7),
    ])  # fmt: skip
    r = await search_scam_patterns("your account will be blocked", retriever)
    assert r.ok
    assert r.data["advisories"][0]["source_url"] == CERTIN
    assert r.data["similar_examples"][0]["scam_type"] == "fake_kyc"
    assert "CERT-In" in r.summary and "fake_kyc ×1" in r.summary


async def test_weak_matches_are_ignored_even_with_keyword_hits():
    retriever = FakeRetriever([
        match(similarity=0.15, keyword_hit=True),
        match(kind="example", chunk_id=3, label="genuine", scam_types=[], similarity=0.3),
    ])  # fmt: skip
    r = await search_scam_patterns("hello", retriever, cutoffs=Cutoffs(similarity=0.25))
    assert r.data["advisories"] == []
    assert len(r.data["similar_examples"]) == 1
    assert "genuine ×1" in r.summary


async def test_advisories_have_their_own_lower_cutoff():
    retriever = FakeRetriever([
        match(similarity=0.21),
        match(kind="example", chunk_id=2, label="scam", scam_types=["lottery"], similarity=0.21),
    ])  # fmt: skip
    cut = Cutoffs(similarity=0.25, similarity_advisory=0.2)
    r = await search_scam_patterns("x", retriever, cutoffs=cut)
    assert len(r.data["advisories"]) == 1
    assert r.data["similar_examples"] == []


async def test_no_matches():
    r = await search_scam_patterns("hello", FakeRetriever([]))
    assert r.summary == "No closely matching advisories or known examples"


async def test_reranked_examples_use_the_reranker_score():
    retriever = FakeRetriever([
        match(kind="example", chunk_id=2, label="scam", scam_types=["lottery"], similarity=0.6,
              rerank_score=0.12),
        match(kind="example", chunk_id=3, label="scam", scam_types=["fake_kyc"], similarity=0.2,
              rerank_score=0.55),
    ])  # fmt: skip
    r = await search_scam_patterns("x", retriever, cutoffs=Cutoffs(rerank=0.3))
    assert [e["scam_type"] for e in r.data["similar_examples"]] == ["fake_kyc"]


async def test_reranked_advice_needs_both_scores():
    """Advice reads like advice, not like a scam message, so the reranker alone is too blunt."""
    retriever = FakeRetriever([
        match(chunk_id=1, similarity=0.40, rerank_score=0.05),  # close in meaning, reranker no
        match(chunk_id=4, similarity=0.22, rerank_score=0.50),  # reranker yes, too far in meaning
        match(chunk_id=5, similarity=0.30, rerank_score=0.15, title="Fits"),
    ])  # fmt: skip
    r = await search_scam_patterns("x", retriever, cutoffs=Cutoffs(similarity=0.25))
    assert [a["title"] for a in r.data["advisories"]] == ["Fits"]
