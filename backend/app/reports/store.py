"""Community reports: users flag a phone number, UPI ID or link as a scammer's.

Kept deliberately minimal, because reports are unverified and could be used to smear an innocent
number:
- Values are stored in canonical form (see app.core.identifiers); nothing else about the scam.
  No free-text notes, which would invite personal data.
- Reporters are identified only by a salted hash of their IP address, used to drop duplicates
  and to count *distinct* reporters. The salt is random and lives in the database.
- Lookups only look back `window_days`, and the tools only treat a value as reported once
  several distinct people have reported it.
"""

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.core.db import Database
from app.core.identifiers import ReportKind

SCHEMA = """
CREATE TABLE IF NOT EXISTS scam_reports (
    id          bigserial PRIMARY KEY,
    kind        text NOT NULL CHECK (kind IN ('phone', 'upi', 'url')),
    value       text NOT NULL,
    scam_type   text,
    reporter    text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (kind, value, reporter)
);
CREATE INDEX IF NOT EXISTS scam_reports_lookup ON scam_reports (kind, value, created_at);
CREATE TABLE IF NOT EXISTS kavach_meta (key text PRIMARY KEY, value text NOT NULL);
INSERT INTO kavach_meta (key, value) VALUES ('report_salt', gen_random_uuid()::text)
    ON CONFLICT (key) DO NOTHING;
"""


@dataclass
class ReportSummary:
    reporters: int  # distinct reporters within the window
    last_reported: datetime | None
    top_scam_type: str | None


class ReportLookup(Protocol):
    async def lookup(self, kind: ReportKind, value: str) -> ReportSummary: ...


class ReportStore:
    def __init__(self, db: Database, window_days: int = 180) -> None:
        self._db = db
        self._window_days = window_days
        self._salt: str | None = None
        self._lock = asyncio.Lock()

    async def _ready(self):
        pool = await self._db.pool()
        if self._salt is None:
            async with self._lock:
                if self._salt is None:
                    await pool.execute(SCHEMA)
                    self._salt = await pool.fetchval(
                        "SELECT value FROM kavach_meta WHERE key = 'report_salt'"
                    )
        return pool

    def reporter_id(self, client_ip: str) -> str:
        assert self._salt is not None
        return hashlib.sha256(f"{self._salt}:{client_ip}".encode()).hexdigest()

    async def add(
        self, kind: ReportKind, value: str, scam_type: str | None, client_ip: str
    ) -> bool:
        """Record a report. False if this reporter already reported this value."""
        pool = await self._ready()
        inserted = await pool.fetchval(
            "INSERT INTO scam_reports (kind, value, scam_type, reporter) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (kind, value, reporter) DO NOTHING RETURNING id",
            kind,
            value,
            scam_type,
            self.reporter_id(client_ip),
        )
        return inserted is not None

    async def lookup(self, kind: ReportKind, value: str) -> ReportSummary:
        pool = await self._ready()
        row = await pool.fetchrow(
            "SELECT count(DISTINCT reporter) AS reporters, max(created_at) AS last_reported, "
            "mode() WITHIN GROUP (ORDER BY scam_type) AS top_scam_type "
            "FROM scam_reports WHERE kind = $1 AND value = $2 "
            "AND created_at > now() - make_interval(days => $3)",
            kind,
            value,
            self._window_days,
        )
        return ReportSummary(
            reporters=row["reporters"],
            last_reported=row["last_reported"],
            top_scam_type=row["top_scam_type"],
        )
