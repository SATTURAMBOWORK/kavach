"""RecoveryStore against a real Postgres. Skipped unless KAVACH_TEST_DATABASE_URL is set (CI sets
it; locally: `docker compose up -d postgres`, then set it to
postgresql://kavach:kavach@localhost:5432/kavach)."""

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.core.db import Database
from app.recovery.models import CaseDetails, RecoveryCase
from app.recovery.service import RecoveryService
from app.recovery.store import CaseConflict, CaseExists, RecoveryStore

DB_URL = os.environ.get("KAVACH_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="KAVACH_TEST_DATABASE_URL not set")


@pytest.fixture
async def db():
    database = Database(DB_URL)
    yield database
    await database.close()


def new_case() -> RecoveryCase:
    return RecoveryCase(
        case_id=uuid4(),
        language="hi",
        details=CaseDetails(losses=["money_sent"], total_amount=4999.5),
        statements=["मैंने पैसे भेज दिए"],
        created_at=datetime.now(UTC),
    )


async def test_round_trip_and_version(db):
    store = RecoveryStore(db)
    case = new_case()
    await store.create(case)
    loaded = await store.get(case.case_id)
    assert loaded == case
    loaded.statements.append("और")
    await store.save(loaded)
    assert loaded.version == 1
    with pytest.raises(CaseConflict):
        await store.save(case)  # stale copy (version 0)
    with pytest.raises(CaseExists):
        await store.create(new_case().model_copy(update={"case_id": case.case_id}))
    assert await store.delete(case.case_id)
    assert await store.get(case.case_id) is None


async def test_expired_cases_are_hidden_purged_and_replaceable(db):
    store = RecoveryStore(db, retention_days=30)
    case = new_case()
    await store.create(case)
    pool = await db.pool()
    await pool.execute(
        "UPDATE recovery_cases SET created_at = now() - interval '31 days' WHERE case_id = $1",
        case.case_id,
    )
    assert await store.get(case.case_id) is None
    await store.create(new_case().model_copy(update={"case_id": case.case_id}))  # replaces it
    await pool.execute(
        "UPDATE recovery_cases SET created_at = now() - interval '31 days' WHERE case_id = $1",
        case.case_id,
    )
    assert await store.purge_expired() >= 1
    assert (
        await pool.fetchval("SELECT count(*) FROM recovery_cases WHERE case_id = $1", case.case_id)
        == 0
    )


async def test_case_survives_a_restart(db):
    """A new store and service (as after a server restart) continue the same case."""
    case_id = uuid4()
    await RecoveryService(RecoveryStore(db)).start(case_id, "lost 2000 rupees", None, "en")
    database2 = Database(DB_URL)
    try:
        service2 = RecoveryService(RecoveryStore(database2))
        case = await service2.get(case_id)
        assert case.status == "collecting" and case.pending_question
        case = await service2.reply(case_id, None, finish=True)
        assert case.status == "review" and case.drafts
        await service2.delete(case_id)
    finally:
        await database2.close()
