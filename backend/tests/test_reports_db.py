"""ReportStore against a real Postgres. Skipped unless KAVACH_TEST_DATABASE_URL is set (CI sets
it; locally: `docker compose up -d postgres`, then set it to
postgresql://kavach:kavach@localhost:5432/kavach)."""

import os
import uuid

import pytest

from app.core.db import Database
from app.reports.store import ReportStore

DB_URL = os.environ.get("KAVACH_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="KAVACH_TEST_DATABASE_URL not set")


@pytest.fixture
async def store():
    db = Database(DB_URL)
    s = ReportStore(db)
    yield s
    pool = await db.pool()
    await pool.execute("DELETE FROM scam_reports WHERE value LIKE 'test-%'")
    await db.close()


async def test_add_deduplicates_per_reporter_and_counts_distinct_reporters(store):
    value = f"test-{uuid.uuid4().hex[:8]}@ybl"
    assert await store.add("upi", value, "upi_refund", "10.0.0.1")
    assert not await store.add("upi", value, "upi_refund", "10.0.0.1")  # same person again
    assert await store.add("upi", value, "upi_refund", "10.0.0.2")
    assert await store.add("upi", value, "lottery", "10.0.0.3")

    s = await store.lookup("upi", value)
    assert s.reporters == 3
    assert s.top_scam_type == "upi_refund"
    assert s.last_reported is not None
    assert (await store.lookup("phone", value)).reporters == 0  # kinds are separate


async def test_reporter_ip_is_never_stored(store):
    value = f"test-{uuid.uuid4().hex[:8]}@ybl"
    await store.add("upi", value, None, "203.0.113.7")
    pool = await store._ready()
    reporter = await pool.fetchval("SELECT reporter FROM scam_reports WHERE value = $1", value)
    assert "203.0.113.7" not in reporter and len(reporter) == 64
    # Salted: not just sha256 of the IP.
    import hashlib

    assert reporter != hashlib.sha256(b"203.0.113.7").hexdigest()


async def test_old_reports_fall_out_of_the_window(store):
    value = f"test-{uuid.uuid4().hex[:8]}@ybl"
    await store.add("upi", value, None, "10.0.0.9")
    pool = await store._ready()
    await pool.execute(
        "UPDATE scam_reports SET created_at = now() - interval '400 days' WHERE value = $1", value
    )
    assert (await store.lookup("upi", value)).reporters == 0
