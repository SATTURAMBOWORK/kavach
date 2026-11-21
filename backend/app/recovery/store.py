"""Recovery cases in Postgres: one JSON row per case, so a user can close the app (or the server
can restart) and carry on later.

- Optimistic locking (`version`): two answers sent at once can't silently overwrite each other.
- Cases are kept for `retention_days` and then purged; reads ignore older cases even before the
  purge runs. Users can also delete their case at any time.
- The case ID is the only key, so it must stay secret (it is a random UUID chosen at /analyze).
"""

import asyncio
import json
from typing import Protocol
from uuid import UUID

from app.core.db import Database
from app.recovery.models import RecoveryCase

SCHEMA = """
CREATE TABLE IF NOT EXISTS recovery_cases (
    case_id     uuid PRIMARY KEY,
    data        jsonb NOT NULL,
    version     integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS recovery_cases_created ON recovery_cases (created_at);
"""


class CaseExists(Exception):
    pass


class CaseConflict(Exception):
    """The case changed since it was read (another request got there first)."""


class CaseStore(Protocol):
    async def create(self, case: RecoveryCase) -> None: ...
    async def get(self, case_id: UUID) -> RecoveryCase | None: ...
    async def save(self, case: RecoveryCase) -> None: ...
    async def delete(self, case_id: UUID) -> bool: ...


class RecoveryStore:
    def __init__(self, db: Database, retention_days: int = 30) -> None:
        self._db = db
        self._retention_days = retention_days
        self._ready_done = False
        self._lock = asyncio.Lock()

    async def _ready(self):
        pool = await self._db.pool()
        if not self._ready_done:
            async with self._lock:
                if not self._ready_done:
                    await pool.execute(SCHEMA)
                    self._ready_done = True
        return pool

    async def create(self, case: RecoveryCase) -> None:
        pool = await self._ready()
        # An expired case with the same ID is replaced rather than resurrected.
        inserted = await pool.fetchval(
            "INSERT INTO recovery_cases (case_id, data, created_at) VALUES ($1, $2::jsonb, $3) "
            "ON CONFLICT (case_id) DO UPDATE SET data = EXCLUDED.data, version = 0, "
            "created_at = EXCLUDED.created_at, updated_at = now() "
            "WHERE recovery_cases.created_at <= now() - make_interval(days => $4) "
            "RETURNING case_id",
            case.case_id,
            case.model_dump_json(),
            case.created_at,
            self._retention_days,
        )
        if inserted is None:
            raise CaseExists(str(case.case_id))
        case.version = 0

    async def get(self, case_id: UUID) -> RecoveryCase | None:
        pool = await self._ready()
        row = await pool.fetchrow(
            "SELECT data, version FROM recovery_cases WHERE case_id = $1 "
            "AND created_at > now() - make_interval(days => $2)",
            case_id,
            self._retention_days,
        )
        if row is None:
            return None
        case = RecoveryCase.model_validate(json.loads(row["data"]))
        case.version = row["version"]
        return case

    async def save(self, case: RecoveryCase) -> None:
        pool = await self._ready()
        updated = await pool.fetchval(
            "UPDATE recovery_cases SET data = $2::jsonb, version = version + 1, updated_at = now() "
            "WHERE case_id = $1 AND version = $3 RETURNING version",
            case.case_id,
            case.model_dump_json(),
            case.version,
        )
        if updated is None:
            raise CaseConflict(str(case.case_id))
        case.version = updated

    async def delete(self, case_id: UUID) -> bool:
        pool = await self._ready()
        deleted = await pool.fetchval(
            "DELETE FROM recovery_cases WHERE case_id = $1 RETURNING case_id", case_id
        )
        return deleted is not None

    async def purge_expired(self) -> int:
        pool = await self._ready()
        result = await pool.execute(
            "DELETE FROM recovery_cases WHERE created_at <= now() - make_interval(days => $1)",
            self._retention_days,
        )
        return int(result.split()[-1])
