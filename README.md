# Kavach — AI Scam & Fraud Shield

Send Kavach anything suspicious — an SMS/WhatsApp message, a link, a screenshot, a call recording,
a UPI ID or a phone number — and it investigates it with real checks and tells you, in simple
language, whether it looks like a scam and what to do next. If you've already lost money, it guides
you through recovery.

> Kavach helps you judge risk; it isn't the police or your bank. In an emergency call **1930**.

**Status:** Phase 1 (skeleton) — API with health checks, frontend shell, Docker Compose, CI.
See [SCAM_SHIELD_SPEC.md](SCAM_SHIELD_SPEC.md) for the full plan.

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
