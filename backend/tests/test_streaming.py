import json

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.agent.graph import AnalysisEvent, AnalysisResult, Analyzer
from app.api.analyze import get_analyzer
from app.core.llm import LLMError, OpenAICompatibleLLM
from app.ingest.text import normalise_text
from app.main import app
from app.models.verdict import Verdict
from app.tools.base import ToolResult
from tests.conftest import FakeLLM


def sse_body(pieces: list[str]) -> bytes:
    lines = [
        # Reasoning models stream their thinking first; it must not reach the user.
        'data: {"choices":[{"delta":{"reasoning":"thinking..."}}]}',
        *(
            "data: " + json.dumps({"choices": [{"delta": {"content": p}}]}, ensure_ascii=False)
            for p in pieces
        ),
        'data: {"choices":[],"x_groq":{"usage":{}}}',
        "data: [DONE]",
    ]
    return ("\n\n".join(lines) + "\n\n").encode()


def make_llm(handler) -> OpenAICompatibleLLM:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatibleLLM(http, "https://llm.test/v1", "key", "m", attempts=2)


async def test_stream_text_yields_answer_pieces_only():
    sent = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, content=sse_body(["यह ", "धोखा ", "है।"]))

    pieces = [p async for p in make_llm(handler).stream_text("sys", "user")]
    assert pieces == ["यह ", "धोखा ", "है।"]
    assert sent["stream"] is True and "response_format" not in sent


async def test_stream_text_retries_rate_limit_before_first_piece(monkeypatch):
    monkeypatch.setattr("app.core.llm.asyncio.sleep", _no_sleep)
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "1"})
        return httpx.Response(200, content=sse_body(["ok"]))

    assert [p async for p in make_llm(handler).stream_text("s", "u")] == ["ok"]
    assert len(calls) == 2


async def test_long_rate_limit_fails_at_once_without_retrying():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, headers={"retry-after": "432"})

    llm = make_llm(handler)
    with pytest.raises(LLMError) as err:
        _ = [p async for p in llm.stream_text("s", "u")]
    assert err.value.rate_limited and len(calls) == 1
    with pytest.raises(LLMError) as err:
        await llm.complete_json("s", "u", type("M", (BaseModel,), {"__annotations__": {"x": int}}))
    assert err.value.rate_limited and len(calls) == 2


async def test_stream_text_bad_request_is_not_retried():
    with pytest.raises(LLMError, match="400"):
        _ = [
            p
            async for p in make_llm(lambda r: httpx.Response(400, text="bad")).stream_text("s", "u")
        ]


async def _no_sleep(_):
    return None


class StreamingFakeLLM(FakeLLM):
    def __init__(self, responses, pieces=None, fail=False):
        super().__init__(responses)
        self.pieces = pieces or []
        self.fail = fail

    async def stream_text(self, system, user):
        self.calls.append(("stream", system, user))
        for p in self.pieces:
            yield p
        if self.fail:
            raise LLMError("broke")


_VERDICT = {
    "label": "likely_safe",
    "confidence": 0.9,
    "scam_type": None,
    "red_flags": [],
    "what_to_do": ["Nothing to do"],
}


async def test_analyzer_stream_reports_steps_verdict_then_explanation(make_ctx):
    llm = StreamingFakeLLM(
        {
            "IntentDecision": {"intent": "analyse"},
            "PressureAnalysis": {"tactics": []},
            "VerdictDraft": _VERDICT,
        },
        pieces=["Looks ", "fine."],
    )
    events = [e async for e in Analyzer(make_ctx(llm=llm)).stream(normalise_text("hello"))]
    kinds = [e.kind for e in events]
    assert kinds.index("verdict") < kinds.index("explanation_delta") < kinds.index("done")
    assert [e.step for e in events if e.kind == "step"][:2] == ["classify_intent", "plan_checks"]
    verdict = next(e for e in events if e.kind == "verdict").result
    assert verdict.verdict.label == "likely_safe" and verdict.explanation == ""
    assert events[-1].result.explanation == "Looks fine."
    assert "Explanation" not in [c[0] for c in llm.calls]  # streamed, not asked again as JSON


