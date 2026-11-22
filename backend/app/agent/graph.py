"""The analyse flow as a LangGraph graph:

    classify_intent -> plan_checks -> run_tools -> retrieve_patterns -> decide_verdict -> explain
    classify_intent --(already lost money / shared details)--> recovery_handoff

Tool selection is rule-based on the extracted entities rather than left to the LLM: it is cheaper,
predictable, and scammer-written text can't talk the agent into calling (or skipping) a tool.
`run_tools` still loops — results can schedule follow-up checks (a short link's real destination
gets its own domain checks) — under a hard cap on total tool calls.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal, TypedDict
from urllib.parse import urlsplit

from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.agent.prompts import EXPLAIN_SYSTEM, INTENT_SYSTEM, VERDICT_SYSTEM, wrap_untrusted
from app.core import telemetry
from app.core.identifiers import url_host
from app.core.llm import LLMError
from app.models.inputs import NormalisedInput
from app.models.verdict import SCAM_TYPES, Intent, Label, RedFlag, Verdict
from app.recovery.guidance import immediate_steps
from app.recovery.models import CaseDetails
from app.tools import (
    domain_age,
    expand_url,
    injection,
    lookalike,
    patterns,
    phone,
    pressure,
    upi,
)
from app.tools import url_reputation as url_reputation_tool
from app.tools.base import ToolContext, ToolResult, registrable_domain
from app.tools.known_domains import URL_SHORTENERS
from app.tools.patterns import Retriever

logger = logging.getLogger(__name__)

Call = tuple[str, str]  # (tool name, argument)

_LANGUAGE_NAMES = {"en": "English", "hi": "Hindi (Devanagari script)"}

_DEFAULT_STEPS = {
    "en": [
        "Do not click links, pay money or share OTP/PIN until you are sure.",
        "Check by calling the official number on your card or the official website.",
        "If you have already lost money, call 1930 or visit cybercrime.gov.in right away.",
    ],
    "hi": [
        "जब तक पक्का न हो, लिंक पर क्लिक न करें, पैसे न भेजें और OTP/PIN न बताएं।",
        "अपने कार्ड पर लिखे आधिकारिक नंबर या आधिकारिक वेबसाइट से जांच करें।",
        "अगर पैसे कट गए हैं, तो तुरंत 1930 पर कॉल करें या cybercrime.gov.in पर जाएं।",
    ],
}


_RECOVERY_EXPLANATION = {
    "en": "It sounds like you have already lost money or shared details. Act now: call 1930 "
    "(National Cyber Crime Helpline) and your bank's official number. The sooner you report, the "
    "better the chance of stopping the money. Kavach's recovery mode can then help you prepare "
    "the complaint and the letter to your bank.",
    "hi": "लगता है कि आपके पैसे जा चुके हैं या आपने कोई जानकारी दे दी है। तुरंत कदम उठाएं: 1930 "
    "(राष्ट्रीय साइबर अपराध हेल्पलाइन) और अपने बैंक के आधिकारिक नंबर पर कॉल करें। जितनी जल्दी शिकायत "
    "करेंगे, पैसे रुकने की संभावना उतनी ज़्यादा है। इसके बाद Kavach का रिकवरी मोड शिकायत और बैंक को "
    "पत्र तैयार करने में मदद करेगा।",
}


class IntentDecision(BaseModel):
    intent: Intent


class VerdictDraft(BaseModel):
    label: Label
    confidence: float = Field(ge=0, le=1)
    scam_type: str | None
    red_flags: list[RedFlag]
    what_to_do: list[str]


class Explanation(BaseModel):
    explanation: str


class AgentState(TypedDict, total=False):
    input: NormalisedInput
    intent: Intent
    plan: list[Call]
    results: list[ToolResult]
    verdict: Verdict
    explanation: str


@dataclass
class AnalysisResult:
    intent: Intent
    verdict: Verdict
    explanation: str
    results: list[ToolResult]


@dataclass
class AnalysisEvent:
    """One progress event from `Analyzer.stream`."""

    kind: Literal["step", "verdict", "explanation_delta", "done"]
    step: str | None = None
    text: str | None = None
    result: AnalysisResult | None = None


# Added to EXPLAIN_SYSTEM when the explanation is streamed as plain text instead of JSON.
_PLAIN_TEXT = "\n\nWrite only the explanation itself: plain sentences, no JSON, no headings."


def plan_checks_for(inp: NormalisedInput, url_reputation: bool = False) -> list[Call]:
    """Which tools to run, most important first. The caller enforces the call budget.
    `url_reputation`: a link-reputation provider or the community-reports store is configured.
    Phone numbers and UPI IDs are always checked (offline, plus reports if available)."""
    calls: list[Call] = [(pressure.NAME, "message")]
    if injection.find_injection(inp.text):
        # Only listed when found: "no AI-directed text" is not worth showing ordinary users.
        calls.append((injection.NAME, "message"))
    for url in inp.entities.urls:
        host = urlsplit(url if "://" in url else "http://" + url).hostname or ""
        if registrable_domain(host) in URL_SHORTENERS:
            calls.append((expand_url.NAME, url))
    for domain in inp.entities.domains:
        if registrable_domain(domain) in URL_SHORTENERS:
            continue
        calls.append((lookalike.NAME, domain))
        if not lookalike.is_trusted_domain(domain):
            calls.append((domain_age.NAME, domain))
    if url_reputation:
        for url in inp.entities.urls:
            host = url_host(url) or ""
            if registrable_domain(host) not in URL_SHORTENERS and not lookalike.is_trusted_domain(
                host
            ):
                calls.append((url_reputation_tool.NAME, url))
    calls += [(upi.NAME, u) for u in inp.entities.upi_ids]
    calls += [(phone.NAME, n) for n in inp.entities.phone_numbers]
    return calls


def follow_ups(result: ToolResult, url_reputation: bool = False) -> list[Call]:
    """Checks triggered by another tool's result."""
    if result.tool == expand_url.NAME and result.ok and result.data.get("redirected"):
        final = result.data.get("final_domain")
        if final and registrable_domain(final) not in URL_SHORTENERS:
            calls = [(lookalike.NAME, final)]
            if not lookalike.is_trusted_domain(final):
                calls.append((domain_age.NAME, final))
                if url_reputation and result.data.get("final_url"):
                    calls.append((url_reputation_tool.NAME, result.data["final_url"]))
            return calls
    return []


