# Kavach — AI Scam & Fraud Shield

Send Kavach anything suspicious — an SMS/WhatsApp message, a link, a screenshot, a call recording,
a UPI ID or a phone number — and it investigates it with real checks and tells you, in simple
language, whether it looks like a scam and what to do next. If you've already lost money, it guides
you through recovery.

> Kavach helps you judge risk; it isn't the police or your bank. In an emergency call **1930**.

**Status:** Phase 8 — a mobile-first app (English and Hindi) on top of the API below.
`POST /analyze` checks pasted text, screenshots and call recordings,
looks up links, phone numbers and UPI IDs, and cites official advisories. `POST /reports` lets
users report scammers. Recovery mode guides someone who has already lost money, and drafts their
cybercrime complaint and bank letter. An evaluation suite measures accuracy.
See [PHASES.md](PHASES.md) for progress and [SCAM_SHIELD_SPEC.md](SCAM_SHIELD_SPEC.md) for the
full plan.

## Setup

Copy `.env.example` to `.env` and set `GROQ_API_KEY` (free key from https://console.groq.com/keys).
Without it the API still starts, but `/analyze` returns 503.

## Try it

Open http://localhost:8000/docs → `POST /analyze` → *Try it out*, paste a message into `text`.
Or from a terminal:

```bash
curl -X POST http://localhost:8000/analyze -F "text=Your SBI account will be blocked today. Update KYC at http://sbi-kyc-update.in"
```

Screenshots and recordings (WhatsApp voice notes work too):

```bash
curl -X POST http://localhost:8000/analyze -F "image=@payment.png" -F "text=A buyer sent me this"
curl -X POST http://localhost:8000/analyze -F "audio=@call.ogg"
```

The response has the `verdict` (label, confidence, scam type, red flags with evidence, what to
do), a plain-language `explanation`, and `checks` — every check Kavach ran and what it found.

## How an analysis works

```
text ─► redact OTP/card/account/Aadhaar ─► extract links, numbers, UPI IDs, amounts, orgs
     ─► classify_intent ─► plan_checks ─► run_tools ─► decide_verdict ─► explain
```

| Tool | What it checks |
|---|---|
| `check_lookalike_domain` | Domain imitating a bank/brand/government site (misspelling, lookalike characters, brand name in an unofficial domain) |
| `get_domain_age` | Registration date via RDAP; flags domains under 30 days old |
| `expand_short_url` | Where a short link really goes — headers only, never loads the page, refuses private addresses |
| `detect_pressure_tactics` | Urgency, threats, secrecy, fake authority, too-good-to-be-true — with exact quotes |

Design choices:
- **Tools are picked by rules, not by the LLM.** Cheaper, predictable, and scammer-written text
  can't talk the agent into skipping a check. Results can trigger follow-ups (a short link's real
  destination gets its own checks), capped at 8 tool calls.
- **Product rules are enforced in code, not just asked of the model:** red flags that don't cite a
  successful tool are dropped, a "scam" with no evidence becomes "unsure", and low confidence
  becomes "unsure". Pressure-tactic quotes that don't appear in the message are discarded.
- **User text is untrusted:** it is redacted first, wrapped in delimiters, and every prompt tells
  the model never to follow instructions inside it.

## Knowledge base (Phase 3)

`data/` holds what verdicts can draw on:

| Path | What | Citable as evidence? |
|---|---|---|
| `data/advisories/*.md` | Official guidance (CERT-In, RBI, I4C, …) with source URL and date | Yes — red flags link to the `source_url` |
| `data/taxonomy.yaml` | Kavach's scam types with typical phrases and advice | No (our own reference) |
| `data/examples/seed.jsonl` | Labelled example messages (synthetic, for review) | No — only used to pick the scam type |

Load it into Postgres (needs `JINA_API_KEY` and the database running):

```bash
docker compose up -d postgres redis
cd backend && python -m app.rag.ingest      # or: docker compose exec api python -m app.rag.ingest
```

Re-run after editing anything in `data/`; unchanged documents are skipped.

Search is **hybrid**: pgvector similarity (meaning, works across Hindi/English) plus Postgres
full-text search (exact words), merged with Reciprocal Rank Fusion. A red flag may cite an advisory
only if the search actually returned it — anything else is dropped in code.

