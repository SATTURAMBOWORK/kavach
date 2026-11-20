import asyncio
import logging
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status

from app.agent.graph import Analyzer
from app.core.config import get_settings
from app.core.llm import LLMError
from app.ingest.text import normalise_text
from app.models.verdict import AnalyzeResponse, CheckSummary, Language

logger = logging.getLogger(__name__)
router = APIRouter(tags=["analyze"])


def get_analyzer(request: Request) -> Analyzer:
    analyzer = getattr(request.app.state, "analyzer", None)
    if analyzer is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "AI model is not configured. Set GROQ_API_KEY in .env and restart the API.",
        )
    return analyzer


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze(
    analyzer: Annotated[Analyzer, Depends(get_analyzer)],
    text: Annotated[str | None, Form()] = None,
    image: Annotated[UploadFile | None, File()] = None,
    audio: Annotated[UploadFile | None, File()] = None,
    lang: Annotated[Language | None, Form()] = None,
) -> AnalyzeResponse:
    """Check a suspicious message, link, phone number or UPI ID."""
    settings = get_settings()
    if image is not None or audio is not None:
        raise HTTPException(
            422,
            "Screenshots and recordings are not supported yet. Paste the text instead.",
        )
    if not text or not text.strip():
        raise HTTPException(422, "Paste the message to check.")
    if len(text) > settings.max_text_chars:
        raise HTTPException(
            422,
            f"Message is too long (max {settings.max_text_chars} characters).",
        )

    case_id = uuid4()
    normalised = normalise_text(text, lang)
    logger.info(
        "analyze",
        extra={
            "case_id": str(case_id),
            "chars": len(normalised.text),
            "language": normalised.language,
            "redactions": normalised.redactions,
            "entity_counts": {k: len(v) for k, v in normalised.entities.model_dump().items()},
        },
    )
    try:
        async with asyncio.timeout(settings.analyze_timeout):
            result = await analyzer.run(normalised)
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
