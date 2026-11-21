from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.verdict import Language

LossKind = Literal[
    "money_sent",  # paid, transferred, approved a collect request, money debited
    "otp_or_pin_shared",  # OTP, UPI PIN, ATM PIN, CVV
    "card_details_shared",  # card number / expiry
    "bank_login_shared",  # net banking or app password / user ID
    "remote_access_app",  # installed AnyDesk, TeamViewer, an APK, shared the screen
    "identity_documents_shared",  # Aadhaar, PAN, photos of documents
    "intimate_images",  # sextortion
    "other",
]
LOSS_KINDS: tuple[str, ...] = LossKind.__args__  # type: ignore[attr-defined]

PaymentMethod = Literal[
    "upi", "debit_card", "credit_card", "net_banking", "bank_transfer", "wallet", "cash_deposit",
    "crypto", "gift_card", "other",
]  # fmt: skip
PAYMENT_METHODS: tuple[str, ...] = PaymentMethod.__args__  # type: ignore[attr-defined]

Status = Literal["collecting", "review", "approved"]

# Detail keys, in the order they are asked.
QuestionKey = Literal[
    "losses", "incident_date", "total_amount", "payment_method", "victim_bank",
    "transaction_ids", "scammer_contacts", "scammer_identity",
]  # fmt: skip


class CaseDetails(BaseModel):
    """Facts about the incident, as the user stated them."""

    losses: list[LossKind] = Field(default_factory=list)
    incident_date: str | None = None  # YYYY-MM-DD
    incident_time: str | None = None  # as said, e.g. "around 6 pm"
    total_amount: float | None = Field(default=None, ge=0)  # rupees
    payment_method: PaymentMethod | None = None
    victim_bank: str | None = None  # the bank / app the money or details came from
    transaction_ids: list[str] = Field(default_factory=list)  # UTR / reference numbers
    scammer_phones: list[str] = Field(default_factory=list)
    scammer_upi_ids: list[str] = Field(default_factory=list)
    scammer_links: list[str] = Field(default_factory=list)
    claimed_identity: str | None = None  # who they pretended to be
    contact_channel: str | None = None  # phone call, WhatsApp, SMS, Telegram, ...

    @property
    def money_lost(self) -> bool:
        return "money_sent" in self.losses

    @property
    def has_scammer_contacts(self) -> bool:
        return bool(self.scammer_phones or self.scammer_upi_ids or self.scammer_links)


class Question(BaseModel):
    key: QuestionKey
    text: str


class TimelineEntry(BaseModel):
    when: str
    what: str


class Drafts(BaseModel):
    complaint_text: str
    # Only when money or banking details were involved.
    bank_letter: str | None
    # Copy-ready answers for the cybercrime.gov.in "financial fraud" form.
    complaint_fields: dict[str, str]
    timeline: list[TimelineEntry]


class RecoveryCase(BaseModel):
    """Everything stored for a case (one JSON row). Text is redacted before it gets here."""

    case_id: UUID
    status: Status = "collecting"
    language: Language
    details: CaseDetails = Field(default_factory=CaseDetails)
    # The user's own words, redacted: their first description and each answer.
    statements: list[str] = Field(default_factory=list)
    scam_message: str | None = None  # the scam message itself, if they pasted it
    asked: list[QuestionKey] = Field(default_factory=list)
    pending_question: QuestionKey | None = None
    drafts: Drafts | None = None
    created_at: datetime
    approved_at: datetime | None = None
    version: int = 0  # optimistic locking in the store


class RecoveryView(BaseModel):
    """What the API returns after every step."""

    case_id: UUID
    status: Status
    language: Language
    immediate_steps: list[str]
    question: Question | None
    details: CaseDetails
    drafts: Drafts | None
    notice: str
