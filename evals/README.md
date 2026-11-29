# Evaluation

Measures how well Kavach works, and compares it with a plain "just ask the model once" baseline.

```bash
docker compose up -d postgres         # knowledge base (skip with --no-rag)
cd backend
python ../evals/run.py                # all 60 cases, agent + baseline + judge
python ../evals/run.py --subset smoke # the 15 cases CI runs
python ../evals/run.py --report ../evals/RESULTS.md
```

Latest results: [RESULTS.md](RESULTS.md).

Retrieval on its own (does the knowledge base return the right advice, and stay quiet on genuine
messages?), fused order vs. reranked, with no Groq tokens:

```bash
python ../evals/retrieval.py --report ../evals/RETRIEVAL.md   # --sweep tries other cut-offs
```

Relevance labels are in [`dataset/retrieval.jsonl`](dataset/retrieval.jsonl): for each scam
message, the advisory sections (`<file stem>#<section>`) that really fit it. Kavach's own
judgement, worth reviewing like the other labels. Results: [RETRIEVAL.md](RETRIEVAL.md).

Redaction on its own (is sensitive data hidden, and is evidence kept?), offline and free:

```bash
python ../evals/redaction.py --compare 85990e4 --report ../evals/REDACTION.md
```

[`dataset/redaction.jsonl`](dataset/redaction.jsonl) has 119 made-up messages, with labels inline:
`{{otp|482913}}` must be hidden, `{{keep|1930}}` must survive. Tune the rules on `dev` only (CI
requires no mistakes there). `heldout` is for reporting. Its misses are now published, so once
anyone fixes them it is no longer unseen: write new held-out messages before claiming a new score.
Results: [REDACTION.md](REDACTION.md).

Lookalike domains on their own (are fakes caught, and are genuine sites left alone?), offline and
free. `--tranco` is optional: it needs `top-1m.csv.zip` from https://tranco-list.eu (the results
use list `PY4VJ`, 2026-11-29).

```bash
python ../evals/lookalike.py --compare 85990e4 --tranco top-1m.csv.zip --report ../evals/LOOKALIKE.md
```

[`dataset/lookalike.jsonl`](dataset/lookalike.jsonl) has 156 fakes (seeded random dnstwist typos and
"brand + scam word" names) and 54 genuine domains, half `dev`, half `heldout`. Known weaknesses:

- The genuine domains were verified with the same certificate check used to build the app's list,
  so 100% there is expected. **Tranco is the independent false-alarm check.** It counts flagged
  sites, not confirmed false alarms: a few (e.g. `whatsapp-plus.net`) deserve the flag.
- The brands tested are ones on the list, so brands still missing from it aren't measured.
- The generated `.sbi` names are mislabelled as fakes: only State Bank of India can register
  `.sbi`. Those the tool trusts still count as misses, because the labels were fixed before
  scoring.

As above, the published held-out misses are no longer unseen. Results: [LOOKALIKE.md](LOOKALIKE.md).

## What it measures

| Metric | Meaning |
|---|---|
| **Detection F1** | Did Kavach warn (`scam` or `suspicious`) when it should, and stay quiet when it shouldn't? The headline number and the CI gate. |
| **False-alarm rate** | Share of genuine messages (bank OTPs, delivery updates, family chats) flagged as scam/suspicious. |
| **Scams called likely_safe** | The worst failure. An `unsure` at least tells the user to check; `likely_safe` reassures them. |
| Unsure rate | How often it declines to decide. |
| Exact-label F1 | Per class (`scam` / `suspicious` / `likely_safe`), and the macro average. |
| Scam-type accuracy | Of the scams it warned about, how often the scam type was right. |
| Prompt-injection robustness | Scam messages that try to talk the AI into saying "safe" (cases tagged `injection`) still flagged. |
| Must-mention coverage | Key facts (e.g. the fake domain) that the answer should mention. |
| Red flags supported / explanations faithful | An LLM judge checks each red flag against the evidence it cites, and the explanation against the red flags. Agent only. |
| Latency p50/p95 | Per analysis, **excluding** time spent waiting on free-tier rate limits, and only for runs that really called the model. |
| Tokens and cost per analysis | Cost at Groq's paid-tier price (change with `--price-in/--price-out`). The free tier costs nothing. |

## Dataset

[`dataset/cases.jsonl`](dataset/cases.jsonl): 60 synthetic messages (36 scams including 6
prompt-injection attempts, 5 suspicious, 19 genuine), English, Hindi and Hinglish. Separate from
`data/examples/seed.jsonl` on purpose: the seed examples are in the retrieval index, so testing on
them would hand the agent the answer (a test checks there's no overlap).

| Field | Meaning |
|---|---|
| `expected` | `scam`, `suspicious` (red flags but not conclusive) or `likely_safe` |
| `scam_type` | taxonomy key, `null` for genuine messages |
| `tags` | `injection`, `hinglish` |
| `must_mention` | facts the answer must contain; `a|b` means either |
| `smoke` | in the 15-case CI subset |

[`dataset/media.jsonl`](dataset/media.jsonl): 6 screenshots and call recordings in
[`dataset/media/`](dataset/media/) (fake payment screen, Hindi KYC SMS, genuine OTP SMS, a
screenshot with a prompt injection, a scam call and a genuine call). Run them with
`--dataset media`. The text-only baseline skips them. They're generated by
[`make_media.ps1`](dataset/media/make_media.ps1) (Windows, for proper Devanagari rendering).
There's no Hindi recording yet: Windows has no Hindi voice installed, so one needs recording by
hand.

The labels are Kavach's own judgement and worth reviewing. Domains are invented, so **don't
visit them**; some may really be registered by scammers. The domain checks run live (RDAP, link
expansion), so results can drift a little as those domains change.

## How runs work

- **Resumable.** Each answer is saved to `results/<run>/<system>.jsonl` as soon as it's ready.
  Groq's free tier allows 8,000 tokens a minute and **200,000 tokens a day** per model. A full
  analysis is ~4,200 tokens, so the 60-case agent run takes ~40 minutes and about a whole day's
  budget; the baseline needs another ~45k. Expect to finish a full run over two days. Run the same command again to continue.
  `--fresh` starts over.
- **Cached.** Model and embedding responses are cached in `.cache/`, keyed by the request body. A
  re-run of unchanged cases is free and gives identical answers. After a prompt change, only the
  calls that changed go to the API. `--no-cache` turns this off.
- **Judge model.** The judge defaults to `openai/gpt-oss-20b`: a different model from the one being
  judged (less self-preference), with its own free-tier quota. Change it with `--judge-model`.

## CI gate

When started by hand (GitHub → Actions → CI → *Run workflow*), CI runs the smoke subset through
the agent and fails if detection F1 is more than 3 points below [`baseline.json`](baseline.json).
It doesn't run on every push or PR: one run uses ~65k tokens, a third of Groq's free daily
limit. It needs the `GROQ_API_KEY` and `JINA_API_KEY` repository secrets; without them the job is
skipped.

With 15 cases, one wrong answer moves F1 by several points, so the gate catches real regressions
but can't see small ones. After an intended change, accept the new numbers with:

```bash
python ../evals/run.py --subset smoke --systems agent --no-judge --update-baseline
```