async def test_stream_falls_back_to_json_when_streaming_fails(make_ctx):
    llm = StreamingFakeLLM(
        {
            "IntentDecision": {"intent": "analyse"},
            "PressureAnalysis": {"tactics": []},
            "VerdictDraft": _VERDICT,
            "Explanation": {"explanation": "From the JSON call."},
        },
        fail=True,
    )
    events = [e async for e in Analyzer(make_ctx(llm=llm)).stream(normalise_text("hello"))]
    assert events[-1].result.explanation == "From the JSON call."


async def test_run_does_not_stream(make_ctx):
    """Evals use run(); its requests (and their cache) must not change."""
    llm = StreamingFakeLLM(
        {
            "IntentDecision": {"intent": "analyse"},
            "PressureAnalysis": {"tactics": []},
            "VerdictDraft": _VERDICT,
            "Explanation": {"explanation": "JSON."},
        },
        pieces=["streamed"],
    )
    out = await Analyzer(make_ctx(llm=llm)).run(normalise_text("hello"))
    assert out.explanation == "JSON."
    assert "stream" not in [c[0] for c in llm.calls]


# --- endpoint ---


class StubStreamingAnalyzer:
    def __init__(self, fail: Exception | None = None):
        self.fail = fail

    async def stream(self, inp, prior_results=None):
        result = AnalysisResult(
            intent="analyse",
            verdict=Verdict(
                label="scam",
                confidence=0.9,
                scam_type="fake_kyc",
                red_flags=[],
                what_to_do=["Do not click"],
                language=inp.language,
            ),
            explanation="",
            results=[ToolResult(tool="check_lookalike_domain", input="x.in", ok=True, summary="s")],
        )
        yield AnalysisEvent("step", step="classify_intent")
        if self.fail:
            raise self.fail
        yield AnalysisEvent("verdict", result=result)
        yield AnalysisEvent("explanation_delta", text="Scam.")
        result.explanation = "Scam."
        yield AnalysisEvent("done", result=result)


def parse_sse(body: str) -> list[tuple[str, object]]:
    out = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def test_stream_endpoint_sends_events_in_order(client):
    app.dependency_overrides[get_analyzer] = lambda: StubStreamingAnalyzer()
    resp = await client.post("/analyze/stream", data={"text": "OTP 123456 at sbi-kyc.in"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(resp.text)
    assert [e for e, _ in events] == ["step", "checks", "verdict", "explanation", "done"]
    assert events[0][1] == {"step": "checking"}
    assert events[1][1][0]["tool"] == "check_lookalike_domain"
    assert events[2][1]["verdict"]["label"] == "scam" and events[2][1]["explanation"] == ""
    assert events[-1][1]["explanation"] == "Scam."
    assert events[2][1]["case_id"] == events[-1][1]["case_id"]


async def test_stream_endpoint_rejects_bad_input_before_streaming(client):
    app.dependency_overrides[get_analyzer] = lambda: StubStreamingAnalyzer()
    resp = await client.post("/analyze/stream", data={"text": "  "})
    assert resp.status_code == 422


async def test_stream_endpoint_reports_ai_failure_as_event(client):
    app.dependency_overrides[get_analyzer] = lambda: StubStreamingAnalyzer(fail=LLMError("down"))
    resp = await client.post("/analyze/stream", data={"text": "hello"})
    events = parse_sse(resp.text)
    assert events[-1] == (
        "error",
        {"status": 502, "detail": "The AI service is unavailable. Please try again."},
    )


async def test_rate_limit_is_reported_as_busy(client):
    app.dependency_overrides[get_analyzer] = lambda: StubStreamingAnalyzer(
        fail=LLMError("limit", status=429)
    )
    events = parse_sse((await client.post("/analyze/stream", data={"text": "hello"})).text)
    assert events[-1][0] == "error" and events[-1][1]["status"] == 503
    assert "try again in a few minutes" in events[-1][1]["detail"]
