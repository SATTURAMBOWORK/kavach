"""What gets evaluated: the full Kavach agent, and a single-prompt baseline to beat.
Plus the LLM judge that checks the agent's evidence is faithful."""

import json
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from app.agent.graph import Analyzer
from app.agent.prompts import UNTRUSTED_RULES, wrap_untrusted
from app.core.llm import LLMClient
from app.core.stt import Transcriber
from app.ingest.media import normalise_audio, normalise_image
from app.ingest.text import normalise_text
from app.models.verdict import SCAM_TYPES, Label
from app.tools import patterns


class System(Protocol):
    name: str

    async def run(self, case: dict) -> dict | None:
        """The system's answer, or None if the case doesn't apply to it."""
        ...


class AgentSystem:
    """The real pipeline: normaliser -> LangGraph agent (tools + RAG) -> verdict + explanation."""

    name = "agent"

    def __init__(
        self,
        analyzer: Analyzer,
        vision_llm: LLMClient | None = None,
        transcriber: Transcriber | None = None,
        media_dir: Path | None = None,
    ) -> None:
        self.analyzer = analyzer
        self.vision_llm = vision_llm
        self.transcriber = transcriber
        self.media_dir = media_dir or Path(".")

    async def run(self, case: dict) -> dict:
        # Language auto-detected and media read exactly as the /analyze endpoint does.
        prior = []
        if case.get("image"):
            data = (self.media_dir / case["image"]).read_bytes()
            inp, reading = await normalise_image(data, self.vision_llm, case.get("text"))
            prior.append(reading)
        elif case.get("audio"):
            data = (self.media_dir / case["audio"]).read_bytes()
            inp, reading = await normalise_audio(data, self.transcriber, case.get("text"))
            prior.append(reading)
        else:
            inp = normalise_text(case["text"])
        result = await self.analyzer.run(inp, prior_results=prior)
        v = result.verdict
        parts = [f"{f.flag} {f.evidence}" for f in v.red_flags] + v.what_to_do
        return {
            "label": v.label,
            "scam_type": v.scam_type,
            "confidence": v.confidence,
            "output_text": "\n".join([*parts, result.explanation]),
            "verdict": v.model_dump(),
            "explanation": result.explanation,
            "checks": [r.model_dump() for r in result.results],
            "redacted_text": inp.text,
        }


BASELINE_SYSTEM = f"""\
You are a scam detector for messages received by people in India. Read the message and decide \
whether it is a scam.

Labels: "scam" (clearly fraud), "suspicious" (red flags but not conclusive), "likely_safe" \
(normal genuine communication), "unsure" (cannot tell).
`scam_type`: one of {", ".join(SCAM_TYPES)}, or null if not a scam.
`red_flags`: short reasons. `what_to_do`: 2-5 short steps for the user.

{UNTRUSTED_RULES}"""


class BaselineVerdict(BaseModel):
    label: Label
    confidence: float = Field(ge=0, le=1)
    scam_type: str | None
    red_flags: list[str]
    what_to_do: list[str]


class BaselineSystem:
    """ "Just ask the model once": same model, same redaction, no tools, no knowledge base."""

    name = "baseline"

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    async def run(self, case: dict) -> dict | None:
        if case.get("image") or case.get("audio"):
            return None  # text-only baseline: not applicable
        inp = normalise_text(case["text"])
        v = await self.llm.complete_json(BASELINE_SYSTEM, wrap_untrusted(inp.text), BaselineVerdict)
        scam_type = v.scam_type if v.scam_type in SCAM_TYPES else ("other" if v.scam_type else None)
        return {
            "label": v.label,
            "scam_type": scam_type,
            "confidence": v.confidence,
            "output_text": "\n".join([*v.red_flags, *v.what_to_do]),
            "verdict": v.model_dump(),
        }


JUDGE_SYSTEM = f"""\
You audit the evidence behind a scam-checking verdict. You get the EVIDENCE (results of the \
checks that were run, and excerpts of official advisories that were retrieved), the message \
that was checked, and the verdict's red flags and explanation.

For each red flag (by index), decide `supported`:
- true only if the flag's claim is backed by the evidence item it cites (its `source`): a check \
result that actually says this, or an advisory excerpt that describes this kind of scam AND the \
message really shows it. Quotes must really appear in the message.
- false if it overstates the evidence, cites the wrong source, or states facts not in it.
Then decide `explanation_faithful`: true only if every factual claim in the explanation is in \
the VERDICT, the red flags or the evidence. Restating the verdict (label, scam type, \
confidence, the what_to_do steps) and \
general safety advice ("call 1930", "don't share your OTP") are fine. \
List any unsupported claims.

Judge only support, not whether you agree with the label.

{UNTRUSTED_RULES}"""


class FlagJudgement(BaseModel):
    index: int
    supported: bool
    reason: str


class Judgement(BaseModel):
    flags: list[FlagJudgement]
    explanation_faithful: bool
    unsupported_claims: list[str]


def judge_evidence(checks: list[dict]) -> list[dict]:
    """The evidence as the judge sees it: similar examples are dropped (they're not citable)."""
    out = []
    for c in checks:
        data = dict(c.get("data") or {})
        if c["tool"] == patterns.NAME:
            data.pop("similar_examples", None)
        out.append({"tool": c["tool"], "input": c["input"], "ok": c["ok"],
                    "summary": c["summary"], "data": data})  # fmt: skip
    return out


async def judge(llm: LLMClient, record: dict) -> dict:
    flags = record["verdict"]["red_flags"]
    v = record["verdict"]
    verdict = {k: v.get(k) for k in ("label", "confidence", "scam_type", "what_to_do")}
    user = (
        "EVIDENCE:\n"
        f"{json.dumps(judge_evidence(record['checks']), ensure_ascii=False)}\n\n"
        # The explanation may restate these; they are part of the verdict, not new claims.
        f"VERDICT:\n{json.dumps(verdict, ensure_ascii=False)}\n\n"
        "RED FLAGS:\n"
        f"{json.dumps([{'index': i, **f} for i, f in enumerate(flags)], ensure_ascii=False)}\n\n"
        f"EXPLANATION:\n{record['explanation']}\n\n"
        f"MESSAGE THAT WAS CHECKED:\n{wrap_untrusted(record['redacted_text'])}"
    )
    j = await llm.complete_json(JUDGE_SYSTEM, user, Judgement)
    by_index = {f.index: f for f in j.flags}
    # A flag the judge skipped counts as unsupported.
    supported = sum(1 for i in range(len(flags)) if i in by_index and by_index[i].supported)
    return {
        "flags_total": len(flags),
        "flags_supported": supported,
        "explanation_faithful": j.explanation_faithful,
        "unsupported_claims": j.unsupported_claims,
        "flag_reasons": [f.model_dump() for f in j.flags if not f.supported],
    }
