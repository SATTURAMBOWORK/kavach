"""Screenshot and recording input: image cleaning, audio sniffing, the Whisper client, and how
their results reach the agent."""

import json
from io import BytesIO

import httpx
import pytest
from PIL import Image

from app.agent.graph import Analyzer, VerdictDraft, finalise_verdict
from app.core import stt as stt_module
from app.core.llm import OpenAICompatibleLLM
from app.core.stt import STTError, Transcript, WhisperTranscriber
from app.ingest.media import (
    MAX_IMAGE_SIDE,
    MediaError,
    audio_format,
    normalise_audio,
    normalise_image,
    prepare_image,
)
from app.ingest.text import normalise_text
from app.models.verdict import RedFlag
from tests.conftest import FakeLLM


def image_bytes(fmt="PNG", size=(80, 50), exif=None) -> bytes:
    out = BytesIO()
    kwargs = {"exif": exif} if exif is not None else {}
    Image.new("RGB", size, "white").save(out, fmt, **kwargs)
    return out.getvalue()


# --- images ---


def test_prepare_image_reencodes_as_jpeg_and_strips_metadata():
    exif = Image.Exif()
    exif[0x8825] = {2: (12.0, 58.0, 0.0)}  # GPS block
    exif[0x010F] = "PhoneMaker"
    data, mime = prepare_image(image_bytes("JPEG", exif=exif))
    assert mime == "image/jpeg"
    with Image.open(BytesIO(data)) as im:
        assert im.format == "JPEG"
        assert not im.getexif()


def test_prepare_image_scales_down_long_screenshots():
    data, _ = prepare_image(image_bytes(size=(1080, 4800)))
    with Image.open(BytesIO(data)) as im:
        assert max(im.size) == MAX_IMAGE_SIDE
        assert im.size[0] < im.size[1]  # aspect ratio kept


@pytest.mark.parametrize("data", [b"", b"hello", b"\x89PNG\r\n\x1a\n broken"])
def test_prepare_image_rejects_non_images(data):
    with pytest.raises(MediaError, match="readable image"):
        prepare_image(data)


def test_prepare_image_rejects_other_formats():
    with pytest.raises(MediaError, match="Unsupported image type"):
        prepare_image(image_bytes("GIF"))


def test_prepare_image_rejects_huge_images(monkeypatch):
    monkeypatch.setattr("app.ingest.media.MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(MediaError, match="too large"):
        prepare_image(image_bytes(size=(100, 100)))


SCREEN = {
    "visible_text": "Payment Successful ₹4,999\nTransaction ID: pending\nOTP 482913",
    "kind": "payment_screen",
    "description": "PhonePe success screen. Card 4111 1111 1111 1111 visible",
    "observations": ["Transaction ID shows 'pending'", "  "],
}


async def test_normalise_image_redacts_everything_derived_from_it():
    llm = FakeLLM({"ScreenshotReading": SCREEN})
    inp, result = await normalise_image(image_bytes(), llm, user_text="Is this real?")
    assert inp.source == "image"
    assert inp.text.endswith("Is this real?")
    assert "482913" not in inp.text
    assert "4111" not in result.summary and "4111" not in json.dumps(result.data)
    assert result.tool == "read_screenshot" and result.ok
    assert result.data["observations"] == ["Transaction ID shows 'pending'"]
    assert "payment screen" in result.summary
    assert "₹4,999" in inp.entities.amounts


async def test_normalise_image_without_text_is_rejected():
    llm = FakeLLM({"ScreenshotReading": {**SCREEN, "visible_text": "  "}})
    with pytest.raises(MediaError, match="couldn't find any text"):
        await normalise_image(image_bytes(), llm)


async def test_normalise_image_respects_the_text_limit():
    llm = FakeLLM({"ScreenshotReading": {**SCREEN, "visible_text": "a" * 100}})
    inp, _ = await normalise_image(image_bytes(), llm, max_chars=30)
    assert len(inp.text) == 30


# --- audio ---


@pytest.mark.parametrize(
    "head,ext",
    [
        (b"RIFF\0\0\0\0WAVE", "wav"),
        (b"OggS\0", "ogg"),
        (b"fLaC\0", "flac"),
        (b"ID3\x04", "mp3"),
        (b"\xff\xfb\x90\x00", "mp3"),
        (b"\x1a\x45\xdf\xa3", "webm"),
        (b"\0\0\0\x20ftypM4A ", "m4a"),
    ],
)
def test_audio_format_from_signature(head, ext):
    assert audio_format(head + b"\0" * 16) == ext


@pytest.mark.parametrize("data", [b"", b"MZ\x90\x00 an exe", b"%PDF-1.7"])
def test_audio_format_rejects_other_files(data):
    with pytest.raises(MediaError):
        audio_format(data)


class FakeTranscriber:
    def __init__(self, transcript: Transcript):
        self.transcript = transcript

    async def transcribe(self, data, filename, language=None):
        return self.transcript


async def test_normalise_audio_truncates_long_transcripts():
    t = FakeTranscriber(Transcript(text="बैंक " * 2000, language="hi", duration_s=600.2))
    inp, result = await normalise_audio(b"OggS" + b"\0" * 20, t, max_chars=100)
    assert inp.source == "audio" and 90 < len(inp.text) <= 100
    assert inp.language == "hi"
    assert "600 s" in result.summary and "Hindi" in result.summary
    assert "first 100 characters" in result.summary and result.data["truncated"]


async def test_reply_language_does_not_force_the_spoken_language():
    """The app always sends its UI language. A Hindi call checked from the English app must be
    transcribed as Hindi (auto-detected) while the answer comes in English."""
    seen = []

    class Recording(FakeTranscriber):
        async def transcribe(self, data, filename, language=None):
            seen.append(language)
            return self.transcript

    t = Recording(Transcript(text="आपका खाता बंद हो जाएगा, OTP बताइए", language="hi", duration_s=9))
    inp, result = await normalise_audio(b"OggS" + b"\0" * 20, t, lang="en")
    assert seen == [None]  # Whisper detects the spoken language itself
    assert inp.language == "en"  # the answer follows the user's choice
    assert "Hindi" in result.summary


async def test_normalise_audio_without_speech_is_rejected():
    t = FakeTranscriber(Transcript(text="", language=None, duration_s=3))
    with pytest.raises(MediaError, match="speech"):
        await normalise_audio(b"OggS" + b"\0" * 20, t)


# --- Whisper client ---


def whisper(handler) -> WhisperTranscriber:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return WhisperTranscriber(http, "https://stt.test/v1", "key")


async def test_whisper_sends_multipart_and_maps_language():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"text": " Hello ", "language": "English", "duration": 4})

    t = await whisper(handler).transcribe(b"RIFF", "recording.wav")
    assert (t.text, t.language, t.duration_s) == ("Hello", "en", 4)
    body = seen[0].content
    assert seen[0].url.path == "/v1/audio/transcriptions"
    assert b'name="model"' in body and b"whisper-large-v3" in body
    assert b'name="language"' not in body  # auto-detect unless the user picked a language


