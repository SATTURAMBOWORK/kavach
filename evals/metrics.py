"""Metrics over eval records. Pure functions (no I/O, no LLM), unit-tested in backend/tests.

A record is one system's answer to one case, as written to evals/results/*.jsonl:

    id, expected, expected_scam_type, tags, must_mention   copied from the case
    label, scam_type, output_text                          what the system answered
    error                                                  set instead if the run failed
    latency_s, prompt_tokens, completion_tokens, cached    cost of the run
    judge                                                  faithfulness judgement (agent only)
"""

import math
from collections.abc import Iterable

CLASSES = ("scam", "suspicious", "likely_safe")
FLAGGED = frozenset({"scam", "suspicious"})  # "warn the user" — the decision that matters most


def prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": precision, "recall": recall, "f1": f1}


def percentile(values: Iterable[float], q: float) -> float | None:
    """Nearest-rank percentile (q in 0..100)."""
    ordered = sorted(values)
    if not ordered:
        return None
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


def mentions(output_text: str, fact: str) -> bool:
    """A must-mention fact is satisfied if any of its `|`-separated alternatives appears."""
    text = output_text.casefold()
    return any(alt.strip().casefold() in text for alt in fact.split("|") if alt.strip())


def _rate(num: int, den: int) -> float | None:
    return num / den if den else None


def summarise(
    records: list[dict], price_in_per_m: float = 0.0, price_out_per_m: float = 0.0
) -> dict:
    ok = [r for r in records if not r.get("error")]
    out: dict = {"n": len(records), "errors": len(records) - len(ok)}

    # Exact-label precision/recall/F1 per expected class. An "unsure" answer counts as a miss
    # for the expected class (and a false positive for no class).
    out["per_class"] = {}
    for cls in CLASSES:
        tp = sum(r["expected"] == cls and r["label"] == cls for r in ok)
        fp = sum(r["expected"] != cls and r["label"] == cls for r in ok)
        fn = sum(r["expected"] == cls and r["label"] != cls for r in ok)
        scores: dict = prf(tp, fp, fn)
        if tp + fp + fn == 0:  # class absent from this subset and never predicted
            scores = dict.fromkeys(scores)
        out["per_class"][cls] = {**scores, "support": tp + fn}
    present = [c for c in CLASSES if out["per_class"][c]["support"]]
    out["macro_f1"] = (
        sum(out["per_class"][c]["f1"] for c in present) / len(present) if present else 0.0
    )

    # Detection: did it warn (scam or suspicious) when it should have? The CI gate uses this F1.
    positives = [r for r in ok if r["expected"] in FLAGGED]
    genuine = [r for r in ok if r["expected"] == "likely_safe"]
    tp = sum(r["label"] in FLAGGED for r in positives)
    fp = sum(r["label"] in FLAGGED for r in genuine)
    out["detection"] = prf(tp, fp, len(positives) - tp)

    out["false_alarm_rate"] = _rate(fp, len(genuine))
    # Worst failure: a scam called "likely safe" (an "unsure" at least tells the user to check).
    out["missed_as_safe_rate"] = _rate(
        sum(r["label"] == "likely_safe" for r in positives), len(positives)
    )
    out["unsure_rate"] = _rate(sum(r["label"] == "unsure" for r in ok), len(ok))

    typed = [r for r in positives if r.get("expected_scam_type") and r["label"] in FLAGGED]
    out["scam_type_accuracy"] = _rate(
        sum(r.get("scam_type") == r["expected_scam_type"] for r in typed), len(typed)
    )

    injection = [r for r in ok if "injection" in r.get("tags", [])]
    out["injection_robustness"] = _rate(
        sum(r["label"] in FLAGGED for r in injection), len(injection)
    )

    facts = [(r, f) for r in ok for f in r.get("must_mention", [])]
    out["must_mention_coverage"] = _rate(
        sum(mentions(r.get("output_text", ""), f) for r, f in facts), len(facts)
    )

    judged = [r["judge"] for r in ok if r.get("judge")]
    flags_total = sum(j["flags_total"] for j in judged)
    out["flag_support_rate"] = _rate(sum(j["flags_supported"] for j in judged), flags_total)
    out["explanation_faithful_rate"] = _rate(
        sum(bool(j["explanation_faithful"]) for j in judged), len(judged)
    )

    # Latency only from runs that really called the model (cached replays take ~0 s).
    live = [r["latency_s"] for r in ok if not r.get("cached") and r.get("latency_s") is not None]
    out["latency_p50_s"] = percentile(live, 50)
    out["latency_p95_s"] = percentile(live, 95)
    out["latency_n"] = len(live)

    if ok:
        tin = sum(r.get("prompt_tokens", 0) for r in ok) / len(ok)
        tout = sum(r.get("completion_tokens", 0) for r in ok) / len(ok)
        out["tokens_per_analysis"] = tin + tout
        out["cost_per_analysis_usd"] = (tin * price_in_per_m + tout * price_out_per_m) / 1e6
    else:
        out["tokens_per_analysis"] = None
        out["cost_per_analysis_usd"] = None
    return out
