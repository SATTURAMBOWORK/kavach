from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.recovery import get_recovery
from app.core.llm import LLMError
from app.main import app
from app.recovery import guidance
from app.recovery.drafts import build_drafts, rupees
from app.recovery.extract import CaseUpdate, merge
from app.recovery.models import CaseDetails, RecoveryCase
from app.recovery.pdf import render_pdf
from app.recovery.service import RecoveryService, WrongStage
from app.recovery.store import CaseConflict, CaseExists
from tests.conftest import FakeLLM

TODAY = date(2026, 11, 22)


class MemoryStore:
    """Same contract as RecoveryStore (copies in and out, optimistic version check)."""

    def __init__(self) -> None:
        self.rows: dict = {}

    async def create(self, case):
        if case.case_id in self.rows:
            raise CaseExists(str(case.case_id))
        case.version = 0
        self.rows[case.case_id] = case.model_copy(deep=True)

    async def get(self, case_id):
        row = self.rows.get(case_id)
        return row.model_copy(deep=True) if row else None

    async def save(self, case):
        if self.rows[case.case_id].version != case.version:
            raise CaseConflict(str(case.case_id))
        case.version += 1
        self.rows[case.case_id] = case.model_copy(deep=True)

    async def delete(self, case_id):
        return self.rows.pop(case_id, None) is not None


def make_case(**details) -> RecoveryCase:
    return RecoveryCase(
        case_id=uuid4(),
        language="en",
        details=CaseDetails(**details),
        statements=["They called saying my SBI KYC expired and I paid."],
        created_at=datetime(2026, 11, 21, 12, 0, tzinfo=UTC),
    )


# --- guidance ---


def test_money_lost_puts_1930_first():
    steps = guidance.immediate_steps(CaseDetails(losses=["money_sent"]), "en")
    assert "1930" in steps[0]
    assert any("bank" in s for s in steps)


def test_unknown_losses_still_lead_with_1930():
    assert "1930" in guidance.immediate_steps(CaseDetails(), "en")[0]


def test_steps_follow_what_was_shared():
    steps = " ".join(
        guidance.immediate_steps(
            CaseDetails(losses=["otp_or_pin_shared", "remote_access_app"]), "en"
        )
    )
    assert "Block your debit/credit card" in steps
    assert "UPI PIN" in steps
    assert "AnyDesk" in steps
    assert "even if no money has gone" in steps  # still report, though no money lost
    assert "1930 (National" not in steps  # the urgent money step isn't first here


def test_hindi_steps():
    steps = guidance.immediate_steps(CaseDetails(losses=["money_sent"]), "hi")
    assert "1930" in steps[0] and "कॉल" in steps[0]


def test_questions_only_ask_what_matters():
    no_money = guidance.missing_details(
        CaseDetails(losses=["otp_or_pin_shared"], incident_date="2026-11-20")
    )
    assert "total_amount" not in no_money and "victim_bank" in no_money
    money = guidance.missing_details(CaseDetails(losses=["money_sent"]))
    assert money[:2] == ["incident_date", "total_amount"]
    assert "transaction_ids" in money


def test_each_question_is_asked_once():
    case = make_case(losses=["money_sent"])
    case.asked = list(guidance.missing_details(case.details))
    assert guidance.next_question(case) is None


# --- extraction ---


def test_merge_keeps_only_contacts_and_ids_that_appear_in_the_text():
    text = (
        "He called from 98765 43210 and I paid to refund.sbi@ybl, UTR 412345678901. "
        "I checked sbi.co.in later."
    )
    update = CaseUpdate(
        losses=["money_sent", "not_a_kind"],
        total_amount=5000,
        payment_method="UPI",
        transaction_ids=["412345678901", "999999999999"],  # second one is invented
        scammer_contacts=["+91 9876543210", "refund.sbi@ybl", "+91 9000000000", "sbi.co.in"],
    )
    d = merge(CaseDetails(), update, text, TODAY)
    assert d.losses == ["money_sent"]
    assert d.total_amount == 5000 and d.payment_method == "upi"
    assert d.transaction_ids == ["412345678901"]
    ref = merge(
        CaseDetails(),
        CaseUpdate(transaction_ids=["Ref no 633219876543"]),
        "Ref no 633219876543 for Rs 500",
        TODAY,
    )
    assert ref.transaction_ids == ["633219876543"]  # the ID only, not the label
    assert d.scammer_phones == ["+919876543210"]
    assert d.scammer_upi_ids == ["refund.sbi@ybl"]
    assert d.scammer_links == []  # official site is never the scammer's


def test_merge_rejects_future_and_bad_dates():
    assert (
        merge(CaseDetails(), CaseUpdate(incident_date="2026-11-30"), "x", TODAY).incident_date
        is None
    )
    assert merge(CaseDetails(), CaseUpdate(incident_date="soon"), "x", TODAY).incident_date is None
    good = merge(CaseDetails(), CaseUpdate(incident_date="2026-11-21"), "x", TODAY)
    assert good.incident_date == "2026-11-21"


