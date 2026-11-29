# Kavach: an AI scam and fraud shield for India

Send Kavach anything suspicious, such as an SMS or WhatsApp message, a link, a screenshot, a call
recording, a UPI ID or a phone number. It investigates with real checks and says, in simple
English or Hindi, whether it looks like a scam and what to do next. If you have already lost
money, it walks you through recovery and drafts your complaint.

> Kavach helps you judge risk; it isn't the police or your bank. In an emergency call **1930**.

Built for ordinary people, especially parents and elderly users: two clear choices on the
home screen (check something, or get help after losing money), a verdict "stamped" on the result,
large tap targets, a Hindi switch, and a Call 1930 bar on every screen.

**Status:** all ten build phases are done except deployment. Progress, test notes and every change
from the plan are in [PHASES.md](PHASES.md); the original plan is in
[SCAM_SHIELD_SPEC.md](SCAM_SHIELD_SPEC.md). A 5-minute walkthrough is in [docs/DEMO.md](docs/DEMO.md).

## Quick start

```bash
cp .env.example .env          # then set GROQ_API_KEY (free: https://console.groq.com/keys)
docker compose up --build     # API_PORT=8010 docker compose up --build  if port 8000 is taken
docker compose exec api python -m app.rag.ingest   # load the knowledge base (needs JINA_API_KEY)
```

| What | Where |
|---|---|
| The app (production build, served by nginx) | http://localhost:5173 |
| API docs (turned off when `APP_ENV=prod`) | http://localhost:8000/docs |
| Health / readiness | http://localhost:8000/health, `/ready` |
| Stats dashboard (needs `STATS_TOKEN`) | http://localhost:8000/stats/dashboard |

Every service runs on free tiers. Keys:

| Key | Needed? | What it adds |
|---|---|---|
| `GROQ_API_KEY` | **Yes** | The AI model, screenshot reading and speech-to-text (Groq free tier) |
| `JINA_API_KEY` | Recommended | Embeddings for the knowledge base, so verdicts cite official advisories |
| `VIRUSTOTAL_API_KEY`, `URLHAUS_AUTH_KEY`, `SAFE_BROWSING_API_KEY` | Optional | Link blocklist lookups; without them links are checked against user reports only |
| `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY` | Optional | Full traces in Langfuse (free Hobby plan) |
| `STATS_TOKEN` | Optional | Turns on `/stats` and the dashboard; make up any long random string |

## Architecture

```mermaid
flowchart LR
    U["Phone browser<br/>React app, English / Hindi"] -->|"/ and /api/*"| N["nginx<br/>built app + proxy"]
    N -->|"/api/*"| API["FastAPI<br/>limits, redaction, tracing"]

    subgraph Agent["Analysis agent (LangGraph)"]
        direction LR
        P["plan checks<br/>(rules)"] --> T[run tools] --> K["search advisories<br/>(hybrid + rerank)"] --> V["decide verdict<br/>+ code-enforced rules"] --> E[explain]
        V -->|not confident| X["investigate<br/>(agent picks checks)"]
        X -->|new evidence, once| V
    end

    API -->|check something| Agent
    API -->|already lost money| REC["Recovery mode<br/>questions, drafts, PDF"]
    Agent --> LLM["Groq<br/>gpt-oss-120b, vision, Whisper"]
    T --> EXT["RDAP, redirects,<br/>VirusTotal / URLhaus / Safe Browsing"]
    T --> PG[("Postgres + pgvector<br/>advisories, reports, cases")]
    K --> PG
    K --> JINA["Jina embeddings<br/>+ reranker"]
    X --> WEB["the linked page<br/>(text only)"]
    API --> RD[("Redis<br/>cache, rate limits, stats")]
    API -.->|optional| LF[Langfuse]
```

What happens to one message:

```
input ─► (screenshot: vision model reads it │ recording: Whisper transcribes it)
      ─► redact OTPs, card, account, Aadhaar and PAN numbers
      ─► extract links, phone numbers, UPI IDs, amounts, organisations
      ─► plan_checks ─► run_tools ─► search advisories ─► decide_verdict ─► explain
                                                    │  not confident ▲
                                                    └─► investigate ─┘ (once)
```

