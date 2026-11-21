"""Ingestion + hybrid search against a real Postgres with pgvector.

Skipped unless KAVACH_TEST_DATABASE_URL is set (CI sets it; locally:
`docker compose up -d postgres` then
`KAVACH_TEST_DATABASE_URL=postgresql://kavach:kavach@localhost:5432/kavach pytest`).
Uses a fake, deterministic embedder, so no API key is needed.
"""

import hashlib
import math
import os
import re

import asyncpg
import pytest

from app.core.config import get_settings
from app.core.db import Database
from app.rag.documents import load_all
from app.rag.ingest import ingest
from app.rag.retrieve import HybridRetriever

DB_URL = os.environ.get("KAVACH_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="KAVACH_TEST_DATABASE_URL not set")

DIMS = 64


class HashEmbedder:
    """Bag-of-words hashed into a fixed-size vector: texts sharing words are 'similar'."""

    dims = DIMS

    def __init__(self):
        self.calls = 0

    async def embed(self, texts, task):
        self.calls += 1
        out = []
        for t in texts:
            v = [0.0] * DIMS
            for w in re.findall(r"\w+", t.lower()):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIMS] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


@pytest.fixture
async def conn():
    c = await asyncpg.connect(DB_URL)
    # Isolated schema so the test never touches real knowledge-base tables.
    await c.execute("DROP SCHEMA IF EXISTS kavach_test CASCADE; CREATE SCHEMA kavach_test")
    await c.execute("SET search_path TO kavach_test, public")
    yield c
    await c.execute("DROP SCHEMA IF EXISTS kavach_test CASCADE")
    await c.close()


async def test_ingest_is_rerunnable_and_search_finds_relevant_chunks(conn):
    docs = load_all(get_settings().kb_data_dir)
    embedder = HashEmbedder()

    first = await ingest(conn, docs, embedder, "hash")
    assert first["embedded"] == len(docs)
    second = await ingest(conn, docs, embedder, "hash")
    assert second == {**second, "embedded": 0, "unchanged": len(docs), "chunks_embedded": 0}

    # Removing a document from data/ removes it from the knowledge base.
    third = await ingest(conn, docs[:-1], embedder, "hash")
    assert third["removed"] == 1

    db = Database(DB_URL)
    pool = await db.pool()
    # Point the retriever's pool at the test schema.
    await pool.close()
    db._pool = await asyncpg.create_pool(
        DB_URL, min_size=1, max_size=2, server_settings={"search_path": "kavach_test, public"}
    )
    try:
        matches = await HybridRetriever(db, embedder).search(
            "Do not scan QR codes received from strangers", k=3
        )
    finally:
        await db.close()

    advisories = [m for m in matches if m.kind == "advisory"]
    examples = [m for m in matches if m.kind == "example"]
    # Advisories and examples get separate slots, so examples can't crowd out guidance.
    assert len(advisories) == 3 and len(examples) == 3
    top = advisories[0]
    assert top.section == "Quishing (QR code fraud)"
    assert top.keyword_hit and top.similarity > 0
    # Keyword-only matches still carry a real similarity score.
    assert all(m.similarity != 0 for m in matches)