def test_amount_implies_money_lost():
    d = merge(CaseDetails(losses=["otp_or_pin_shared"]), CaseUpdate(total_amount=2500), "x", TODAY)
    assert d.losses == ["otp_or_pin_shared", "money_sent"]


def test_merge_without_llm_uses_rules_for_contacts_only_when_relevant():
    text = "number was 9876543210 and upi win.cash@paytm"
    d = merge(CaseDetails(), None, text, TODAY, pending="scammer_contacts")
    assert d.scammer_phones == ["+919876543210"] and d.scammer_upi_ids == ["win.cash@paytm"]
    # Answering a different question: a number might be the user's own, so don't attribute it.
    assert merge(CaseDetails(), None, text, TODAY, pending="victim_bank").scammer_phones == []


# --- drafts ---


def test_rupees_uses_indian_grouping():
    assert rupees(150000) == "₹1,50,000"
    assert rupees(4999) == "₹4,999"
    assert rupees(12345678.5) == "₹1,23,45,678.50"
    assert rupees(500) == "₹500"


def test_drafts_use_only_given_facts_and_mark_gaps():
    case = make_case(
        losses=["money_sent", "otp_or_pin_shared"],
        incident_date="2026-11-21",
        total_amount=49999,
        payment_method="upi",
        victim_bank="SBI",
        scammer_phones=["+919876543210"],
        claimed_identity="SBI customer care",
    )
    drafts = build_drafts(case, TODAY)
    c = drafts.complaint_text
    assert "21 Nov 2026" in c and "₹49,999" in c and "through UPI from my SBI account" in c
    assert "who claimed to be SBI customer care" in c
    assert "[add: from your bank SMS or app]" in c  # transaction IDs unknown
    assert "[add: your full name]" in c
    assert case.statements[0] in c  # the user's own words are quoted
    assert drafts.bank_letter and "SBI" in drafts.bank_letter
    assert "+919876543210" not in drafts.bank_letter.split("Beneficiary")[1].splitlines()[0]
    assert "+919876543210" not in c.split("Details of the suspect")[0]  # not asserted in story
    assert "RBI" in drafts.bank_letter
    assert drafts.complaint_fields["Sub-category (suggested)"] == "UPI related fraud"
    assert "Your bank / app" in drafts.complaint_fields
    assert "Transaction ID(s) / UTR" not in drafts.complaint_fields  # empty values left out
    assert drafts.timeline[0].when == "21 Nov 2026"


def test_no_bank_letter_when_no_banking_details_involved():
    drafts = build_drafts(make_case(losses=["intimate_images"]), TODAY)
    assert drafts.bank_letter is None
    assert drafts.complaint_fields["Category (suggested)"] == "Other cyber crime"
    assert "[add: date of the incident]" in drafts.complaint_text


def test_pdf_renders_with_rupee_and_hindi():
    case = make_case(losses=["money_sent"], total_amount=4999, victim_bank="PhonePe")
    case.statements = ["कल मैंने ₹4,999 भेज दिए"]
    case.drafts = build_drafts(case, TODAY)
    data = render_pdf(case, guidance.immediate_steps(case.details, "hi"))
    assert data.startswith(b"%PDF") and len(data) > 5000


# --- service flow ---


def scripted_llm(answers: dict[str, dict]) -> FakeLLM:
    """CaseUpdate per question: the key is a phrase from the question text, '' for the start."""

    def respond(system, user):
        for phrase, update in answers.items():
            if phrase and phrase in user:
                return update
        return answers.get("", {})

    return FakeLLM({"CaseUpdate": respond})


async def test_full_flow_from_start_to_approval():
    llm = scripted_llm(
        {
            "": {"losses": ["money_sent"], "claimed_identity": "bank officer"},
            "When did this happen": {"incident_date": "2026-11-21", "incident_time": "6 pm"},
            "How much money": {"total_amount": 20000},
            "How did the money go": {"payment_method": "upi"},
            "Which bank": {"victim_bank": "HDFC Bank"},
            "transaction ID": {"transaction_ids": ["612345678901"]},
            "What phone number": {"scammer_contacts": ["9876543210"]},
        }
    )
    service = RecoveryService(MemoryStore(), llm)
    case_id = uuid4()
    case = await service.start(case_id, "A bank officer called and I lost money", None, None)
    assert case.status == "collecting" and case.pending_question == "incident_date"

    answers = ["yesterday 6pm", "20,000", "UPI", "HDFC", "UTR 612345678901", "9876543210"]
    for answer in answers:
        case = await service.reply(case_id, answer)
    # Identity was given at the start (claimed_identity), so it wasn't asked again.
    assert case.status == "review" and case.pending_question is None
    assert "scammer_identity" not in case.asked
    assert case.details.total_amount == 20000 and case.details.scammer_phones == ["+919876543210"]
    assert case.drafts and "612345678901" in case.drafts.complaint_text

    with pytest.raises(WrongStage):
        await service.reply(case_id, "more")

    edited = case.drafts.complaint_text + "\nMy card 4111 1111 1111 1111, OTP is 123456"
    case = await service.approve(case_id, edited, None)
    assert case.status == "approved" and case.approved_at
    assert "4111 1111 1111 1111" not in case.drafts.complaint_text  # edits are redacted too
    assert "OTP is [OTP]" in case.drafts.complaint_text
    assert case.drafts.timeline[-1].what.startswith("Reviewed and approved")


