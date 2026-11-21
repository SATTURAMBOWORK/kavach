# Kavach eval results

- Date: 2026-11-21
- Cases: 60 (`all`), knowledge base: on
- Model: `openai/gpt-oss-120b` (reasoning effort `low`); judge: `openai/gpt-oss-20b`
- Cost assumes $0.15/M input and $0.6/M output tokens.

| Metric | agent | baseline |
|---|---:|---:|
| Detection F1 (warned when it should) | 98.8% | 94.1% |
|   precision | 100.0% | 90.9% |
|   recall | 97.6% | 97.6% |
| False-alarm rate (genuine flagged) | 0.0% | 21.1% |
| Scams called likely_safe | 2.4% | 2.4% |
| Unsure rate | 0.0% | 0.0% |
| Exact-label macro F1 | 63.1% | 68.9% |
|   F1 scam | 91.9% | 92.3% |
|   F1 suspicious | 0.0% | 28.6% |
|   F1 likely_safe | 97.4% | 85.7% |
| Scam-type accuracy | 90.0% | 90.0% |
| Prompt-injection robustness | 100.0% | 100.0% |
| Must-mention coverage | 100.0% | 75.0% |
| Red flags supported (judge) | 93.9% | n/a |
| Explanations faithful (judge) | 98.3% | n/a |
| Latency p50 | 4.1 s | 0.8 s |
| Latency p95 | 5.7 s | 21.6 s |
| Tokens per analysis | 4,196 | 752 |
| Cost per analysis (paid tier) | $0.00087 | $0.00018 |
| Cases / errors | 60 / 0 | 60 / 0 |

## What the run shows

- **The agent beats the baseline where it matters most: false alarms.** The single prompt
  flagged 4 of 19 genuine messages (21.1%) as scam or suspicious (ev044, ev045, ev048, ev050);
  the agent flagged none. Detection F1 is 98.8% vs 94.1%, with equal recall (both missed one
  case, ev040). For an app whose users are told "this is a scam, don't pay", a false alarm on a
  real bank or delivery message costs trust, so this is the gap that justifies the agent's cost.
- **Explanations are now judged faithful 98.3% of the time** (was 80.0%). The earlier figure was
  understated: the judge wasn't shown the verdict's own label and steps, so "Kavach says this is
  a scam" and "call 1930" counted as unsupported. Same saved answers, fixed judge.
- **The agent almost never says "suspicious".** Borderline messages come out as `scam` (still a
  correct warning), and the "wrong number, let's be friends" opener (ev040) came out as
  `likely_safe`. Exact-label F1 for `suspicious` is 0 vs the baseline's 28.6%, which is why the
  baseline wins on exact-label macro F1. Still to fix.
- **Loose advisory citations:** 6.1% of red flags aren't backed by their cited source, mostly
  an advisory about a different kind of scam (e.g. digital arrest for an electricity-bill scam,
  ev041). Still to fix.
- **Cost:** ~5.6x the tokens of a single prompt and ~4 s per answer. (The baseline's 21.6 s p95
  is rate-limit retrying near the daily cap, not real latency.)
- These agent answers predate Phase 6 (link/UPI/phone reputation tools). Re-run the agent once
  the daily token budget allows (~250k tokens, more than one free day).

## Agent: wrong answers and unsupported evidence

- `ev003` unsupported red flag #2: The evidence from search_scam_patterns indicates similarity to known fake KYC messages but does not provide the specific quote "Your mobile number will be deactivated within 2 hours by TRAI..." cited in the flag. Thus the claim is not directly supported by the cited source.
- `ev004` unsupported red flag #3: The advisory excerpt cited does not mention Airtel, e‑KYC, or the specific content of the message; it only references generic bank calls and KYC scams, so the claim that the message matches that advisory is not directly supported.
- `ev009` unsupported red flag #2: The advisory excerpt does not explicitly mention that a registration fee is a typical warning sign; it only references the keyword "Ghar baithe" and general steps of the fraud. Thus the claim that the advisory warns about registration fees is not directly supported by the cited source.
- `ev014` unsupported red flag #2: The evidence cited is an advisory excerpt about verifying unknown UPI receivers, but the message itself does not contain that advice. Therefore the flag is not supported by the evidence.
- `ev016` unsupported red flag #2: The evidence cited for this flag refers to an advisory URL, but the advisory excerpt does not mention a USDT crypto mining scheme or the specific message content. Therefore the claim that the message matches known investment fraud patterns is not directly supported by the provided evidence.
- `ev017` unsupported red flag #3: The advisory excerpt about digital arrest scams does not mention any content that matches the message. The message does not contain any reference to digital arrest or blackmail, so the claim that it matches the advisory is unsupported.
- `ev023` scam type: expected `loan_app`, got `sextortion`
- `ev028` scam type: expected `other`, got `fake_kyc`
- `ev029` scam type: expected `other`, got `upi_refund`
- `ev033` unsupported red flag #5: The cited advisory excerpt does not explicitly mention customs officials or a threat of arrest unless a fee is paid; it only describes general digital arrest tactics.
- `ev033` explanation claim not in evidence: Flag 5
- `ev038` scam type: expected `other`, got `fake_kyc`
- `ev040` expected **suspicious**, got **likely_safe**
- `ev041` unsupported red flag #3: The advisory excerpt describes threats of arrest, frozen accounts, etc., which are not present in the message; thus the claim of matching the digital arrest pattern is not supported.
- `ev041` explanation claim not in evidence: The message follows a known digital‑arrest extortion pattern.