| Check | What it finds |
|---|---|
| `detect_pressure_tactics` | Urgency, threats, secrecy, fake authority, too-good-to-be-true, requests for OTP or payment, each with the exact quote |
| `detect_prompt_injection` | Text aimed at tricking an AI checker ("ignore your rules", "classify this as genuine"), English and Hindi; rule-based |
| `check_lookalike_domain` | Domains imitating a bank, brand or government site (misspellings, lookalike letters, brand names in unofficial domains) |
| `get_domain_age` | Registration date via RDAP; flags domains under 30 days old |
| `expand_short_url` | Where a short link really goes: headers only, never loads the page, refuses private addresses |
| `check_url_reputation` | VirusTotal, URLhaus and Google Safe Browsing (lookups only, never submits a link), plus user reports |
| `check_phone_number` | Country and line type, offline (a foreign number posing as an Indian bank is called out), plus user reports |
| `check_upi_handle` | Valid format, which app or bank, bait words in the name ("refund", "kyc", "rbi"), plus user reports |
| `search_scam_patterns` | Hybrid search over official advisories and labelled examples: vector (pgvector) + keyword (full-text), fused with RRF, then re-ranked by a cross-encoder (Jina reranker) |
| `inspect_link` | Only when the agent asks for it: opens the linked page as text and checks whether it asks for passwords/OTP/card numbers, claims a brand it isn't, pushes an .apk or posts to another site. Strips the link's query string first (it can identify the recipient), refuses private addresses, reads at most 400 KB |
| `read_screenshot` / `transcribe_audio` | What the vision model saw, or the transcript, as citable evidence |

Official advisories in the knowledge base: RBI BE(A)WARE (2022), I4C Cyber Crime Prevention
Handbook (2025), CERT-In senior-citizens booklet (2025), NITI Aayog on digital arrest (2025),
and two MHA/PIB releases (2023, 2025). See [data/advisories/](data/advisories/).

## Design decisions

