"""An offline stand-in for the LLM (`LLM_FAKE=true`), for load tests and demos without a key.

It answers each of Kavach's prompts with simple keyword rules and a fixed delay, so a load test
measures Kavach itself (the API, the tools, Postgres, Redis) without spending the free daily
token budget. Its verdicts are crude: never use it to judge accuracy. It records call timings but
no token counts, so it never affects the daily-budget figure on the stats dashboard.
"""

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from typing import TypeVar

from pydantic import BaseModel

from app.core import telemetry
from app.core.llm import LLMError

T = TypeVar("T", bound=BaseModel)

_TACTICS = {
    "urgency": r"\b(?:urgent(?:ly)?|immediately|within \d+ hours?|today|now)\b",
    "threat": r"\b(?:block(?:ed)?|suspend(?:ed)?|arrest|legal action|penalty|fine)\b",
    "too_good_to_be_true": r"\b(?:won|winner|prize|lottery|cashback|reward|earn)\b",
    "request_sensitive_info": r"\b(?:otp|pin|cvv|password|kyc)\b",
    "payment_request": r"\b(?:pay|transfer|deposit|fee)\b",
    "suspicious_link_request": r"\b(?:click|download|apk|link)\b",
}
_RECOVERY = re.compile(r"(?i)\b(?:i (?:paid|lost|sent|shared|gave|transferred)|money (?:was )?"
                       r"(?:debited|deducted|gone))\b")  # fmt: skip
_STREAMED = ["This is an offline ", "test answer. ", "Kavach's AI model ", "is not in use."]
_UNTRUSTED = re.compile(r"<untrusted_message>\n(.*)\n</untrusted_message>", re.S)


def _message(user: str) -> str:
    m = _UNTRUSTED.search(user)
    return m.group(1) if m else user


def _concerning(result: dict) -> bool:
    d = result.get("data") or {}
    return bool(
        result.get("ok")
        and (
            d.get("tactics")
            or d.get("suspicious")
            or d.get("young")
            or d.get("flagged")
            or d.get("reported")
            or d.get("detected")
        )
    )


class FakeLLM:
    def __init__(self, latency: float = 0.4, model: str = "fake") -> None:
        self._latency = latency
        self._model = model

    async def complete_json(self, system: str, user: str, schema: type[T], images=None) -> T:
        start = time.time()
        await asyncio.sleep(self._latency)
        value = self._answer(schema.__name__, user)
        # Timing only: made-up token counts would pollute the real daily-budget figure.
        telemetry.record(
            telemetry.Observation(
                kind="generation",
                name=schema.__name__,
                start=start,
                end=time.time(),
                model=self._model,
            )  # fmt: skip
        )
        return schema.model_validate(value)

    async def stream_text(self, system: str, user: str) -> AsyncIterator[str]:
        await asyncio.sleep(self._latency / 2)
        for piece in _STREAMED:
            await asyncio.sleep(0.01)
            yield piece

    def _answer(self, schema: str, user: str) -> dict:
        text = _message(user)
        if schema == "IntentDecision":
            return {"intent": "recovery" if _RECOVERY.search(text) else "analyse"}
        if schema == "PressureAnalysis":
            tactics = []
            for tactic, pattern in _TACTICS.items():
                m = re.search(pattern, text, re.I)
                if m:
                    tactics.append({"tactic": tactic, "quote": m.group(0)})
            return {"tactics": tactics}
        if schema == "VerdictDraft":
            results = []
            marker = "TOOL RESULTS (the only evidence you may cite):\n"
            if marker in user:
                try:
                    results = json.loads(user.split(marker, 1)[1].split("\n", 1)[0])
                except ValueError:
                    results = []
            flags = [
                {"flag": f"Finding from {r['tool']}", "evidence": r["summary"], "source": r["tool"]}
                for r in results
                if _concerning(r)
            ]
            label = "scam" if len(flags) >= 2 else "suspicious" if flags else "likely_safe"
            return {
                "label": label,
                "confidence": 0.8,
                "scam_type": "other" if flags else None,
                "red_flags": flags,
                "what_to_do": ["Do not click links or share OTPs (offline test answer)."],
            }
        if schema == "Explanation":
            return {"explanation": "This is an offline test answer. Kavach's AI is not in use."}
        if schema == "InvestigationPlan":
            # Offline: never contacts the links. Keeps load tests free of outside calls.
            return {"reason": "Offline test mode: no extra checks.", "steps": []}
        if schema == "ScreenshotReading":
            return {
                "visible_text": "Offline test: the screenshot was not read.",
                "kind": "other",
                "description": "Offline test mode.",
                "observations": [],
            }
        # Anything else (e.g. recovery extraction) falls back to Kavach's rule-based path.
        raise LLMError(f"fake LLM has no answer for {schema}")