_SIGNAL_FLAGS = {
    "en": {
        injection.NAME: "The message tries to trick AI checkers",
        lookalike.NAME: "The website imitates an official one",
        url_reputation_tool.NAME: "The link is listed as dangerous",
        upi.NAME: "This UPI ID has been reported as a scam",
        phone.NAME: "This number has been reported as a scam",
    },
    "hi": {
        injection.NAME: "संदेश AI जांच को धोखा देने की कोशिश करता है",
        lookalike.NAME: "वेबसाइट किसी आधिकारिक वेबसाइट की नकल है",
        url_reputation_tool.NAME: "यह लिंक खतरनाक के रूप में दर्ज है",
        upi.NAME: "इस UPI ID की धोखाधड़ी के रूप में शिकायत हुई है",
        phone.NAME: "इस नंबर की धोखाधड़ी के रूप में शिकायत हुई है",
    },
}


def hard_signals(results: list[ToolResult]) -> list[ToolResult]:
    """Successful checks whose finding is decided in code and is never true of a genuine
    message: an AI-directed instruction, a lookalike of an official domain, a blocklisted link,
    or a number/UPI ID that several different people reported."""
    out = []
    for r in results:
        if not r.ok:
            continue
        d = r.data
        if (
            (r.tool == injection.NAME and d.get("detected"))
            or (r.tool == lookalike.NAME and d.get("suspicious"))
            or (r.tool == url_reputation_tool.NAME and d.get("flagged"))
            or (r.tool in (upi.NAME, phone.NAME) and d.get("reported"))
        ):
            out.append(r)
    return out


