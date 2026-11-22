import json

import httpx
import pytest

from app.rag import embeddings as embeddings_module
from app.rag.embeddings import EmbeddingError, JinaEmbedder
from app.rag.retrieve import build_tsquery, rrf, to_vector_literal


def test_tsquery_keeps_words_and_drops_operators():
    q = build_tsquery("Your SBI a/c BLOCKED!! (update) & KYC | now !123456 ' OR 1=1 --")
    assert q is not None
    for bad in "&!()'-=":
        assert bad not in q.replace(" | ", "")
    assert "sbi" in q.split(" | ")
    assert "123456" not in q  # digits-only tokens dropped


def test_tsquery_keeps_hindi_words_whole():
    q = build_tsquery("आपका खाता बंद हो जाएगा")
    assert "खाता" in q.split(" | ")


def test_tsquery_empty_for_no_useful_words():
    assert build_tsquery("hi ok 12 !!") is None


def test_rrf_rewards_items_found_by_both_searches():
    scores = rrf([[1, 2, 3], [3, 4]])
    assert max(scores, key=scores.get) == 3
    assert scores[1] > scores[2] == scores[4]  # same rank in different lists ties


def test_vector_literal():
    assert to_vector_literal([0.1, -0.25]) == "[0.100000,-0.250000]"


@pytest.fixture
def no_sleep(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr(embeddings_module.asyncio, "sleep", instant)


async def test_jina_request_shape_and_order(no_sleep):
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append(body)
        # Return out of order; the client must sort by index.
        data = [{"index": i, "embedding": [float(i)] * 4} for i in range(len(body["input"]))]
        return httpx.Response(200, json={"data": list(reversed(data))})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    emb = JinaEmbedder(http, "key", dims=4, batch_size=2)
    vectors = await emb.embed(["a", "b", "c"], "passage")
    assert [v[0] for v in vectors] == [0.0, 1.0, 0.0]  # two batches: [a, b], [c]
    assert seen[0]["task"] == "retrieval.passage"
    assert seen[0]["dimensions"] == 4
    assert len(seen) == 2

    await emb.embed(["q"], "query")
    assert seen[-1]["task"] == "retrieval.query"


async def test_jina_wrong_dimensions_is_an_error(no_sleep):
    def handler(req):
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})

    emb = JinaEmbedder(httpx.AsyncClient(transport=httpx.MockTransport(handler)), "k", dims=4)
    with pytest.raises(EmbeddingError, match="shape"):
        await emb.embed(["a"], "query")


async def test_jina_bad_key_is_not_retried(no_sleep):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(401, json={"detail": "invalid key"})

    emb = JinaEmbedder(httpx.AsyncClient(transport=httpx.MockTransport(handler)), "k", dims=4)
    with pytest.raises(EmbeddingError, match="401"):
        await emb.embed(["a"], "query")
    assert len(calls) == 1


# --- re-ranking ---


from app.rag.rerank import JinaReranker, RerankError  # noqa: E402
from app.rag.retrieve import HybridRetriever, Match  # noqa: E402


def _reranker(handler) -> JinaReranker:
    return JinaReranker(httpx.AsyncClient(transport=httpx.MockTransport(handler)), "k",
                        base_url="https://rr.test/v1")  # fmt: skip


async def test_reranker_returns_scores_in_document_order():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        results = [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}]
        return httpx.Response(200, json={"results": results})

    scores = await _reranker(handler).rerank("query", ["a" * 5000, "b"])
    assert scores == [0.1, 0.9]
    assert seen[0]["top_n"] == 2 and len(seen[0]["documents"][0]) == 1200  # bounded cost
    assert seen[0]["model"] == "jina-reranker-v2-base-multilingual"


async def test_reranker_rejects_incomplete_answers():
    def handler(req):
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.5}]})

    with pytest.raises(RerankError):
        await _reranker(handler).rerank("q", ["a", "b"])


async def test_reranker_does_not_retry_client_errors():
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(401, json={"detail": "bad key"})

    with pytest.raises(RerankError, match="401"):
        await _reranker(handler).rerank("q", ["a"])
    assert len(calls) == 1


def _m(cid: int, kind: str, rrf: float) -> Match:
    return Match(chunk_id=cid, kind=kind, title=f"t{cid}", section=None, content=f"c{cid}",
                 source_url=None, publisher=None, published=None, scam_types=[], label=None,
                 similarity=0.5, keyword_hit=False, score=rrf)  # fmt: skip


class _Scores:
    def __init__(self, scores=None, fail=False):
        self.scores, self.fail, self.calls = scores, fail, 0

    async def rerank(self, query, documents):
        self.calls += 1
        if self.fail:
            raise RerankError("down")
        return self.scores[: len(documents)]


class _Embed:
    dims = 3

    async def embed(self, texts, task):
        return [[0.0, 0.0, 1.0]]


def _retriever(reranker, monkeypatch) -> HybridRetriever:
    r = HybridRetriever(db=None, embedder=_Embed(), reranker=reranker, rerank_pool=3)

    class _DB:
        async def pool(self):
            return None

    r.db = _DB()
    fused = {
        "advisory": [_m(1, "advisory", 0.03), _m(2, "advisory", 0.02), _m(3, "advisory", 0.01)],
        "example": [_m(4, "example", 0.03), _m(5, "example", 0.02)],
    }

    async def search_kind(pool, kind, vec, tsq, k):
        return [m.model_copy() for m in fused[kind][:k]]

    monkeypatch.setattr(r, "_search_kind", search_kind)
    return r


async def test_rerank_reorders_each_kind_in_one_call(monkeypatch):
    rr = _Scores([0.1, 0.2, 0.8, 0.3, 0.6])
    out = await _retriever(rr, monkeypatch).search("msg", k=2)
    assert rr.calls == 1
    assert [m.chunk_id for m in out] == [3, 2, 5, 4]  # top 2 advisories, then top 2 examples
    assert out[0].rerank_score == 0.8


async def test_rerank_failure_keeps_the_fused_order(monkeypatch):
    out = await _retriever(_Scores(fail=True), monkeypatch).search("msg", k=2)
    assert [m.chunk_id for m in out] == [1, 2, 4, 5]
    assert all(m.rerank_score is None for m in out)  # so the cosine cut-offs apply
