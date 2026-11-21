"""search_scam_patterns: find official advisories and known examples that match the message."""

from collections import Counter
from typing import Protocol

from app.rag.retrieve import Match
from app.tools.base import ToolResult

NAME = "search_scam_patterns"
EXCERPT_CHARS = 500


class Retriever(Protocol):
    async def search(self, text: str, k: int = 3) -> list[Match]: ...


async def search_scam_patterns(
    text: str,
    retriever: Retriever,
    k: int = 3,
    min_similarity: float = 0.25,
    min_similarity_advisory: float = 0.20,
) -> ToolResult:
    matches = [
        m for m in await retriever.search(text, k=k)
        if m.similarity >= (min_similarity_advisory if m.kind == "advisory" else min_similarity)
    ]  # fmt: skip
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