async def test_skip_and_finish():
    service = RecoveryService(MemoryStore(), scripted_llm({"": {"losses": ["money_sent"]}}))
    case_id = uuid4()
    await service.start(case_id, "I lost money", None, "en")
    case = await service.reply(case_id, None, skip=True)
    assert case.pending_question == "total_amount"  # moved on without an answer
    case = await service.reply(case_id, None, finish=True)
    assert case.status == "review" and case.drafts is not None


async def test_works_without_llm_and_when_it_fails():
    for llm in (None, FakeLLM({"CaseUpdate": lambda s, u: (_ for _ in ()).throw(LLMError("x"))})):
        service = RecoveryService(MemoryStore(), llm)
        case_id = uuid4()
        case = await service.start(case_id, "paid 5000 to win.cash@paytm after a call", None, None)
        assert case.status == "collecting" and case.pending_question == "losses"
        assert case.details.scammer_upi_ids == ["win.cash@paytm"]  # rules still work
        case = await service.reply(case_id, "I sent money")
        assert case.statements[-1] == "I sent money"  # the answer is kept for the drafts


async def test_text_is_redacted_before_storage_and_llm():
    llm = scripted_llm({"": {}})
    store = MemoryStore()
    service = RecoveryService(store, llm)
    case_id = uuid4()
    await service.start(case_id, "I told him OTP 482913 and card 4111 1111 1111 1111", None, None)
    stored = store.rows[case_id]
    assert "482913" not in stored.statements[0] and "4111" not in stored.statements[0]
    assert all("482913" not in user for _, _, user in llm.calls)


async def test_start_twice_is_refused():
    service = RecoveryService(MemoryStore(), None)
    case_id = uuid4()
    await service.start(case_id, "lost money", None, None)
    with pytest.raises(CaseExists):
        await service.start(case_id, "again", None, None)


async def test_concurrent_answers_conflict_instead_of_overwriting():
    store = MemoryStore()
    service = RecoveryService(store, None)
    case_id = uuid4()
    await service.start(case_id, "lost money", None, None)
    stale = await store.get(case_id)
    await service.reply(case_id, "yesterday")
    stale.statements.append("late")
    with pytest.raises(CaseConflict):
        await store.save(stale)


# --- API ---


@pytest.fixture
async def client():
    service = RecoveryService(
        MemoryStore(), scripted_llm({"": {"losses": ["money_sent"], "total_amount": 4999}})
    )
    app.dependency_overrides[get_recovery] = lambda: service

    class NoLimit:
        async def hit(self, *a, **k):
            return None

    app.state.rate_limiter = NoLimit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def test_api_flow(client):
    case_id = uuid4()
    base = f"/cases/{case_id}/recovery"
    r = await client.post(f"{base}/start", json={"description": "I paid ₹4999 to a fake buyer"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert "1930" in body["immediate_steps"][0]
    assert body["question"]["key"] == "incident_date"
    assert r.headers["cache-control"] == "no-store"

    assert (await client.post(f"{base}/start", json={"description": "x"})).status_code == 409
    assert (await client.get(f"{base}/drafts")).status_code == 409
    assert (await client.get(f"{base}/pdf")).status_code == 409
    assert (await client.post(f"{base}/reply", json={})).status_code == 422

    r = await client.post(f"{base}/reply", json={"finish": True})
    assert r.json()["status"] == "review"
    drafts = (await client.get(f"{base}/drafts")).json()
    assert "₹4,999" in drafts["complaint_text"]

    r = await client.post(f"{base}/approve", json={"complaint_text": "My edited complaint"})
    assert r.status_code == 200
    assert r.json()["drafts"]["complaint_text"] == "My edited complaint"
    assert r.json()["pdf_url"] == f"{base}/pdf"

    pdf = await client.get(f"{base}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["content-type"] == "application/pdf"

    assert (await client.get(base)).json()["status"] == "approved"
    assert (await client.delete(base)).status_code == 204
    assert (await client.get(base)).status_code == 404


async def test_api_rejects_bad_input(client):
    base = f"/cases/{uuid4()}/recovery"
    assert (await client.post(f"{base}/start", json={"description": "  "})).status_code == 422
    assert (await client.post(f"{base}/start", json={"description": "x" * 6000})).status_code == 422
    assert (await client.post("/cases/not-a-uuid/recovery/start", json={})).status_code == 422
    assert (await client.post(f"{base}/reply", json={"text": "hi"})).status_code == 404
