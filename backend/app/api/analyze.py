import asyncio
import logging
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status

from app.agent.graph import Analyzer
from app.core.config import get_settings
from app.core.llm import LLMError
from app.core.stt import STTError
from app.ingest.media import MediaError, normalise_audio, normalise_image
from app.ingest.text import normalise_text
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


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze(
    analyzer: Annotated[Analyzer, Depends(get_analyzer)],
    vision_llm: Annotated[object, Depends(get_vision_llm)],
    transcriber: Annotated[object, Depends(get_transcriber)],
    text: Annotated[str | None, Form()] = None,
    image: Annotated[UploadFile | None, File()] = None,
    audio: Annotated[UploadFile | None, File()] = None,
    lang: Annotated[Language | None, Form()] = None,
) -> AnalyzeResponse:
    """Check a suspicious message, link, phone number or UPI ID — pasted as `text`, or as a
    screenshot (`image`) or call recording / voice note (`audio`). With a file, `text` is an
    optional note that is analysed together with it."""
    settings = get_settings()
    if image is not None and audio is not None:
        raise HTTPException(422, "Send a screenshot or a recording, not both.")
    if text and len(text) > settings.max_text_chars:
        raise HTTPException(422, f"Message is too long (max {settings.max_text_chars} characters).")
    if image is None and audio is None and (not text or not text.strip()):
        raise HTTPException(422, "Paste the message to check, or upload a screenshot.")

    case_id = uuid4()
    prior: list[ToolResult] = []
    try:
        if image is not None:
            if vision_llm is None:
                raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _NOT_CONFIGURED)
            data = await _read_upload(image, settings.max_image_bytes, "screenshot")
            normalised, reading = await normalise_image(
                data, vision_llm, text, lang, settings.max_text_chars
            )
            prior.append(reading)
        elif audio is not None:
            if transcriber is None:
                raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _NOT_CONFIGURED)
            data = await _read_upload(audio, settings.max_audio_bytes, "recording")
            normalised, transcription = await normalise_audio(
                data, transcriber, text, lang, settings.max_text_chars
            )
            prior.append(transcription)
        else:
            normalised = normalise_text(text, lang)
    except MediaError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (LLMError, STTError) as exc:
        logger.error("media reading failed", extra={"case_id": str(case_id), "error": str(exc)})
        what = "screenshot" if image is not None else "recording"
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
    try:
        async with asyncio.timeout(settings.analyze_timeout):
            result = await analyzer.run(normalised, prior_results=prior)
    except TimeoutError as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, "Analysis took too long.") from exc
    except LLMError as exc:
        logger.error("llm failure", extra={"case_id": str(case_id), "error": str(exc)})
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The AI service is unavailable. Please try again."
        ) from exc

    logger.info(
        "verdict",
        extra={
            "case_id": str(case_id),
            "label": result.verdict.label,
            "confidence": result.verdict.confidence,
            "tool_calls": len(result.results),
        },
    )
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
