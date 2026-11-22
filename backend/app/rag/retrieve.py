"""Hybrid retrieval: pgvector similarity + Postgres full-text search, merged with Reciprocal Rank
Fusion (RRF). Vector search finds messages that *mean* the same thing (also across Hindi/English);
keyword search catches exact phrases and names that embeddings can blur. Optionally, a
cross-encoder then re-scores the fused short list (see rerank.py)."""

import logging
import re
from datetime import date

from pydantic import BaseModel

from app.core.db import Database
from app.rag.embeddings import Embedder
from app.rag.rerank import Reranker

logger = logging.getLogger(__name__)

RRF_K = 60  # standard RRF constant; dampens the advantage of rank 1 over rank 2
_TOKEN = re.compile(r"[a-z0-9ऀ-ॿ]+")  # Latin letters/digits and Devanagari
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "you", "your", "are", "was", "with", "this", "that", "from", "have",
        "has", "not", "will", "can", "our", "been", "please", "dear", "hai", "hain", "aap",
        "aapka", "aapke",
    }
)  # fmt: skip


class Match(BaseModel):
    chunk_id: int
    kind: str
    title: str
    section: str | None
    content: str
    source_url: str | None
    publisher: str | None
    published: date | None
    scam_types: list[str]
    label: str | None
    similarity: float  # cosine similarity between the query and this chunk
    keyword_hit: bool
    score: float  # fused RRF score
    # Cross-encoder relevance (0-1) when a reranker is configured and answered; else None.
    rerank_score: float | None = None


def to_vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def build_tsquery(text: str, max_terms: int = 40) -> str | None:
    """OR-query of the message's distinctive words. Only [a-z0-9] and Devanagari survive, so
    user text can never inject tsquery operators."""
    terms: dict[str, None] = {}
    for tok in _TOKEN.findall(text.lower()):
        if len(tok) >= 3 and not tok.isdigit() and tok not in _STOPWORDS:
            terms.setdefault(tok, None)
    return " | ".join(list(terms)[:max_terms]) or None


def rrf(rankings: list[list[int]], k: int = RRF_K) -> dict[int, float]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


_COLUMNS = "id, kind, title, section, content, source_url, publisher, published, scam_types, label"


class HybridRetriever:
    def __init__(
        self,
        db: Database,
        embedder: Embedder,
        candidates: int = 20,
        reranker: Reranker | None = None,
        rerank_pool: int = 8,
    ) -> None:
        self.db = db
        self.embedder = embedder
        self.candidates = candidates
        self.reranker = reranker
        self.rerank_pool = rerank_pool  # fused candidates per kind that the reranker re-scores

    async def search(self, text: str, k: int = 3) -> list[Match]:
        """Top `k` advisories and top `k` examples. Searched separately so the (many) examples
        can never crowd out the official guidance."""
        [qvec] = await self.embedder.embed([text[:2000]], "query")
        vec = to_vector_literal(qvec)
        tsq = build_tsquery(text)
        pool = await self.db.pool()
        keep = max(k, self.rerank_pool) if self.reranker else k
        by_kind = {
            kind: await self._search_kind(pool, kind, vec, tsq, keep)
            for kind in ("advisory", "example")
        }
        if self.reranker:
            by_kind = await self._rerank(text, by_kind)
        return [m for kind in ("advisory", "example") for m in by_kind[kind][:k]]

    async def _rerank(self, text: str, by_kind: dict[str, list[Match]]) -> dict[str, list[Match]]:
        """One API call for both kinds. On failure the fused (RRF) order is kept."""
        flat = [m for ms in by_kind.values() for m in ms]
        try:
            scores = await self.reranker.rerank(text, [passage_text(m) for m in flat])
        except Exception as exc:
            logger.warning("rerank failed, keeping fused order", extra={"error": repr(exc)})
            return by_kind
        for m, score in zip(flat, scores, strict=True):
            m.rerank_score = round(score, 4)
        return {
            kind: sorted(ms, key=lambda m: m.rerank_score or 0.0, reverse=True)
            for kind, ms in by_kind.items()
        }

    async def _search_kind(self, pool, kind: str, vec: str, tsq: str | None, k: int) -> list[Match]:
        vector_rows = await pool.fetch(
            f"SELECT {_COLUMNS}, 1 - (embedding <=> $1::vector) AS similarity FROM kb_chunks "
            "WHERE kind = $3 ORDER BY embedding <=> $1::vector LIMIT $2",
            vec,
            self.candidates,
            kind,
        )
        keyword_rows = []
        if tsq:
            keyword_rows = await pool.fetch(
                f"SELECT {_COLUMNS}, 1 - (embedding <=> $3::vector) AS similarity "
                "FROM kb_chunks, to_tsquery('simple', $1) AS q WHERE tsv @@ q AND kind = $4 "
                "ORDER BY ts_rank_cd(tsv, q) DESC LIMIT $2",
                tsq,
                self.candidates,
                vec,
                kind,
            )

        rows = {r["id"]: r for r in [*keyword_rows, *vector_rows]}
        similarity = {cid: float(r["similarity"]) for cid, r in rows.items()}
        keyword_ids = {r["id"] for r in keyword_rows}
        scores = rrf([[r["id"] for r in vector_rows], [r["id"] for r in keyword_rows]])

        top = sorted(scores, key=scores.get, reverse=True)[:k]
        return [
            Match(
                chunk_id=cid,
                kind=rows[cid]["kind"],
                title=rows[cid]["title"],
                section=rows[cid]["section"],
                content=rows[cid]["content"],
                source_url=rows[cid]["source_url"],
                publisher=rows[cid]["publisher"],
                published=rows[cid]["published"],
                scam_types=list(rows[cid]["scam_types"]),
                label=rows[cid]["label"],
                similarity=round(similarity.get(cid, 0.0), 3),
                keyword_hit=cid in keyword_ids,
                score=round(scores[cid], 5),
            )
            for cid in top
        ]


def passage_text(m: Match) -> str:
    """What the reranker reads: the heading gives an advisory section its context."""
    head = " — ".join(x for x in (m.title, m.section) if x)
    return f"{head}\n{m.content}" if m.kind == "advisory" else m.content


def build_retriever(settings, http, db: Database) -> "HybridRetriever":
    """The retriever as configured: Jina embeddings, plus the Jina reranker unless disabled."""
    from app.rag.embeddings import JinaEmbedder
    from app.rag.rerank import JinaReranker

    key = settings.jina_api_key.get_secret_value()
    embedder = JinaEmbedder(
        http, key, base_url=settings.embedding_base_url, model=settings.embedding_model,
        dims=settings.embedding_dims,
    )  # fmt: skip
    reranker = (
        JinaReranker(http, key, base_url=settings.embedding_base_url, model=settings.rerank_model)
        if settings.rerank_enabled
        else None
    )
    return HybridRetriever(db, embedder, reranker=reranker, rerank_pool=settings.rerank_pool)
