"""Community-report lookups shared by the phone, UPI and link tools."""

import logging

from app.core.identifiers import ReportKind
from app.tools.base import ToolContext

logger = logging.getLogger(__name__)


async def report_finding(ctx: ToolContext, kind: ReportKind, value: str) -> tuple[str, dict]:
    """(sentence for the summary, data). The sentence is empty when there is nothing to say.

    Below `report_min_reporters` the count is shown as unconfirmed, so one or two people can't
    get an innocent number flagged."""
    if ctx.reports is None:
        return "", {}
    try:
        s = await ctx.reports.lookup(kind, value)
    except Exception as exc:
        logger.warning("report lookup failed", extra={"error": repr(exc)})
        return "", {"reports_error": True}
    data = {
        "reporters": s.reporters,
        "reported": s.reporters >= ctx.report_min_reporters,
        "reported_scam_type": s.top_scam_type,
        "last_reported": s.last_reported.date().isoformat() if s.last_reported else None,
    }
    if s.reporters == 0:
        return "No Kavach users have reported it.", data
    people = f"{s.reporters} Kavach user{'s' if s.reporters > 1 else ''}"
    if data["reported"]:
        kind_note = f" as {s.top_scam_type.replace('_', ' ')}" if s.top_scam_type else ""
        return f"Reported as a scam by {people}{kind_note} (last on {data['last_reported']}).", data
    return f"{people} reported it (too few reports to be confirmed).", data