def finalise_verdict(
    draft: VerdictDraft, results: list[ToolResult], language: str, min_confidence: float
) -> Verdict:
    """Enforce the product rules on the model's draft instead of trusting it to follow them."""
    # Valid sources: a tool that ran successfully, or an advisory the knowledge base returned.
    valid_sources = {r.tool for r in results if r.ok} | {
        a["source_url"]
        for r in results
        if r.tool == patterns.NAME and r.ok
        for a in r.data.get("advisories", [])
    }
    flags = [f for f in draft.red_flags if f.source in valid_sources and f.evidence.strip()]
    if len(flags) < len(draft.red_flags):
        logger.info(
            "dropped unsupported red flags", extra={"dropped": len(draft.red_flags) - len(flags)}
        )

    scam_type = draft.scam_type
    if scam_type is not None and scam_type not in SCAM_TYPES:
        scam_type = "other"

    label = draft.label
    confidence = draft.confidence
    if label in ("scam", "suspicious") and not flags:
        label = "unsure"  # a scam verdict with no evidence isn't allowed
    if confidence < min_confidence:
        label = "unsure"

    # The reverse rule: some findings are facts checked in code, not opinions. If one is present,
    # the message can't be "likely safe" or "unsure", whatever the model wrote. This is the
    # backstop if a message manages to talk the model into calling it safe.
    signals = hard_signals(results)
    if signals and label in ("likely_safe", "unsure"):
        logger.info(
            "verdict raised by hard signals",
            extra={"from": label, "signals": [r.tool for r in signals]},
        )
        label = "suspicious"
        # The model's confidence was in a different label; use a modest one of our own.
        confidence = max(min_confidence, 0.6)
        cited = {f.source for f in flags}
        for r in signals:
            if r.tool not in cited:
                cited.add(r.tool)
                flags.append(
                    RedFlag(flag=_SIGNAL_FLAGS[language][r.tool], evidence=r.summary, source=r.tool)
                )

    return Verdict(
        label=label,
        confidence=round(confidence, 2),
        scam_type=scam_type if label in ("scam", "suspicious", "unsure") else None,
        red_flags=flags,
        what_to_do=[s for s in draft.what_to_do if s.strip()][:5] or _DEFAULT_STEPS[language],
        language=language,
    )