async def test_whisper_retries_urdu_script_as_hindi():
    langs = []

    def handler(req):
        forced = b'name="language"' in req.content
        langs.append(forced)
        lang = "hindi" if forced else "urdu"
        return httpx.Response(200, json={"text": "x", "language": lang, "duration": 2})

    t = await whisper(handler).transcribe(b"OggS", "recording.ogg")
    assert langs == [False, True]
    assert t.language == "hi"


async def test_whisper_client_error_is_not_retried(monkeypatch):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(400, json={"error": "bad file"})

    with pytest.raises(STTError, match="400"):
        await whisper(handler).transcribe(b"x", "a.wav")
    assert len(calls) == 1


async def test_whisper_retries_server_errors(monkeypatch):
    async def no_sleep(_):
        pass

    monkeypatch.setattr(stt_module.asyncio, "sleep", no_sleep)
    responses = iter([httpx.Response(503), httpx.Response(200, json={"text": "ok"})])
    t = await whisper(lambda req: next(responses)).transcribe(b"x", "a.wav")
    assert t.text == "ok" and t.language is None


# --- LLM client and agent ---


async def test_llm_sends_images_as_data_urls():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"a": 1}'}}]})

    from pydantic import BaseModel

    class A(BaseModel):
        a: int

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    llm = OpenAICompatibleLLM(http, "https://llm.test/v1", "k", "vision-model")
    await llm.complete_json("sys", "Read this.", A, images=[(b"\xff\xd8jpeg", "image/jpeg")])
    content = seen[0]["messages"][1]["content"]
    assert content[0] == {"type": "text", "text": "Read this."}
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,/9")


async def test_prior_results_reach_the_verdict_without_using_the_tool_budget(make_ctx):
    seen_tools = []

    def verdict(system, user):
        seen_tools.append(user)
        return {"label": "suspicious", "confidence": 0.8, "scam_type": "other",
                "red_flags": [{"flag": "Fake payment screen", "evidence": "ID pending",
                               "source": "read_screenshot"}],
                "what_to_do": ["Check your bank app"]}  # fmt: skip

    llm = FakeLLM({
        "IntentDecision": {"intent": "analyse"},
        "PressureAnalysis": {"tactics": []},
        "VerdictDraft": verdict,
        "Explanation": {"explanation": "Suspicious."},
    })  # fmt: skip
    from app.tools.base import ToolResult

    reading = ToolResult(tool="read_screenshot", input="screenshot", ok=True, summary="ID pending")
    analyzer = Analyzer(make_ctx(llm=llm), max_tool_calls=1)
    out = await analyzer.run(normalise_text("Payment Successful"), prior_results=[reading])
    assert [r.tool for r in out.results] == ["read_screenshot", "detect_pressure_tactics"]
    assert "read_screenshot" in seen_tools[0]
    assert out.verdict.red_flags[0].source == "read_screenshot"  # citable evidence


def test_screenshot_reading_is_valid_evidence_only_when_it_succeeded():
    from app.tools.base import ToolResult

    flag = RedFlag(flag="Fake screen", evidence="ID pending", source="read_screenshot")
    draft = VerdictDraft(label="scam", confidence=0.9, scam_type="other", red_flags=[flag],
                         what_to_do=["x"])  # fmt: skip
    ok = [ToolResult(tool="read_screenshot", input="s", ok=True, summary="")]
    failed = [ToolResult(tool="read_screenshot", input="s", ok=False, summary="")]
    assert finalise_verdict(draft, ok, "en", 0.5).red_flags
    assert finalise_verdict(draft, failed, "en", 0.5).label == "unsure"
