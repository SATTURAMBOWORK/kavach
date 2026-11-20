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
