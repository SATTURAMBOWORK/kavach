from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

Label = Literal["scam", "suspicious", "likely_safe", "unsure"]

# Must match the keys of data/taxonomy.yaml (checked by a test).
SCAM_TYPES = (
    "fake_kyc", "digital_arrest", "task_job", "fake_courier", "upi_refund", "investment",
    "lottery", "electricity_bill", "sextortion", "loan_app", "fake_customer_care", "other",
)  # fmt: skip
Language = Literal["en", "hi"]
Intent = Literal["analyse", "recovery"]


class RedFlag(BaseModel):
    flag: str = Field(description='Short statement, e.g. "Domain registered 3 days ago"')
    evidence: str = Field(description="The tool result or quoted text that supports the flag")
    source: str | None = Field(
        description="Name of the tool that produced the evidence, or the source_url of the "
        "official advisory being cited"
    )


class Verdict(BaseModel):
    label: Label
    confidence: float = Field(ge=0, le=1)
    scam_type: str | None = Field(description="One of SCAM_TYPES, or null if not a scam")
    red_flags: list[RedFlag]
    what_to_do: list[str]
    language: Language


class CheckSummary(BaseModel):
    """One tool call, as shown to the user ("what Kavach checked")."""

    tool: str
    input: str
    ok: bool
    summary: str


class InvestigationSummary(BaseModel):
    """Shown when Kavach looked closer because its first verdict wasn't confident."""

    reason: str  # one sentence, in the user's language
    checks: list[str]  # tool names run during the investigation
    first_label: Label


class AnalyzeResponse(BaseModel):
    case_id: UUID
    intent: Intent
    verdict: Verdict
    explanation: str
    checks: list[CheckSummary]
    investigation: InvestigationSummary | None = None
