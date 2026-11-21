from io import BytesIO

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.agent.graph import AnalysisResult
from app.api.analyze import get_analyzer, get_transcriber, get_vision_llm
from app.core.config import get_settings
from app.core.llm import LLMError
from app.core.stt import Transcript
from app.main import app
from app.models.verdict import Verdict
from app.tools.base import ToolResult
from tests.conftest import FakeLLM


class StubAnalyzer:
    def __init__(self):
        self.inputs = []
        self.prior = []

    async def run(self, inp, prior_results=None):
        self.inputs.append(inp)
        self.prior.append(prior_results)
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


def png_bytes(size=(60, 40)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, "white").save(out, "PNG")
    return out.getvalue()


SCREEN = {
    "visible_text": "Payment Successful Rs 4,999. Your OTP is 482913",
    "kind": "payment_screen",
    "description": "A payment success screen",
    "observations": ["Transaction ID shows 'pending'"],
}


async def test_analyze_screenshot(client):
    stub, vision = StubAnalyzer(), FakeLLM({"ScreenshotReading": SCREEN})
    app.dependency_overrides[get_analyzer] = lambda: stub
    app.dependency_overrides[get_vision_llm] = lambda: vision
    resp = await client.post(
        "/analyze",
        data={"text": "buyer sent this"},
        files={"image": ("s.png", png_bytes(), "image/png")},
    )
    assert resp.status_code == 200
    inp = stub.inputs[0]
    assert inp.source == "image"
    assert "Payment Successful" in inp.text and "buyer sent this" in inp.text
    assert "482913" not in inp.text  # text read from the image is redacted like pasted text
    [reading] = stub.prior[0]
    assert reading.tool == "read_screenshot" and "pending" in reading.summary
    _, mime = vision.images[0][0]
    assert mime == "image/jpeg"  # re-encoded before it is sent


async def test_rejects_file_that_is_not_an_image(client):
    app.dependency_overrides[get_analyzer] = StubAnalyzer
    app.dependency_overrides[get_vision_llm] = FakeLLM
    resp = await client.post("/analyze", files={"image": ("s.png", b"\x89PNG junk", "image/png")})
    assert resp.status_code == 422
    assert "readable image" in resp.json()["detail"]


async def test_rejects_image_and_audio_together(client):
    app.dependency_overrides[get_analyzer] = StubAnalyzer
    resp = await client.post(
        "/analyze",
        files={"image": ("s.png", png_bytes(), "image/png"), "audio": ("a.wav", b"RIFF", "x")},
    )
    assert resp.status_code == 422


async def test_rejects_oversized_upload(client, monkeypatch):
    app.dependency_overrides[get_analyzer] = StubAnalyzer
    app.dependency_overrides[get_vision_llm] = FakeLLM
    monkeypatch.setattr(get_settings(), "max_image_bytes", 100)
    resp = await client.post("/analyze", files={"image": ("s.png", b"x" * 101, "image/png")})
    assert resp.status_code == 413


class FakeTranscriber:
    def __init__(self, text="This is SBI, tell me the OTP 123456 now"):
        self.text = text
        self.calls = []

    async def transcribe(self, data, filename, language=None):
        self.calls.append((filename, language))
        return Transcript(text=self.text, language="en", duration_s=12.4)


async def test_analyze_recording(client):
    stub, stt = StubAnalyzer(), FakeTranscriber()
    app.dependency_overrides[get_analyzer] = lambda: stub
    app.dependency_overrides[get_transcriber] = lambda: stt
    resp = await client.post(
        "/analyze", files={"audio": ("note.opus", b"OggS" + b"\0" * 50, "audio/ogg")}
    )
    assert resp.status_code == 200
    assert stub.inputs[0].source == "audio"
    assert "123456" not in stub.inputs[0].text
    assert stt.calls == [("recording.ogg", None)]  # WhatsApp .opus is sent as Ogg
    assert "12 s" in stub.prior[0][0].summary


async def test_rejects_unknown_audio_format(client):
    app.dependency_overrides[get_analyzer] = StubAnalyzer
    app.dependency_overrides[get_transcriber] = FakeTranscriber
    resp = await client.post("/analyze", files={"audio": ("a.mp3", b"not audio", "audio/mpeg")})
    assert resp.status_code == 422
    assert "Unsupported audio" in resp.json()["detail"]


async def test_vision_failure_is_502(client):
    class BrokenLLM:
        async def complete_json(self, *args, **kwargs):
            raise LLMError("down")

    app.dependency_overrides[get_analyzer] = StubAnalyzer
    app.dependency_overrides[get_vision_llm] = BrokenLLM
    resp = await client.post("/analyze", files={"image": ("s.png", png_bytes(), "image/png")})
    assert resp.status_code == 502


async def test_503_when_llm_not_configured(client):
    app.state.analyzer = None
    resp = await client.post("/analyze", data={"text": "hello"})
    assert resp.status_code == 503
