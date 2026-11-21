"""The recovery flow as a small state machine over a stored case:

    collecting --(each detail asked once, or "finish")--> review --(approve)--> approved

Every step loads the case, changes it and saves it, so nothing lives in server memory and a case
resumes after a restart. The LLM is optional: without it (no key, or the call fails) answers are
still recorded and rule-based extraction keeps the flow going, because a fraud victim must never
be stuck waiting on an AI service.
"""

import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from app.core.llm import LLMClient
from app.core.redaction import redact
from app.ingest.text import normalise_text
from app.models.verdict import Language
from app.recovery import guidance
from app.recovery.drafts import build_drafts, build_timeline
from app.recovery.extract import CaseUpdate, extract_update, merge, today_ist
from app.recovery.models import Question, RecoveryCase, RecoveryView
from app.recovery.store import CaseStore

logger = logging.getLogger(__name__)

MAX_STATEMENTS = 20


class CaseNotFound(Exception):
    pass


class WrongStage(Exception):
    """The request doesn't fit where the case is (e.g. answering after the drafts are made)."""


class RecoveryService:
    def __init__(
        self, store: CaseStore, llm: LLMClient | None = None, llm_timeout: float = 45.0
    ) -> None:
        self.store = store
        self.llm = llm
        self.llm_timeout = llm_timeout

    # --- flow ---

    async def start(
        self, case_id: UUID, description: str, message: str | None, lang: Language | None
    ) -> RecoveryCase:
        desc = normalise_text(description, lang)
        scam = normalise_text(message).text if message and message.strip() else None
        case = RecoveryCase(
            case_id=case_id,
            language=desc.language,
            statements=[desc.text],
            scam_message=scam,
            created_at=datetime.now(UTC),
        )
        text = desc.text
        if scam:
            text += f"\n\nThe scam message they received:\n{scam}"
        update = await self._extract(text, None)
        case.details = merge(case.details, update, text, today_ist(), pending=None)
        self._advance(case)
        await self.store.create(case)
        logger.info("recovery started", extra=self._log(case, update))
        return case

    async def reply(
        self, case_id: UUID, text: str | None, skip: bool = False, finish: bool = False
    ) -> RecoveryCase:
        case = await self._get(case_id)
        if case.status != "collecting":
            raise WrongStage("The questions are finished; review the drafts instead.")
        update = None
        if not skip and not finish and text and text.strip():
            answer = normalise_text(text, case.language).text
            if len(case.statements) < MAX_STATEMENTS:
                case.statements.append(answer)
            question = (
                guidance.question_text(case.pending_question, case.language)
                if case.pending_question
                else None
            )
            update = await self._extract(answer, question)
            case.details = merge(
                case.details, update, answer, today_ist(), pending=case.pending_question
            )
        self._advance(case, finish=finish)
        await self.store.save(case)
        logger.info("recovery reply", extra=self._log(case, update))
        return case

    async def approve(
        self, case_id: UUID, complaint_text: str | None, bank_letter: str | None
    ) -> RecoveryCase:
        """The user has read (and maybe edited) the drafts. Edits are redacted like everything
        else, so a card number, OTP or Aadhaar typed into a draft is never stored."""
        case = await self._get(case_id)
        if case.drafts is None:
            raise WrongStage("Answer the questions first; the drafts aren't ready yet.")
        if complaint_text is not None and complaint_text.strip():
            case.drafts.complaint_text = redact(complaint_text.strip()).text
        if bank_letter is not None and case.drafts.bank_letter is not None:
            case.drafts.bank_letter = redact(bank_letter.strip()).text or None
        case.status = "approved"
        case.approved_at = datetime.now(UTC)
        case.drafts.timeline = build_timeline(case)
        await self.store.save(case)
        logger.info("recovery approved", extra={"case_id": str(case.case_id)})
        return case

    async def get(self, case_id: UUID) -> RecoveryCase:
        return await self._get(case_id)

    async def delete(self, case_id: UUID) -> bool:
        return await self.store.delete(case_id)

    # --- helpers ---

    @staticmethod
    def view(case: RecoveryCase) -> RecoveryView:
        question = (
            Question(
                key=case.pending_question,
                text=guidance.question_text(case.pending_question, case.language),
            )
            if case.pending_question
            else None
        )
        return RecoveryView(
            case_id=case.case_id,
            status=case.status,
            language=case.language,
            immediate_steps=guidance.immediate_steps(case.details, case.language),
            question=question,
            details=case.details,
            drafts=case.drafts,
            notice=guidance.NOTICE[case.language],
        )

    def _advance(self, case: RecoveryCase, finish: bool = False) -> None:
        question = None if finish else guidance.next_question(case)
        if question is not None:
            case.pending_question = question.key
            case.asked.append(question.key)
            return
        case.pending_question = None
        case.status = "review"
        case.drafts = build_drafts(case, today_ist())

    async def _get(self, case_id: UUID) -> RecoveryCase:
        case = await self.store.get(case_id)
        if case is None:
            raise CaseNotFound(str(case_id))
        return case

    async def _extract(self, text: str, question: str | None) -> CaseUpdate | None:
        if self.llm is None:
            return None
        try:
            async with asyncio.timeout(self.llm_timeout):
                return await extract_update(self.llm, text, question, today_ist())
        except TimeoutError:
            logger.warning("recovery extraction timed out")
            return None

    @staticmethod
    def _log(case: RecoveryCase, update: CaseUpdate | None) -> dict:
        # Counts and stages only: no amounts, contacts or text in logs.
        return {
            "case_id": str(case.case_id),
            "status": case.status,
            "next": case.pending_question,
            "losses": case.details.losses,
            "llm_used": update is not None,
        }
