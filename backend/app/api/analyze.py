import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import StreamingResponse

from app.agent.graph import AnalysisResult, Analyzer
from app.core.config import get_settings
from app.core.llm import LLMError
from app.core.stt import STTError
from app.ingest.media import MediaError, normalise_audio, normalise_image
from app.ingest.text import normalise_text
from app.models.inputs import NormalisedInput
from app.models.verdict import AnalyzeResponse, CheckSummary, Language
from app.tools.base import ToolResult

logger = logging.getLogger(__name__)
router = APIRouter(tags=["analyze"])

_NOT_CONFIGURED = "AI model is not configured. Set GROQ_API_KEY in .env and restart the API."


def get_analyzer(request: Request) -> Analyzer:
    analyzer = getattr(request.app.state, "analyzer", None)
    if analyzer is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _NOT_CONFIGURED)
    return analyzer


def get_vision_llm(request: Request):
    return getattr(request.app.state, "vision_llm", None)


def get_transcriber(request: Request):
    return getattr(request.app.state, "transcriber", None)


@dataclass
class Submission:
    """A validated request, with any file already read into memory."""

    text: str | None
    lang: Language | None
    image: bytes | None = None
    audio: bytes | None = None


async def _read_upload(upload: UploadFile, max_bytes: int, what: str) -> bytes:
    data = await upload.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"The {what} is too large (max {max_bytes // (1024 * 1024)} MB).",
        )
    if not data:
        raise HTTPException(422, f"The {what} is empty.")
    return data


async def _submission(
    text: str | None,
    image: UploadFile | None,
    audio: UploadFile | None,
    lang: Language | None,
    vision_llm,
    transcriber,
) -> Submission:
    settings = get_settings()
    if image is not None and audio is not None:
        raise HTTPException(422, "Send a screenshot or a recording, not both.")
    if text and len(text) > settings.max_text_chars:
        raise HTTPException(422, f"Message is too long (max {settings.max_text_chars} characters).")
    if image is None and audio is None and (not text or not text.strip()):
        raise HTTPException(422, "Paste the message to check, or upload a screenshot.")
    sub = Submission(text=text, lang=lang)
    if image is not None:
        if vision_llm is None:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _NOT_CONFIGURED)
        sub.image = await _read_upload(image, settings.max_image_bytes, "screenshot")
    elif audio is not None:
        if transcriber is None:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _NOT_CONFIGURED)
        sub.audio = await _read_upload(audio, settings.max_audio_bytes, "recording")
    return sub


async def _normalise(
    sub: Submission, vision_llm, transcriber, case_id: UUID
) -> tuple[NormalisedInput, list[ToolResult]]:
    """Text as is; a screenshot is read, a recording transcribed. Raises HTTPException."""
    max_chars = get_settings().max_text_chars
    try:
        if sub.image is not None:
            normalised, reading = await normalise_image(
                sub.image, vision_llm, sub.text, sub.lang, max_chars
            )
            prior = [reading]
        elif sub.audio is not None:
            normalised, transcription = await normalise_audio(
                sub.audio, transcriber, sub.text, sub.lang, max_chars
            )
            prior = [transcription]
        else:
            normalised, prior = normalise_text(sub.text or "", sub.lang), []
    except MediaError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (LLMError, STTError) as exc:
        logger.error("media reading failed", extra={"case_id": str(case_id), "error": str(exc)})
        what = "screenshot" if sub.image is not None else "recording"
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"Couldn't read the {what} right now. Please try again."
        ) from exc
    logger.info(
        "analyze",
        extra={
            "case_id": str(case_id),
            "source": normalised.source,
            "chars": len(normalised.text),
            "language": normalised.language,
            "redactions": normalised.redactions,
            "entity_counts": {k: len(v) for k, v in normalised.entities.model_dump().items()},
        },
    )
    return normalised, prior


def _response(case_id: UUID, result: AnalysisResult) -> AnalyzeResponse:
    return AnalyzeResponse(
        case_id=case_id,
        intent=result.intent,
        verdict=result.verdict,
        explanation=result.explanation,
        checks=[
            CheckSummary(tool=r.tool, input=r.input, ok=r.ok, summary=r.summary)
            for r in result.results
        ],
    )


def _log_verdict(case_id: UUID, result: AnalysisResult) -> None:
    logger.info(
        "verdict",
        extra={
            "case_id": str(case_id),
            "label": result.verdict.label,
            "confidence": result.verdict.confidence,
            "tool_calls": len(result.results),
        },
    )


