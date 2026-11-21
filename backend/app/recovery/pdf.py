"""The evidence pack as a PDF: what to do now, the timeline, key details and the approved drafts.

Noto Sans (with a Devanagari fallback) is bundled because the built-in PDF fonts have neither
the ₹ sign nor Hindi. Text shaping (via uharfbuzz) is needed for Devanagari conjuncts.
"""

from pathlib import Path

from fpdf import FPDF

from app.recovery.drafts import stamp
from app.recovery.models import RecoveryCase

FONTS = Path(__file__).parent / "fonts"

_NOTICE = (
    "Prepared with Kavach. Kavach has NOT submitted anything on your behalf. To report, call "
    "1930 or file the complaint at cybercrime.gov.in, then send the letter to your bank. Fill in "
    "every [add: ...] before you send."
)
_EVIDENCE_CHECKLIST = [
    "Screenshots of the scammer's messages, profile and payment requests",
    "Bank SMS / email for each debit, and your account statement",
    "Call log showing the scammer's number, date and time",
    "Any links, app names or QR codes they sent",
    "Your 1930 / cybercrime.gov.in acknowledgement number",
]


class _PDF(FPDF):
    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Noto", size=8)
        self.set_text_color(120)
        self.cell(0, 6, f"Kavach evidence pack, page {self.page_no()}", align="C")
        self.set_text_color(0)


def _new_pdf() -> _PDF:
    pdf = _PDF(format="A4")
    pdf.set_margins(18, 16, 18)
    pdf.set_auto_page_break(True, margin=18)
    pdf.add_font("Noto", "", FONTS / "NotoSans-Regular.ttf")
    pdf.add_font("Noto", "B", FONTS / "NotoSans-Bold.ttf")
    pdf.add_font("NotoDeva", "", FONTS / "NotoSansDevanagari-Regular.ttf")
    pdf.add_font("NotoDeva", "B", FONTS / "NotoSansDevanagari-Bold.ttf")
    pdf.set_fallback_fonts(["NotoDeva"])
    pdf.set_text_shaping(True)
    pdf.set_title("Fraud evidence pack")
    pdf.set_creator("Kavach")
    return pdf


def render_pdf(case: RecoveryCase, immediate_steps: list[str]) -> bytes:
    if case.drafts is None:
        raise ValueError("case has no drafts yet")
    drafts = case.drafts
    pdf = _new_pdf()
    pdf.add_page()
    width = pdf.epw

    def heading(text: str) -> None:
        if pdf.get_y() > pdf.h - 50:  # don't leave a heading alone at the bottom of a page
            pdf.add_page()
        pdf.ln(3)
        pdf.set_font("Noto", "B", 13)
        pdf.multi_cell(width, 7, text, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)

    def para(text: str, size: int = 10) -> None:
        pdf.set_font("Noto", "", size)
        pdf.multi_cell(width, 5.2, text, new_x="LMARGIN", new_y="NEXT")

    def bullets(items: list[str], numbered: bool = False) -> None:
        pdf.set_font("Noto", "", 10)
        for i, item in enumerate(items, 1):
            pdf.multi_cell(
                width,
                5.2,
                f"{i}. {item}" if numbered else f"•  {item}",
                new_x="LMARGIN",
                new_y="NEXT",
            )
            pdf.ln(0.8)

    pdf.set_font("Noto", "B", 18)
    pdf.multi_cell(width, 9, "Fraud evidence pack", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Noto", "", 9)
    pdf.set_text_color(90)
    approved = stamp(case.approved_at) if case.approved_at else "not yet approved"
    pdf.multi_cell(
        width, 5, f"Case {case.case_id}  |  Approved: {approved}", new_x="LMARGIN", new_y="NEXT"
    )
    pdf.set_text_color(0)
    pdf.ln(2)
    pdf.set_fill_color(255, 243, 205)
    pdf.set_font("Noto", "", 9.5)
    pdf.multi_cell(width, 5.2, _NOTICE, fill=True, padding=2, new_x="LMARGIN", new_y="NEXT")

    heading("What to do now")
    bullets(immediate_steps, numbered=True)

    heading("Timeline")
    for entry in drafts.timeline:
        pdf.set_font("Noto", "B", 10)
        pdf.multi_cell(width, 5.2, entry.when, new_x="LMARGIN", new_y="NEXT")
        para(entry.what)
        pdf.ln(1)

    if drafts.complaint_fields:
        heading("Key details (for the cybercrime.gov.in form)")
        pdf.set_font("Noto", "", 9.5)
        with pdf.table(col_widths=(1, 2), text_align="LEFT", line_height=5.5) as table:
            for key, value in drafts.complaint_fields.items():
                row = table.row()
                row.cell(key)
                row.cell(value)

    heading("Evidence to keep and attach")
    bullets(_EVIDENCE_CHECKLIST)

    pdf.add_page()
    heading("Complaint (for cybercrime.gov.in or the police)")
    para(drafts.complaint_text)

    if drafts.bank_letter:
        pdf.add_page()
        heading("Letter to your bank")
        para(drafts.bank_letter)

    return bytes(pdf.output())
