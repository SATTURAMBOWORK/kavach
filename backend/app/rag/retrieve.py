"""Hybrid retrieval: pgvector similarity + Postgres full-text search, merged with Reciprocal Rank
Fusion (RRF). Vector search finds messages that *mean* the same thing (also across Hindi/English);
keyword search catches exact phrases and names that embeddings can blur."""

import re
from datetime import date

from pydantic import BaseModel

from app.core.db import Database
from app.rag.embeddings import Embedder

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
    def __init__(self, db: Database, embedder: Embedder, candidates: int = 20) -> None:
        self.db = db
        self.embedder = embedder
        self.candidates = candidates

    async def search(self, text: str, k: int = 3) -> list[Match]:
        """Top `k` advisories and top `k` examples. Searched separately so the (many) examples
        can never crowd out the official guidance."""
        [qvec] = await self.embedder.embed([text[:2000]], "query")
        vec = to_vector_literal(qvec)
        tsq = build_tsquery(text)
        pool = await self.db.pool()
        matches: list[Match] = []
        for kind in ("advisory", "example"):
            matches += await self._search_kind(pool, kind, vec, tsq, k)
        return matches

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
