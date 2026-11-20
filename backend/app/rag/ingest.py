"""Load data/ into the knowledge base. Re-runnable: unchanged documents are skipped, changed ones
are re-embedded, and documents deleted from data/ are removed.

    python -m app.rag.ingest            # from backend/
    docker compose exec api python -m app.rag.ingest
"""

import asyncio
import hashlib
import json
import sys
from importlib.resources import files

import asyncpg
import httpx

from app.core.config import get_settings
from app.rag.documents import Document, load_all
from app.rag.embeddings import Embedder, JinaEmbedder
from app.rag.retrieve import to_vector_literal

_UPSERT_DOCUMENT = """
INSERT INTO kb_documents (doc_id, kind, content_hash, title, source_url, published)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT (doc_id) DO UPDATE SET kind = $2, content_hash = $3, title = $4, source_url = $5,
    published = $6, updated_at = now()
"""

_INSERT_CHUNK = """
INSERT INTO kb_chunks (doc_id, chunk_index, kind, title, section, content, source_url, publisher,
    published, lang, scam_types, label, embedding)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13::vector)
"""


def schema_sql(dims: int) -> str:
    return (
        files("app.rag")
        .joinpath("schema.sql")
        .read_text(encoding="utf-8")
        .replace("{dims}", str(dims))
    )


def content_hash(doc: Document, model: str, dims: int) -> str:
    payload = json.dumps([model, dims, doc.model_dump(mode="json")], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


async def ingest(
    conn: asyncpg.Connection, docs: list[Document], embedder: Embedder, model: str
) -> dict[str, int]:
    await conn.execute(schema_sql(embedder.dims))
    existing = {r["doc_id"]: r["content_hash"] for r in await conn.fetch(
        "SELECT doc_id, content_hash FROM kb_documents"
    )}  # fmt: skip

    hashes = {d.doc_id: content_hash(d, model, embedder.dims) for d in docs}
    changed = [d for d in docs if existing.get(d.doc_id) != hashes[d.doc_id]]
    removed = set(existing) - set(hashes)

    # Embed every changed chunk in one go (the embedder batches requests).
    texts = [c.embedding_text(d.title) for d in changed for c in d.chunks]
    vectors = iter(await embedder.embed(texts, "passage") if texts else [])

    async with conn.transaction():
        if removed:
            await conn.execute("DELETE FROM kb_documents WHERE doc_id = ANY($1)", list(removed))
        for d in changed:
            await conn.execute(
                _UPSERT_DOCUMENT,
                d.doc_id, d.kind, hashes[d.doc_id], d.title, d.source_url, d.published,
            )  # fmt: skip
            await conn.execute("DELETE FROM kb_chunks WHERE doc_id = $1", d.doc_id)
            await conn.executemany(
                _INSERT_CHUNK,
                [
                    (d.doc_id, c.index, d.kind, d.title, c.section, c.content, d.source_url,
                     d.publisher, d.published, d.lang, d.scam_types, d.label,
                     to_vector_literal(next(vectors)))
                    for c in d.chunks
                ],
            )  # fmt: skip

    return {
        "documents": len(docs),
        "embedded": len(changed),
        "unchanged": len(docs) - len(changed),
        "removed": len(removed),
        "chunks_embedded": len(texts),
    }


async def main() -> int:
    s = get_settings()
    if not s.jina_api_key:
        print("JINA_API_KEY is not set. Add it to .env (see .env.example).", file=sys.stderr)
        return 1
    docs = load_all(s.kb_data_dir)
    print(f"Loaded {len(docs)} documents from {s.kb_data_dir}")
    async with httpx.AsyncClient() as http:
        embedder = JinaEmbedder(http, s.jina_api_key.get_secret_value(), s.embedding_base_url,
                                s.embedding_model, s.embedding_dims)  # fmt: skip
        conn = await asyncpg.connect(s.database_url)
        try:
            stats = await ingest(conn, docs, embedder, s.embedding_model)
        finally:
            await conn.close()
    print(" ".join(f"{k}={v}" for k, v in stats.items()))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
