import asyncio
import logging
from typing import Annotated
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.api.reports import client_ip
from app.core.config import get_settings
from app.core.ratelimit import Limit, RateLimiter, RateLimitUnavailable
from app.models.verdict import Language
from app.recovery.guidance import immediate_steps
from app.recovery.models import Drafts, RecoveryView
from app.recovery.pdf import render_pdf
from app.recovery.service import CaseNotFound, RecoveryService, WrongStage
from app.recovery.store import CaseConflict, CaseExists

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/cases/{case_id}/recovery", tags=["recovery"])

MAX_REPLY_CHARS = 2000
MAX_DRAFT_CHARS = 20000
_UNAVAILABLE = "Saving your case isn't possible right now. Please try again in a minute."
# Sensitive content: never cache in the browser or a proxy.
_NO_STORE = {"Cache-Control": "no-store"}


class StartIn(BaseModel):
    description: str = Field(min_length=1, description="What happened, in the user's own words")
    message: str | None = Field(default=None, description="The scam message, if they have it")
    lang: Language | None = None


class ReplyIn(BaseModel):
    text: str | None = Field(default=None, max_length=MAX_REPLY_CHARS)
    skip: bool = Field(default=False, description="Skip this question")
    finish: bool = Field(default=False, description="Skip the remaining questions; make the drafts")


class ApproveIn(BaseModel):
    complaint_text: str | None = Field(default=None, max_length=MAX_DRAFT_CHARS)
    bank_letter: str | None = Field(default=None, max_length=MAX_DRAFT_CHARS)


class ApproveOut(RecoveryView):
    pdf_url: str


def get_recovery(request: Request) -> RecoveryService:
    return request.app.state.recovery


async def rate_limit(request: Request) -> None:
    """Per-IP limit on steps that may call the LLM. Fails OPEN (unlike /reports): blocking a
    fraud victim because Redis is down would be worse than the risk of extra traffic."""
    limiter: RateLimiter = request.app.state.rate_limiter
    settings = get_settings()
    try:
        retry_after = await limiter.hit(
            "recovery", client_ip(request), [Limit(settings.recovery_per_hour, 3600)]
        )
    except RateLimitUnavailable as exc:
        logger.warning("rate limiter unavailable, allowing", extra={"error": str(exc)})
        return
    if retry_after is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many requests from your connection. Please wait a little and try again.",
            headers={"Retry-After": str(retry_after)},
        )


Service = Annotated[RecoveryService, Depends(get_recovery)]


async def _call(coro):
    """Map service and storage errors to HTTP errors."""
    try:
        return await coro
    except CaseNotFound as exc:
        raise HTTPException(404, "No recovery case with that ID (it may have expired).") from exc
    except CaseExists as exc:
        raise HTTPException(
            409, "Recovery has already started for this case. Continue it instead."
        ) from exc
    except CaseConflict as exc:
        raise HTTPException(409, "This case was just updated elsewhere. Reload and retry.") from exc
    except WrongStage as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, asyncpg.PostgresError) as exc:
        logger.error("recovery store failed", extra={"error": repr(exc)})
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNAVAILABLE) from exc


@router.post(
    "/start",
    response_model=RecoveryView,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit)],
)
async def start(case_id: UUID, body: StartIn, service: Service, response: Response) -> RecoveryView:
    """Start recovery: returns what to do right now, and the first question (if any detail is
    missing). Use the `case_id` from /analyze, or any new random UUID."""
    if len(body.description) > get_settings().max_text_chars or (
        body.message and len(body.message) > get_settings().max_text_chars
    ):
        raise HTTPException(422, "That's too long. Please shorten it.")
    if not body.description.strip():
        raise HTTPException(422, "Tell us briefly what happened.")
    response.headers.update(_NO_STORE)
    case = await _call(service.start(case_id, body.description, body.message, body.lang))
    return service.view(case)


@router.post("/reply", response_model=RecoveryView, dependencies=[Depends(rate_limit)])
async def reply(case_id: UUID, body: ReplyIn, service: Service, response: Response) -> RecoveryView:
    """Answer the current question (or skip it, or finish early). Returns the next question, or
    the drafts once nothing important is missing."""
    if not (body.skip or body.finish) and not (body.text and body.text.strip()):
        raise HTTPException(422, 'Type an answer, or send "skip": true.')
    response.headers.update(_NO_STORE)
    case = await _call(service.reply(case_id, body.text, skip=body.skip, finish=body.finish))
    return service.view(case)


@router.get("", response_model=RecoveryView)
async def get_case(case_id: UUID, service: Service, response: Response) -> RecoveryView:
    """Where the case is now: use it to resume after closing the app."""
    response.headers.update(_NO_STORE)
    return service.view(await _call(service.get(case_id)))


@router.get("/drafts", response_model=Drafts)
async def get_drafts(case_id: UUID, service: Service, response: Response) -> Drafts:
    """The complaint and bank-letter drafts, for the user to read and edit."""
    case = await _call(service.get(case_id))
    if case.drafts is None:
        raise HTTPException(409, "The drafts aren't ready yet: answer the remaining questions.")
    response.headers.update(_NO_STORE)
    return case.drafts


@router.post("/approve", response_model=ApproveOut)
async def approve(
    case_id: UUID, body: ApproveIn, service: Service, response: Response
) -> ApproveOut:
    """The user approves the drafts, with any edits. Nothing is submitted anywhere: this
    returns the final texts, copy-ready form fields and a link to the PDF evidence pack."""
    case = await _call(service.approve(case_id, body.complaint_text, body.bank_letter))
    response.headers.update(_NO_STORE)
    return ApproveOut(**service.view(case).model_dump(), pdf_url=f"/cases/{case_id}/recovery/pdf")


@router.get("/pdf", response_class=Response, responses={200: {"content": {"application/pdf": {}}}})
async def pdf(case_id: UUID, service: Service) -> Response:
    """The evidence pack as a PDF (after approval)."""
    case = await _call(service.get(case_id))
    if case.status != "approved":
        raise HTTPException(409, "Approve the drafts first.")
    steps = immediate_steps(case.details, case.language)
    data = await asyncio.to_thread(render_pdf, case, steps)
    return Response(
        data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="kavach-evidence-pack.pdf"',
            **_NO_STORE,
        },
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete(case_id: UUID, service: Service) -> Response:
    """Delete the case and everything stored with it."""
    if not await _call(service.delete(case_id)):
        raise HTTPException(404, "No recovery case with that ID.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