_TIMEOUT = "Analysis took too long."
_AI_DOWN = "The AI service is unavailable. Please try again."
_AI_BUSY = "Kavach is busy right now (free AI service limit). Please try again in a few minutes."


def _llm_failure(case_id: UUID, exc: LLMError) -> HTTPException:
    logger.error("llm failure", extra={"case_id": str(case_id), "error": str(exc)})
    if exc.rate_limited:
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _AI_BUSY)
    return HTTPException(status.HTTP_502_BAD_GATEWAY, _AI_DOWN)


Text = Annotated[str | None, Form()]
Image = Annotated[UploadFile | None, File()]
Audio = Annotated[UploadFile | None, File()]
Lang = Annotated[Language | None, Form()]


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze(
    analyzer: Annotated[Analyzer, Depends(get_analyzer)],
    vision_llm: Annotated[object, Depends(get_vision_llm)],
    transcriber: Annotated[object, Depends(get_transcriber)],
    text: Text = None,
    image: Image = None,
    audio: Audio = None,
    lang: Lang = None,
) -> AnalyzeResponse:
    """Check a suspicious message, link, phone number or UPI ID — pasted as `text`, or as a
    screenshot (`image`) or call recording / voice note (`audio`). With a file, `text` is an
    optional note that is analysed together with it."""
    sub = await _submission(text, image, audio, lang, vision_llm, transcriber)
    case_id = uuid4()
    normalised, prior = await _normalise(sub, vision_llm, transcriber, case_id)
    try:
        async with asyncio.timeout(get_settings().analyze_timeout):
            result = await analyzer.run(normalised, prior_results=prior)
    except TimeoutError as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, _TIMEOUT) from exc
    except LLMError as exc:
        raise _llm_failure(case_id, exc) from exc
    _log_verdict(case_id, result)
    return _response(case_id, result)


def _sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# Graph steps reported to the client while it waits.
_STEPS = {
    "classify_intent": "checking",
    "run_tools": "checked",
    "retrieve_patterns": "advisories",
    "decide_verdict": "verdict",
}


@router.post(
    "/analyze/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def analyze_stream(
    analyzer: Annotated[Analyzer, Depends(get_analyzer)],
    vision_llm: Annotated[object, Depends(get_vision_llm)],
    transcriber: Annotated[object, Depends(get_transcriber)],
    text: Text = None,
    image: Image = None,
    audio: Audio = None,
    lang: Lang = None,
) -> StreamingResponse:
    """Same input as `/analyze`, answered as Server-Sent Events so the app can show progress:

    - `step` `{"step": "reading" | "checking" | "checked" | "advisories" | "verdict"}`
    - `checks` `[CheckSummary]` once the checks have run
    - `verdict` an AnalyzeResponse with an empty explanation, as soon as the verdict is decided
    - `explanation` `{"text": "..."}` pieces of the explanation as they are written
    - `done` the complete AnalyzeResponse (its explanation is the one to keep)
    - `error` `{"status": 422, "detail": "..."}`; the stream then ends

    Bad input is rejected with a normal HTTP error before the stream starts."""
    sub = await _submission(text, image, audio, lang, vision_llm, transcriber)
    case_id = uuid4()

    async def events() -> AsyncIterator[str]:
        try:
            if sub.image is not None or sub.audio is not None:
                yield _sse("step", {"step": "reading"})
            normalised, prior = await _normalise(sub, vision_llm, transcriber, case_id)
            async with asyncio.timeout(get_settings().analyze_timeout):
                async for ev in analyzer.stream(normalised, prior_results=prior):
                    if ev.kind == "step" and ev.step in _STEPS:
                        yield _sse("step", {"step": _STEPS[ev.step]})
                    elif ev.kind == "verdict" and ev.result:
                        body = _response(case_id, ev.result)
                        yield _sse("checks", [c.model_dump() for c in body.checks])
                        yield _sse("verdict", body.model_dump(mode="json"))
                    elif ev.kind == "explanation_delta":
                        yield _sse("explanation", {"text": ev.text})
                    elif ev.kind == "done" and ev.result:
                        _log_verdict(case_id, ev.result)
                        yield _sse("done", _response(case_id, ev.result).model_dump(mode="json"))
        except HTTPException as exc:
            yield _sse("error", {"status": exc.status_code, "detail": exc.detail})
        except TimeoutError:
            yield _sse("error", {"status": 504, "detail": _TIMEOUT})
        except LLMError as exc:
            err = _llm_failure(case_id, exc)
            yield _sse("error", {"status": err.status_code, "detail": err.detail})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # No caching, and no buffering by proxies (nginx), so events arrive as they happen.
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