class Analyzer:
    def __init__(
        self,
        ctx: ToolContext,
        *,
        max_tool_calls: int = 8,
        tool_timeout: float = 8.0,
        llm_timeout: float = 30.0,
        min_confidence: float = 0.55,
        retriever: Retriever | None = None,
        rag_top_k: int = 3,
        rag_min_similarity: float = 0.25,
        rag_min_similarity_advisory: float = 0.20,
    ) -> None:
        self.ctx = ctx
        self.max_tool_calls = max_tool_calls
        self.tool_timeout = tool_timeout
        self.llm_timeout = llm_timeout
        self.min_confidence = min_confidence
        self.retriever = retriever
        self.rag_top_k = rag_top_k
        self.rag_min_similarity = rag_min_similarity
        self.rag_min_similarity_advisory = rag_min_similarity_advisory
        self.graph = self._build()

    async def run(
        self, inp: NormalisedInput, prior_results: list[ToolResult] | None = None
    ) -> AnalysisResult:
        """`prior_results`: checks already done before the agent, e.g. reading a screenshot."""
        state = await self.graph.ainvoke({"input": inp, "results": list(prior_results or [])})
        return AnalysisResult(
            intent=state["intent"],
            verdict=state["verdict"],
            explanation=state["explanation"],
            results=state["results"],
        )

    async def stream(
        self, inp: NormalisedInput, prior_results: list[ToolResult] | None = None
    ) -> AsyncIterator[AnalysisEvent]:
        """Like `run`, but reports progress: each finished step, the verdict as soon as it is
        decided, then the explanation piece by piece, then the complete result."""
        state: dict[str, Any] = {"input": inp, "results": list(prior_results or [])}
        async for mode, chunk in self.graph.astream(
            dict(state),
            config={"configurable": {"stream_explanation": True}},
            stream_mode=["updates", "custom"],
        ):
            if mode == "custom":
                if "explanation_delta" in chunk:
                    yield AnalysisEvent("explanation_delta", text=chunk["explanation_delta"])
                continue
            for node, update in chunk.items():
                state.update(update or {})
                yield AnalysisEvent("step", step=node)
                if node in ("decide_verdict", "recovery_handoff"):
                    yield AnalysisEvent("verdict", result=self._result(state, explanation=""))
        yield AnalysisEvent("done", result=self._result(state))

    @staticmethod
    def _result(state: dict[str, Any], explanation: str | None = None) -> AnalysisResult:
        return AnalysisResult(
            intent=state["intent"],
            verdict=state["verdict"],
            explanation=state.get("explanation", "") if explanation is None else explanation,
            results=state.get("results", []),
        )

    def _build(self):
        g = StateGraph(AgentState)
        g.add_node("classify_intent", self.classify_intent)
        g.add_node("plan_checks", self.plan_checks)
        g.add_node("run_tools", self.run_tools)
        g.add_node("retrieve_patterns", self.retrieve_patterns)
        g.add_node("decide_verdict", self.decide_verdict)
        g.add_node("explain", self.explain)
        g.add_edge(START, "classify_intent")
        g.add_node("recovery_handoff", self.recovery_handoff)
        g.add_conditional_edges(
            "classify_intent",
            lambda s: "recovery_handoff" if s["intent"] == "recovery" else "plan_checks",
        )
        g.add_edge("recovery_handoff", END)
        g.add_edge("plan_checks", "run_tools")
        g.add_edge("run_tools", "retrieve_patterns")
        g.add_edge("retrieve_patterns", "decide_verdict")
        g.add_edge("decide_verdict", "explain")
        g.add_edge("explain", END)
        return g.compile()

    # --- nodes ---

    async def recovery_handoff(self, state: AgentState) -> AgentState:
        """The user describes having been defrauded: judging their own description as a "scam
        message" is meaningless (it would usually come out "likely safe"). Give the urgent
        steps instead, and point to recovery mode. Rule-based: no further model calls."""
        lang = state["input"].language
        verdict = Verdict(
            label="unsure",
            confidence=0.0,
            scam_type=None,
            red_flags=[],
            what_to_do=immediate_steps(CaseDetails(), lang)[:3],
            language=lang,
        )
        return {"verdict": verdict, "explanation": _RECOVERY_EXPLANATION[lang]}

    async def classify_intent(self, state: AgentState) -> AgentState:
        # Recovery mode is built in Phase 7; for now the intent is reported so the UI can offer it.
        decision = await self.ctx.llm.complete_json(
            INTENT_SYSTEM, wrap_untrusted(state["input"].text), IntentDecision
        )
        return {"intent": decision.intent}

    @property
    def _url_reputation_enabled(self) -> bool:
        return bool(self.ctx.url_checkers) or self.ctx.reports is not None

    async def plan_checks(self, state: AgentState) -> AgentState:
        plan = plan_checks_for(state["input"], url_reputation=self._url_reputation_enabled)
        return {"plan": plan}

    async def run_tools(self, state: AgentState) -> AgentState:
        queue = list(state["plan"])
        seen: set[Call] = set()
        prior = state.get("results", [])
        results: list[ToolResult] = []
        while queue and len(results) < self.max_tool_calls:
            batch: list[Call] = []
            while queue and len(results) + len(batch) < self.max_tool_calls:
                call = queue.pop(0)
                if call not in seen:
                    seen.add(call)
                    batch.append(call)
            done = await asyncio.gather(*(self._run_one(c, state["input"]) for c in batch))
            results.extend(done)
            for r in done:
                queue.extend(follow_ups(r, self._url_reputation_enabled))
        if queue:
            logger.info("tool budget reached", extra={"skipped": len(queue)})
        return {"results": [*prior, *results]}

    async def retrieve_patterns(self, state: AgentState) -> AgentState:
        if self.retriever is None:
            return {}  # knowledge base not configured
        try:
            async with telemetry.span(patterns.NAME), asyncio.timeout(self.tool_timeout):
                result = await patterns.search_scam_patterns(
                    state["input"].text,
                    self.retriever,
                    k=self.rag_top_k,
                    min_similarity=self.rag_min_similarity,
                    min_similarity_advisory=self.rag_min_similarity_advisory,
                )
        except Exception as exc:
            logger.warning("knowledge base search failed", extra={"error": repr(exc)})
            result = ToolResult(
                tool=patterns.NAME,
                input="message",
                ok=False,
                summary="Knowledge base search failed",
                error=repr(exc),
            )
        return {"results": [*state["results"], result]}

    async def decide_verdict(self, state: AgentState) -> AgentState:
        inp = state["input"]
        results = state["results"]
        user = (
            f"Write the verdict in: {_LANGUAGE_NAMES[inp.language]}\n\n"
            f"Entities extracted from the message:\n{inp.entities.model_dump_json()}\n\n"
            f"Sensitive items redacted before analysis: {json.dumps(inp.redactions)}\n\n"
            "TOOL RESULTS (the only evidence you may cite):\n"
            f"{json.dumps([r.model_dump() for r in results], ensure_ascii=False)}\n\n"
            f"{wrap_untrusted(inp.text)}"
        )
        draft = await self.ctx.llm.complete_json(VERDICT_SYSTEM, user, VerdictDraft)
        return {"verdict": finalise_verdict(draft, results, inp.language, self.min_confidence)}

    async def explain(self, state: AgentState, config: RunnableConfig) -> AgentState:
        verdict = state["verdict"]
        user = (
            f"Language: {_LANGUAGE_NAMES[verdict.language]}\n\n"
            f"Verdict:\n{verdict.model_dump_json()}"
        )
        text = ""
        streaming = (config.get("configurable") or {}).get("stream_explanation")
        if streaming and hasattr(self.ctx.llm, "stream_text"):
            # Sent to the client word by word (see `stream`). Same prompt, as plain text.
            writer = get_stream_writer()
            parts: list[str] = []
            try:
                async for piece in self.ctx.llm.stream_text(EXPLAIN_SYSTEM + _PLAIN_TEXT, user):
                    parts.append(piece)
                    writer({"explanation_delta": piece})
            except LLMError:
                logger.warning("explain stream failed", extra={"received": bool(parts)})
            text = "".join(parts).strip()
        if not text:
            try:
                out = await self.ctx.llm.complete_json(EXPLAIN_SYSTEM, user, Explanation)
                text = out.explanation.strip()
            except LLMError:
                logger.warning("explain failed, using fallback text")
        return {"explanation": text or "; ".join(f.flag for f in verdict.red_flags)}

    # --- helpers ---

    async def _run_one(self, call: Call, inp: NormalisedInput) -> ToolResult:
        async with telemetry.span(call[0]) as s:
            result = await self._run_tool(call, inp)
            s.ok = result.ok
        return result

    async def _run_tool(self, call: Call, inp: NormalisedInput) -> ToolResult:
        name, arg = call
        try:
            if name == injection.NAME:
                return injection.detect_prompt_injection(inp.text)
            if name == pressure.NAME:
                async with asyncio.timeout(self.llm_timeout):
                    return await pressure.detect_pressure_tactics(inp.text, self.ctx.llm)
            async with asyncio.timeout(self.tool_timeout):
                if name == lookalike.NAME:
                    return await lookalike.check_lookalike_domain(arg)
                if name == domain_age.NAME:
                    return await domain_age.get_domain_age(arg, self.ctx)
                if name == expand_url.NAME:
                    return await expand_url.expand_short_url(arg, self.ctx)
                if name == url_reputation_tool.NAME:
                    return await url_reputation_tool.check_url_reputation(arg, self.ctx)
                if name == upi.NAME:
                    return await upi.check_upi_handle(arg, self.ctx)
                if name == phone.NAME:
                    return await phone.check_phone_number(arg, self.ctx)
            raise ValueError(f"unknown tool {name}")
        except Exception as exc:
            # Errors become results, so the verdict step sees that the check couldn't be done.
            kind = "timed out" if isinstance(exc, TimeoutError) else "failed"
            logger.warning("tool error", extra={"tool": name, "error": repr(exc)})
            return ToolResult(
                tool=name, input=arg, ok=False, summary=f"Check {kind}", error=repr(exc)
            )
