import pytest
from httpx import ASGITransport, AsyncClient

from app.agent.graph import AnalysisResult
from app.api.analyze import get_analyzer
from app.main import app
from app.models.verdict import Verdict
from app.tools.base import ToolResult


class StubAnalyzer:
    def __init__(self):
        self.inputs = []

    async def run(self, inp):
        self.inputs.append(inp)
        return AnalysisResult(
            intent="analyse",
            verdict=Verdict(
                label="suspicious",
                confidence=0.7,
                scam_type="fake_kyc",
                red_flags=[],
                what_to_do=["Do not click"],
                language=inp.language,
            ),  # fmt: skip
            explanation="Looks suspicious.",
            results=[
                ToolResult(tool="check_lookalike_domain", input="x.in", ok=True, summary="ok")
            ],
        )


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def test_analyze_text(client):
    stub = StubAnalyzer()
    app.dependency_overrides[get_analyzer] = lambda: stub
    resp = await client.post("/analyze", data={"text": "Your OTP is 123456, visit sbi-kyc.in"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["verdict"]["label"] == "suspicious"
    assert body["intent"] == "analyse"
    assert body["checks"][0]["tool"] == "check_lookalike_domain"
    assert "case_id" in body
    # The agent only ever sees the redacted text.
    assert "123456" not in stub.inputs[0].text


async def test_rejects_empty_text(client):
    app.dependency_overrides[get_analyzer] = StubAnalyzer
    resp = await client.post("/analyze", data={"text": "   "})
    assert resp.status_code == 422


async def test_rejects_too_long_text(client):
    app.dependency_overrides[get_analyzer] = StubAnalyzer
    resp = await client.post("/analyze", data={"text": "a" * 6000})
    assert resp.status_code == 422


async def test_image_not_supported_yet(client):
    app.dependency_overrides[get_analyzer] = StubAnalyzer
    resp = await client.post("/analyze", files={"image": ("s.png", b"\x89PNG", "image/png")})
    assert resp.status_code == 422
    assert "not supported yet" in resp.json()["detail"]


async def test_503_when_llm_not_configured(client):
    app.state.analyzer = None
    resp = await client.post("/analyze", data={"text": "hello"})
    assert resp.status_code == 503