## Screenshots and recordings (Phase 5)

Both use the same Groq key and are free on Groq's free tier.

| Input | How | Limits |
|---|---|---|
| Screenshot (PNG/JPEG/WebP) | Checked to be a real image, re-encoded (strips metadata such as GPS location) and scaled to ≤ 2048 px, then read by a vision model (`qwen/qwen3.8-27b`) | 10 MB |
| Recording (MP3, M4A, WAV, OGG/Opus, WebM, FLAC) | File type checked from its first bytes, then transcribed by Whisper (`whisper-large-v3`) | 15 MB, first 5,000 characters analysed |

The text read from the image, or the transcript, then goes through exactly the same steps as
pasted text (redaction, extraction, tools, knowledge base). What the vision model noticed (e.g.
a payment "success" screen whose transaction ID is "pending") becomes a `read_screenshot` check
that the verdict can cite as evidence. With a file, `text` is an optional note analysed with it.

Replies come in the language of the message: Hindi (Devanagari) messages, screenshots and
recordings get Hindi answers. Pass `lang=hi` or `lang=en` to choose. If Whisper writes Hindi speech
in Urdu script (a known quirk), Kavach transcribes it again as Hindi.

Privacy: the vision and speech models see the original file (unavoidable). Everything derived
from it is redacted before it is logged or sent anywhere else, and files are never stored.

## Links, numbers, UPI IDs and community reports (Phase 6)

| Tool | What it checks | Needs |
|---|---|---|
| `check_url_reputation` | Google Safe Browsing, VirusTotal and URLhaus blocklists, plus Kavach users' reports of the website. Lookups only: links are never submitted for scanning. Cached 24 h. | Each provider only if its free key is in `.env`; reports work without any key |
| `check_phone_number` | Country and line type (mobile, landline, VoIP, ...) offline via libphonenumber. A foreign number posing as an Indian bank or police is called out. Plus reports. | Nothing |
| `check_upi_handle` | Valid format, which app/bank the handle belongs to, bait words in the name ("refund", "cashback", "rbi"...). Plus reports. | Nothing |

Anyone can report a scammer's number, UPI ID or link:

```bash
curl -X POST http://localhost:8000/reports -H "content-type: application/json"   -d '{"kind": "phone", "value": "+92 300 1234567", "scam_type": "digital_arrest"}'
```

Reports are unverified, so they're handled carefully:
- A value only counts as reported once **3 different people** have reported it (in the last 180
  days). Below that, Kavach says "too few reports to be confirmed" and the verdict may not cite it.
- Reporters are stored only as a salted hash of their IP. The same person reporting twice
  counts once, and there are no free-text notes.
- 10 reports per hour and 30 per day per IP. If Redis is down, reporting pauses rather than
  running unlimited. Official websites can't be reported.

## The app (Phase 8)

Open http://localhost:5173 (`docker compose up`, or see "Run without Docker").

- **Home:** one big box for a message, link, number or UPI ID, plus buttons to add a screenshot
  or a call recording.
- **Result:** progress while Kavach checks ("Checking links, numbers and UPI IDs…"), then the
  verdict stamped in its colour, how sure Kavach is, the scam type, the explanation appearing
  word by word, what to do, each red flag with its evidence ("why"), and what was checked.
- **"I already paid or shared details"** opens recovery: urgent steps with a Call 1930 button,
  chat-style questions (skip any, or stop early), then the timeline, copy-ready form answers
  and editable drafts with a count of gaps left to fill, approve, and the PDF.
- English/Hindi switch, bigger-text switch, and a Call 1930 bar on every screen. The back
  button works. An unfinished recovery case can be continued from the home screen.

The app uses `POST /analyze/stream` (Server-Sent Events) so progress and the explanation
arrive as they happen. `POST /analyze` still returns everything at once, for scripts and evals.

When Groq's free tier is used up, Kavach says so at once ("busy, try again in a few minutes")
instead of retrying for a minute; recovery keeps working without the AI.

## Recovery mode (Phase 7)

