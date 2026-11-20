# Labelled examples

`seed.jsonl` holds one example message per line. They are used for retrieval (similar known
scams help the agent pick a scam type) and, from Phase 4, for evaluation.

| Field | Values |
|---|---|
| `id` | unique, e.g. `ex001` |
| `label` | `scam` or `genuine` |
| `scam_type` | a key from `../taxonomy.yaml`, or `null` for genuine messages |
| `lang` | `en` or `hi` |
| `channel` | `sms`, `whatsapp`, `call_transcript`, `email` |
| `text` | the message |
| `notes` | why it is labelled this way (optional) |
| `reviewed` | optional; set `true` once a person has checked the label |

**All 32 seed examples are synthetic** — written for Kavach to resemble real messages, not copied
from real victims. Phone numbers are masked, and the domains are invented: **do not visit them**,
some may be registered by real scammers.

Examples are never cited as evidence in a verdict (only official advisories are).
To add real examples, strip any personal details first.
