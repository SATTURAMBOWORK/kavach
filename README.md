# Kavach — AI Scam & Fraud Shield

Send Kavach anything suspicious — an SMS/WhatsApp message, a link, a screenshot, a call recording,
a UPI ID or a phone number — and it investigates it with real checks and tells you, in simple
language, whether it looks like a scam and what to do next. If you've already lost money, it guides
you through recovery.

> Kavach helps you judge risk; it isn't the police or your bank. In an emergency call **1930**.

**Status:** Phase 2 (text analysis MVP) — `POST /analyze` checks pasted text and returns a verdict.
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

Known limits (Phase 2): text only; Groq's free tier allows roughly 2–3 analyses per minute
(the API waits and retries when rate-limited); no knowledge base or URL reputation lookups yet.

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
cd frontend && npm run lint && npm run build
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
  models/   Pydantic schemas, DB models
  core/     config, logging, DB, redaction, LLM client
backend/tests/
frontend/   React + Vite + TypeScript + Tailwind
data/       advisories, scam taxonomy, labelled examples
evals/      evaluation dataset and metrics
infra/      Dockerfiles, Postgres init
```
