"""detect_pressure_tactics: LLM check for the manipulation tricks scammers use.

The model must quote the exact words from the message for every tactic it reports; quotes that
don't actually appear in the message are dropped, so the evidence can always be verified.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.agent.prompts import PRESSURE_SYSTEM, wrap_untrusted
from app.core.llm import LLMClient
from app.tools.base import ToolResult

NAME = "detect_pressure_tactics"

Tactic = Literal[
    "urgency",
    "threat",
    "secrecy",
    "authority_impersonation",
    "too_good_to_be_true",
    "request_sensitive_info",
    "payment_request",
    "suspicious_link_request",
]


class FoundTactic(BaseModel):
    tactic: Tactic
    quote: str = Field(description="Exact words copied from the message that show this tactic")


class PressureAnalysis(BaseModel):
    tactics: list[FoundTactic]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


async def detect_pressure_tactics(text: str, llm: LLMClient) -> ToolResult:
    analysis = await llm.complete_json(PRESSURE_SYSTEM, wrap_untrusted(text), PressureAnalysis)
    haystack = _norm(text)
    verified = [t for t in analysis.tactics if t.quote.strip() and _norm(t.quote) in haystack]
    dropped = len(analysis.tactics) - len(verified)

    if verified:
        summary = "Pressure tactics found: " + "; ".join(
            f'{t.tactic.replace("_", " ")} ("{t.quote.strip()}")' for t in verified
        )
    else:
        summary = "No pressure tactics found in the message"
    return ToolResult(
        tool=NAME,
        input="message",
        ok=True,
        summary=summary,
        data={"tactics": [t.model_dump() for t in verified], "unverified_dropped": dropped},
    )
