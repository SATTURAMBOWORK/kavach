"""search_scam_patterns: find official advisories and known examples that match the message."""

from collections import Counter
from dataclasses import dataclass
from typing import Protocol

from app.rag.retrieve import Match
from app.tools.base import ToolResult

NAME = "search_scam_patterns"
EXCERPT_CHARS = 500


class Retriever(Protocol):
    async def search(self, text: str, k: int = 3) -> list[Match]: ...


@dataclass(frozen=True)
class Cutoffs:
    """When a match is close enough to show. Calibrated with evals/retrieval.py."""

    similarity: float = 0.25  # cosine, examples (and advisories when reranked, see below)
    similarity_advisory: float = 0.20  # cosine, advisories, without reranking
    rerank: float = 0.30  # reranker score, examples
    rerank_advisory: float = 0.10  # reranker score, advisories

    def relevant(self, m: Match) -> bool:
        if m.rerank_score is None:  # reranking off, or it failed for this request
            cut = self.similarity_advisory if m.kind == "advisory" else self.similarity
            return m.similarity >= cut
        if m.kind == "example":
            return m.rerank_score >= self.rerank
        # Advice is written as advice, not as a scam message, so the reranker scores even
        # fitting sections low and its score alone can't separate them from loose ones. Both
        # signals together halve the advice shown for genuine messages (see evals/RETRIEVAL.md).
        return m.rerank_score >= self.rerank_advisory and m.similarity >= self.similarity


DEFAULT_CUTOFFS = Cutoffs()


async def search_scam_patterns(
    text: str, retriever: Retriever, k: int = 3, cutoffs: Cutoffs = DEFAULT_CUTOFFS
) -> ToolResult:
    matches = [m for m in await retriever.search(text, k=k) if cutoffs.relevant(m)]
    advisories = [m for m in matches if m.kind == "advisory" and m.source_url]
    examples = [m for m in matches if m.kind == "example"]

    parts = []
    if advisories:
        parts.append("Related official guidance: " + "; ".join(
            f'"{m.title}" — {m.section or "overview"} ({m.publisher})' for m in advisories
        ))  # fmt: skip
    if examples:
        labels = Counter(
            (m.scam_types[0] if m.scam_types else "genuine") for m in examples
        ).most_common()
        parts.append("Similar known messages: " + ", ".join(f"{t} ×{n}" for t, n in labels))
    summary = ". ".join(parts) if parts else "No closely matching advisories or known examples"

    return ToolResult(
        tool=NAME,
        input="message",
        ok=True,
        summary=summary,
        data={
            # Only advisories are citable evidence; examples just help pick a scam type.
            "advisories": [
                {
                    "title": m.title,
                    "section": m.section,
                    "publisher": m.publisher,
                    "published": m.published.isoformat() if m.published else None,
                    "source_url": m.source_url,
                    "excerpt": m.content[:EXCERPT_CHARS],
                }
                for m in advisories
            ],
            "similar_examples": [
                {
                    "label": m.label,
                    "scam_type": m.scam_types[0] if m.scam_types else None,
                    "similarity": m.similarity,
                    "text": m.content[:200],
                }
                for m in examples
            ],
        },
    )