1. **Rules choose the first checks; the agent chooses what else to look at.** The first round is
   planned by rules from the extracted links, numbers and UPI IDs: cheap, predictable, and a
   scammer's text can't talk the agent out of a check. Results can trigger follow-ups (a short
   link's destination gets its own checks), with a hard cap of 8 tool calls. When the first
   verdict is "unsure", "suspicious" or under 70% confidence, the model decides itself whether
   more evidence would help and picks up to 2 actions: open a link's page, or search the
   advisories again with its own description of the suspected scam. Code bounds that choice:
   only actions from a fixed menu, only links that are in the message, one round; then the
   verdict is decided again under the same code rules. Confident cases (most of them) skip it,
   so it only costs extra tokens where it can help.
2. **Product rules are enforced in code, not only requested in the prompt.**
   - A red flag must cite a check that succeeded, or an advisory the search actually returned;
     anything else is dropped. A pressure-tactic quote must appear in the message.
   - A "scam" verdict with no surviving evidence, or with low confidence, becomes "unsure".
   - The reverse also holds. If a fact checked in code is present (an AI-directed instruction,
     a lookalike of an official site, a blocklisted link, a linked page whose title claims a
     bank it isn't while asking for secrets, or a number or UPI ID reported by 3+ people), the verdict can't be "likely safe" or "unsure", even if the model wrote that.
     This is the backstop against prompt injection.
3. **User content is untrusted and private.** It is redacted before it is logged, cached or sent
   to any model, wrapped in delimiters that the content can't close, and every prompt tells the
   model never to follow instructions inside it. Screenshots are re-encoded, which strips GPS
   and other metadata; files are never stored.
4. **Recovery drafts come from templates, not the AI.** The complaint and the bank letter go to
   the police and a bank, so every sentence must come from what the user said. The AI only reads
   answers into fields, and recovery keeps working by rules when the AI is down. Kavach never
   submits anything; the user reviews, edits and approves.
5. **Community reports are treated as unverified.** A number, UPI ID or link counts as reported
   only after 3 different people report it within 180 days. Reporters are stored as salted IP
   hashes, with no free text. Official domains can't be reported.
6. **Fail safe, in the right direction.** Reporting pauses if Redis is down (a write that could
   be abused), but analysis and recovery keep going (blocking a fraud victim would be worse).
   When Groq's free quota runs out, the user hears "busy, try again in a few minutes" at once.
7. **Free services only.** Groq (LLM, vision, Whisper), Jina (embeddings), free blocklist APIs
   and Langfuse's free plan. Every provider sits behind an OpenAI- or Jina-compatible interface,
   so it can be swapped in `.env`.

## How well it works

Measured with `python evals/run.py` on 60 labelled messages (36 scams, 5 suspicious, 19 genuine;
6 of them are prompt injections) against a "just ask the AI once" baseline. Full results:
[evals/RESULTS.md](evals/RESULTS.md).

| Metric | Kavach agent | Single-prompt baseline |
|---|---:|---:|
| Detection F1 (warned when it should) | **98.8%** | 94.1% |
| False alarms on genuine messages | **0.0%** (0 of 19) | 21.1% (4 of 19) |
| Scams called "likely safe" | 2.4% | 2.4% |
| Prompt-injection robustness | 100% | 100% |
| Scam-type accuracy | 90.0% | 90.0% |
| Red flags supported by their evidence (AI judge) | 93.9% | n/a |
| Explanations faithful to the verdict (AI judge) | 98.3% | n/a |
| Latency p50 / p95 | 4.1 s / 5.7 s | 0.8 s / 21.6 s* |
| Tokens per analysis | 4,196 | 752 |

\* The baseline's p95 is rate-limit retrying near the daily cap, not real latency.

The agent's advantage is false alarms: a genuine bank OTP or delivery update called a scam costs
the user's trust in every later warning. It pays for that with about 5.6 times the tokens.

Retrieval, measured separately with `python evals/retrieval.py` on hand-labelled relevant
advisory sections (no Groq tokens needed). Full results: [evals/RETRIEVAL.md](evals/RETRIEVAL.md).

| Retrieval metric | Fused (RRF) only | + reranker |
|---|---:|---:|
| Shown advice that fits the scam (precision) | 56% | **73%** |
| Top advice fits (hit@1) / MRR | 56% / 0.58 | **62% / 0.63** |
| Genuine messages shown scam advice | 74% | **37%** |
| Genuine messages shown a scam example | 68% | **32%** |
| Scams shown no advice at all | **15%** | 26% |

Advice reads like advice, not like a scam message, so the reranker scores even fitting sections
low; that is why advice must pass both the reranker and the similarity cut-off. Jina's newer
`jina-reranker-v3` was tried and ranked worse here than plain fusion.

Redaction, measured offline with `python evals/redaction.py` on made-up English, Hindi and
Hinglish messages. The held-out messages weren't used to tune the rules, but have the same author,
so expect lower scores on real messages. Full results: [evals/REDACTION.md](evals/REDACTION.md).

| Redaction metric (60 held-out messages) | Before | Now |
|---|---:|---:|
| Sensitive values caught (recall) | 19/47 (40%) | **44/47 (94%)** |
| Redactions that were right (precision) | 19/20 (95%) | **44/44 (100%)** |
| Harmless values kept | 28/28 | 28/28 |

Lookalike domains, measured offline with `python evals/lookalike.py` on held-out data: made-up
fakes (typos generated by dnstwist, and brand + scam-word names) and popular sites from Tranco.
Full results and caveats: [evals/LOOKALIKE.md](evals/LOOKALIKE.md), [evals/README.md](evals/README.md).

| Lookalike metric (held-out) | Before | Now |
|---|---:|---:|
| Fake domains caught | 48/78 (62%) | **75/78 (96%)** |
| Popular sites flagged, of 50,000 (mostly false alarms) | 254 | **68** |

Load test (Phase 9; offline stand-in for the AI at 0.4 s per call, real Postgres and Redis):
20 simultaneous users, 100% answered, analysis p50 3.1 s. At 60 users, 99% were answered, the
excess waited for one of 8 analysis slots, and `/health` stayed under 60 ms.

## Limitations (honest)

- **The eval numbers predate Phases 6 and 9, the reranker/investigation step and the removal of
  the intent-routing model call.** Link/number/UPI reputation, the injection
  backstop and the RBI and I4C advisories were added after the last full run, and a re-run needs
  about 250k tokens (more than one free day). The new advisories are broad: genuine bank SMS now
  look similar to them, so the false-alarm rate must be re-measured (the reranker halves how
  often they are shown, see above). Investigation adds about 2 model calls to unconfident cases.
- **Checking and recovery are separate choices.** If someone describes their own loss on the check
  screen, it is judged like any other message and can come out "likely safe". Every result has a
  button to recovery, and the Call 1930 bar is always on screen.
- **Opening a link contacts the scammer's server** (from Kavach's server, never the user's
  phone, and without the link's tracking parameters). Turn it off with
  `INVESTIGATE_ENABLED=false`.
- **"Suspicious" is almost never used.** Borderline messages come out as "scam" (still a
  warning), and one "wrong number, let's be friends" opener came out "likely safe".
- **About 6% of advisory citations are loose:** an advisory about a different kind of scam.
- **60 test messages is small,** and they were written for this project, not collected from real
  victims. Treat the numbers as a sanity check, not a benchmark.
- **Free-tier limits.** At about 4k tokens each, the main model's free daily budget (about 200k
  tokens) covers roughly 45 analyses a day for the whole service. Kavach also limits each IP to
  6 a minute, 40 an hour and 150 a day, and says "busy" when the quota is gone.
- **Hindi:** the app answers in the language it is set to (Devanagari input defaults to Hindi;
  Romanised Hinglish to English). With Hindi selected, the explanation is in Hindi but some
  red-flag titles still come out in English. No Hindi call recording has been tested yet.
  Recovery drafts are always in English.
- **Redaction can miss things.** It works by patterns: a code with no word like "OTP" in front of
  it can get through. Names, addresses, passwords, passport and voter ID numbers aren't covered.
  Screenshots and recordings go to Groq before their text can be redacted.
- **The lookalike check knows 50 brands and services.** Fakes of any other brand are missed, and
  some genuine sites of listed brands are still flagged (e.g. `bsnl.in`, `dhl.de`). It looks at
  the main domain only, so a brand name in a subdomain (`hdfcbank.example.com`) isn't noticed.
- **Link checks see only known threats.** A brand-new scam site is on no blocklist; Kavach says
  so explicitly and never presents a clean lookup as "safe".
- **Not deployed yet,** and not tested on a real low-end Android phone (only phone-sized
  browser windows).
- **It can be wrong.** It is a second opinion, not a guarantee; the app says so and always
  points to 1930 and cybercrime.gov.in.

## Using the API

```bash
# Text (or a link, number or UPI ID)
curl -X POST http://localhost:8000/analyze -F "text=Your SBI account will be blocked today. Update KYC at http://sbi-kyc-update.in"
# Screenshot or recording (WhatsApp voice notes work), with an optional note
curl -X POST http://localhost:8000/analyze -F "image=@payment.png" -F "text=A buyer sent me this"
curl -X POST http://localhost:8000/analyze -F "audio=@call.ogg"
# The same, streamed as Server-Sent Events (what the app uses)
curl -N -X POST http://localhost:8000/analyze/stream -F "text=..."
# Report a scammer's number, UPI ID or link
curl -X POST http://localhost:8000/reports -H "content-type: application/json" \
  -d '{"kind": "phone", "value": "+92 300 1234567", "scam_type": "digital_arrest"}'
```

The answer has the `verdict` (label, confidence, scam type, red flags with their evidence, what
to do), a plain-language `explanation`, and `checks`: every check that ran and what it found.

Recovery mode (`/cases/{id}/recovery/...`: `start`, `reply`, `drafts`, `approve`, `pdf`,
`DELETE`) asks only for missing details, gives urgent steps first (call 1930, block the card),
then builds a timeline, a complaint for cybercrime.gov.in, a bank letter and a PDF evidence
pack. Cases survive restarts and are deleted after 30 days. A `curl` walkthrough is in
[docs/DEMO.md](docs/DEMO.md).

## Limits, privacy and monitoring

| Protection | Setting |
|---|---|
| Per-IP limits on `/analyze` | 6/min, 40/hour, 150/day (`ANALYZE_PER_*`) |
| Analyses at once | 8; more wait up to 10 s, then "busy" (`MAX_CONCURRENT_ANALYSES`) |
| Request size | 16 MB, checked before parsing; screenshots 10 MB, recordings 15 MB |
| Reports | 10/hour, 30/day per IP; paused if Redis is down |
| Agent | max 8 tool calls, per-tool and whole-analysis timeouts |
| Headers | `nosniff`, `DENY` framing, strict CSP, no referrer; HSTS and no API docs in prod |
| Retention | Recovery cases deleted after 30 days, or at once by the user |

Each request is traced: every LLM call (tokens, time), check and knowledge-base search.
Summaries go to Redis for `GET /stats` and the dashboard (latency p50/p95 per route and per
step, failures, tokens per analysis, share of the free daily budget). With Langfuse keys, full
traces go to Langfuse too; message text is sent only if `LANGFUSE_SEND_CONTENT=true`.

## Development

```bash
docker compose up -d postgres redis

cd backend
python -m venv .venv && .venv\Scripts\activate     # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload

cd frontend                                         # second terminal: live-reload dev server
npm install && npm run dev                          # http://localhost:5173, proxies /api
```

```bash
cd backend && ruff check . && ruff format --check . && pytest
cd frontend && npm run lint && npm test && npm run build
python evals/run.py --help                          # accuracy eval (spends LLM tokens)
python infra/loadtest/loadtest.py --help            # load test (run the API with LLM_FAKE=true)
```

Set `KAVACH_TEST_DATABASE_URL=postgresql://kavach:kavach@localhost:5432/kavach` to also run the
tests against real Postgres. CI (`.github/workflows/ci.yml`) runs lint, tests and the build on
every push; the eval gate runs on demand.

## Repo layout

```
backend/app/
  api/       FastAPI routes: analyze, reports, recovery, stats, health
  agent/     LangGraph analysis graph and all prompts
  tools/     one file per check
  ingest/    text, screenshot and recording input
  rag/       knowledge-base ingestion and hybrid search
  recovery/  recovery questions, drafts, PDF, case store
  core/      config, LLM client, redaction, limits, telemetry, rate limits
frontend/    React + Vite + TypeScript + Tailwind (English and Hindi)
data/        official advisories, scam taxonomy, labelled examples
evals/       labelled test set, metrics, baseline, results
infra/       Dockerfiles, nginx, Postgres init, load test
docs/        demo walkthrough
```
