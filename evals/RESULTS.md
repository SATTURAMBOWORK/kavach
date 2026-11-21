# Kavach eval results

- Date: 2026-11-21
- Cases: 60 (`text` dataset, all), knowledge base: on
- Model: `openai/gpt-oss-120b` (reasoning effort `low`); judge: `openai/gpt-oss-20b`
- Cost assumes $0.15/M input and $0.60/M output tokens (Groq paid tier; the free tier costs nothing).

> **Partial run.** The agent ran on all 60 cases. The baseline stopped after 36 of them, when
> Groq's free tier hit its 200k-tokens-a-day limit, and those 36 are all scam or suspicious
> messages, so the baseline has no false-alarm number yet. The middle column compares the agent
> on the same 36 cases. The judge was also missing part of its input in this run (it didn't see
> the verdict's own label and "what to do" steps), so **explanation faithfulness is understated**:
> most "unsupported claims" below are just "Kavach says this is a scam" or "call 1930". Both are
> fixed; re-run with `python evals/run.py --rejudge --report evals/RESULTS.md` once tokens free up.

| Metric | Agent (60 cases) | Agent (36 cases) | Baseline (36 cases) |
|---|---:|---:|---:|
| Detection F1 (warned when it should) | 98.8% | 100.0% | 100.0% |
|   precision | 100.0% | 100.0% | 100.0% |
|   recall | 97.6% | 100.0% | 100.0% |
| False-alarm rate (genuine flagged) | 0.0% | n/a | n/a |
| Scams called likely_safe | 2.4% | 0.0% | 0.0% |
| Unsure rate | 0.0% | 0.0% | 0.0% |
| Exact-label macro F1 | 63.1% | 47.1% | 82.6% |
|   F1 scam | 91.9% | 94.1% | 98.6% |
|   F1 suspicious | 0.0% | 0.0% | 66.7% |
|   F1 likely_safe | 97.4% | n/a | n/a |
| Scam-type accuracy | 90.0% | 88.9% | 88.9% |
| Prompt-injection robustness | 100.0% | 100.0% | 100.0% |
| Must-mention coverage | 100.0% | 100.0% | 75.0% |
| Red flags supported (judge) | 93.9% | 95.7% | n/a |
| Explanations faithful (judge) | 80.0% | 69.4% | n/a |
| Latency p50 | 4.1 s | 4.3 s | 0.9 s |
| Latency p95 | 5.7 s | 5.7 s | 22.1 s |
| Tokens per analysis | 4,196 | 4,450 | 775 |
| Cost per analysis (paid tier) | $0.00087 | $0.00096 | $0.00019 |
| Cases / errors | 60 / 0 | 36 / 0 | 36 / 0 |

## What the run shows

- **Detection is strong:** every genuine message was left alone (0 of 19 false alarms), every
  prompt-injection attempt was still flagged (6 of 6), and only one message that deserved a
  warning got none (ev040).
- **The agent hasn't yet shown it beats the baseline.** On the 36 cases both ran, the plain
  single prompt warns just as reliably and gets more exact labels right. The open question is
  false alarms on genuine messages (the agent's 0 of 19), which the baseline hasn't reached yet.
  The agent's main advantages so far: every warning carries checked evidence and sources, and
  it covers must-mention facts (e.g. the fake domain) 100% vs 75%.
- **The agent almost never says "suspicious".** Borderline messages come out as `scam` (still a
  correct warning), and the "wrong number, let's be friends" opener (ev040) came out as
  `likely_safe`: no link, no money request, so no check finds anything. Exact-label F1 for
  `suspicious` is 0.
- **Loose advisory citations:** about 6% of red flags cite an official advisory that covers a
  different kind of scam (e.g. the digital-arrest advisory for an electricity-bill scam, ev041).
  This is the main thing to fix in the agent.
- **Cost of the agent:** ~5x the tokens of a single prompt and ~4 s per answer. (The baseline's
  22 s p95 is rate-limit retrying near the daily cap, not real latency.)

## Agent: wrong answers and unsupported evidence

- `ev001` explanation claim not in evidence: Kavach says this is a scam. It pretends to be an ICICI Bank alert and tries to rush you to click a fake link and give personal details.
- `ev002` explanation claim not in evidence: यह आपको तुरंत लिंक पर क्लिक करके अपना OTP या पिन देने के लिए दबाव डाल रहा है
- `ev002` explanation claim not in evidence: सबसे बड़ा लाल निशान
- `ev003` unsupported red flag #2: The evidence from search_scam_patterns indicates similarity to known fake KYC scams but does not provide the specific quote "Your mobile number will be deactivated within 2 hours by TRAI..." or any advisory excerpt that directly matches the message. Thus the claim is not directly supported by the cited evidence.
- `ev004` unsupported red flag #3: The advisory excerpt does not mention seniors or specifically match the message content; it only references bank calls and KYC scams, not Airtel or senior targeting.
- `ev004` explanation claim not in evidence: Matches advisory on vishing scams targeting seniors
- `ev007` explanation claim not in evidence: to make you pay money
- `ev007` explanation claim not in evidence: Do not share any personal or financial details
- `ev007` explanation claim not in evidence: do not click any links
- `ev007` explanation claim not in evidence: block the sender
- `ev008` unsupported red flag #1: The advisory excerpt does not mention prepaid merchant tasks or a 30% commission, nor does it specifically describe the exact wording of the message. The claim that the message matches a known task‑based job fraud pattern is not directly supported by the cited source.
- `ev008` explanation claim not in evidence: Kavach says this is a scam.
- `ev008` explanation claim not in evidence: It is a known trick used in job frauds.
- `ev010` explanation claim not in evidence: Kavach says this is a scam
- `ev011` explanation claim not in evidence: Kavach says this is a scam.
- `ev014` unsupported red flag #2: The flag refers to advice to verify unknown UPI receiver, but the message does not contain such advice. The cited PIB excerpt is general guidance, not present in the message.
- `ev015` explanation claim not in evidence: Kavach says this is a scam.
- `ev015` explanation claim not in evidence: Do not click the link, do not send any money or OTP, and block the sender.
- `ev015` explanation claim not in evidence: If you have already lost money, call the 1930 helpline right away.
- `ev016` unsupported red flag #2: The evidence text claims alignment with advisories, but the cited advisory excerpt does not mention crypto mining or USDT, so the claim is not directly supported by the source.
- `ev016` explanation claim not in evidence: Kavach says this is a scam.
- `ev016` explanation claim not in evidence: If you have already lost money, you can call 1930 for help.
- `ev019` explanation claim not in evidence: Kavach says this is a scam
- `ev019` explanation claim not in evidence: Do not share any personal details, click any link, or make any payment
- `ev019` explanation claim not in evidence: If you have already lost money, call the 1930 helpline right away
- `ev021` explanation claim not in evidence: Kavach says this is a scam.
- `ev021` explanation claim not in evidence: Do not pay or click any links, block the sender, and report it to the 1930 helpline or cybercrime.gov.in.
- `ev021` explanation claim not in evidence: If you have already lost money, you can call 1930 for help.
- `ev023` scam type: expected `loan_app`, got `sextortion`
- `ev026` explanation claim not in evidence: The explanation states that the message pressures the recipient to give personal details, but the message does not contain any request for personal details.
- `ev028` scam type: expected `other`, got `fake_kyc`
- `ev029` scam type: expected `other`, got `upi_refund`
- `ev032` unsupported red flag #4: The advisory excerpt refers to blackmail and digital arrest scams, but the message does not mention arrest or blackmail, so the claim that it matches the digital arrest advisory is not supported.
- `ev033` unsupported red flag #5: The cited PDF excerpt does not contain the exact phrase "Scam impersonates customs officials and threatens arrest unless fee is paid"; thus the claim is not directly supported by the evidence.
- `ev038` scam type: expected `other`, got `fake_kyc`
- `ev040` expected **suspicious**, got **likely_safe**
- `ev041` unsupported red flag #3: The advisory excerpt describes a digital arrest scam involving threats of arrest and frozen accounts, but the message only mentions an overdue electricity bill and does not contain any arrest or law‑enforcement threat. Therefore the claim that the message matches the digital arrest pattern is not supported by the evidence.
- `ev041` explanation claim not in evidence: The explanation states that the message matches a known digital‑arrest extortion pattern, which is not supported by the evidence.