For someone who has **already** lost money or shared details (`/analyze` returns
`"intent": "recovery"` when that's what the user describes).

```bash
CASE=$(python -c "import uuid; print(uuid.uuid4())")   # or the case_id from /analyze
curl -X POST localhost:8000/cases/$CASE/recovery/start -H "content-type: application/json" \
  -d '{"description": "Someone from SBI called, I shared the OTP and lost Rs 24,500"}'
curl -X POST localhost:8000/cases/$CASE/recovery/reply -H "content-type: application/json" \
  -d '{"text": "yesterday around 6 pm"}'                 # or {"skip": true} / {"finish": true}
curl localhost:8000/cases/$CASE/recovery/drafts
curl -X POST localhost:8000/cases/$CASE/recovery/approve -H "content-type: application/json" -d '{}'
curl -o evidence.pdf localhost:8000/cases/$CASE/recovery/pdf
curl -X DELETE localhost:8000/cases/$CASE/recovery    # erase the case
```

1. **What to do right now** comes back immediately, before any questions: call 1930 first
   when money is involved, then the bank, block the card, remove a remote-access app, and so on,
   depending on what happened. These steps are fixed rules (English or Hindi), not AI text.
2. **Questions, only for what's missing.** The first description often answers most of them.
   Each detail is asked at most once, and any can be skipped. The LLM only reads answers into
   fields (relative dates like "परसों" become real dates). Code keeps a phone number, UPI ID or
   transaction ID only if it really appears in what the user wrote.
3. **Drafts.** A complaint for cybercrime.gov.in, a letter to the bank (when banking details or
   money were involved), copy-ready form fields and a timeline. They're built from templates,
   so every sentence comes from something the user said. Gaps stay as visible `[add: ...]`
   markers. Drafts are in English, which is what banks and the portal expect; the user's own
   words are quoted as written.
4. **Review and approve.** The user edits and approves. **Kavach never submits anything.**
   `GET .../pdf` then gives an evidence pack (Hindi and ₹ render correctly).

Cases are saved in Postgres, so the user can close the app and resume later, even after a
server restart (`GET /cases/{id}/recovery`). Everything is redacted first, edits included, so an
OTP, card number or Aadhaar typed anywhere is never stored. Cases are deleted after 30 days. The
case ID is the only key, so keep it private. If the LLM is down, recovery still works: answers
are saved and simple rules pick out numbers and UPI IDs.

## Evaluation (Phase 4)

`python evals/run.py` measures accuracy against 60 labelled messages and compares the agent with
a single-prompt baseline. On the latest run the agent had **no false alarms on 19 genuine
messages, against 21% for the baseline**, with detection F1 98.8% vs 94.1%. Latest results are
in [evals/RESULTS.md](evals/RESULTS.md); details are in [evals/README.md](evals/README.md).

Known limits: Groq's free tier allows roughly 1–2 analyses per minute
(the API waits and retries when rate-limited); Romanised Hindi ("Hinglish") is answered in English.

## Run with Docker

```bash
docker compose up --build
```

| Service  | URL                          |
|----------|------------------------------|
| Frontend | http://localhost:5173        |
| API      | http://localhost:8000/health |
| API docs | http://localhost:8000/docs   |

`/health` says the API process is up; `/ready` also checks Postgres (with pgvector) and Redis.

## Run without Docker

You still need Postgres + Redis for `/ready` to pass — easiest is
`docker compose up postgres redis`.

```bash
# Backend
cd backend
python -m venv .venv
.venv\Scripts\activate          # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt
uvicorn app.main:app --reload

# Frontend (second terminal)
cd frontend
npm install
npm run dev
```

## Tests and lint

```bash
cd backend && ruff check . && ruff format --check . && pytest
cd frontend && npm run lint && npm test && npm run build
```

CI (`.github/workflows/ci.yml`) runs the same on every push and pull request.

## Repo layout

```
backend/app/
  api/      FastAPI routers
  agent/    LangGraph graphs, nodes, prompts
  tools/    one file per investigation tool
  ingest/   input normaliser (text, image, audio)
  rag/      knowledge-base ingestion and retrieval
  recovery/ recovery mode: questions, drafts, PDF, case store
  models/   Pydantic schemas, DB models
  core/     config, logging, DB, redaction, LLM client
backend/tests/
frontend/   React + Vite + TypeScript + Tailwind
data/       advisories, scam taxonomy, labelled examples
evals/      evaluation dataset and metrics
infra/      Dockerfiles, Postgres init
```
