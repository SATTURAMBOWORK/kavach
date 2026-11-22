"""Retrieval eval: does the knowledge base return the right official advice, and stay quiet on
genuine messages? Compares the fused (RRF) order with cosine cut-offs against the reranked order
with reranker cut-offs, on the same candidates.

    docker compose up -d postgres
    cd backend
    python ../evals/retrieval.py                       # summary table
    python ../evals/retrieval.py --sweep               # also try other reranker cut-offs
    python ../evals/retrieval.py --report ../evals/RETRIEVAL.md

Costs no Groq tokens: only Jina embeddings and rerank calls (~3k Jina tokens per case), cached in
`.cache/` like the main eval, so a re-run is free.

Labels: `dataset/retrieval.jsonl` lists, for each scam message, the advisory sections that really
fit it ("<file stem>#<section>"). Genuine messages have no relevant section by definition; any
advisory shown for them is a false match (it can nudge the verdict towards "scam").
"""

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVALS = ROOT / "evals"
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

import httpx  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import Database  # noqa: E402
from app.ingest.text import normalise_text  # noqa: E402
from app.rag.documents import parse_advisory  # noqa: E402
from app.rag.retrieve import Match, build_retriever  # noqa: E402
from app.tools.patterns import Cutoffs  # noqa: E402
from evals.transport import EvalTransport  # noqa: E402

K = 3  # what the agent shows the verdict model, per kind


@dataclass
class Mode:
    """An ordering plus the app's own relevance rule (`Cutoffs.relevant`)."""

    name: str
    reranked: bool
    cutoffs: Cutoffs

    def shown(self, matches: list[Match], kind: str) -> list[Match]:
        if self.reranked:
            ordered = sorted(matches, key=lambda m: m.rerank_score or 0.0, reverse=True)
        else:  # as if there were no reranker: fused order, cosine cut-offs
            ordered = [m.model_copy(update={"rerank_score": None}) for m in
                       sorted(matches, key=lambda m: m.score, reverse=True)]  # fmt: skip
        top = [m for m in ordered if m.kind == kind][:K]
        return [m for m in top if self.cutoffs.relevant(m)]


def load_cases() -> tuple[list[dict], dict[str, set[str]]]:
    cases = [json.loads(line) for line in (EVALS / "dataset/cases.jsonl").open(encoding="utf-8")]
    labels = {
        r["id"]: set(r["relevant"])
        for r in map(json.loads, (EVALS / "dataset/retrieval.jsonl").open(encoding="utf-8"))
    }
    return cases, labels


def advisory_keys(data_dir: Path) -> dict[str, str]:
    """Advisory title -> file stem, so a Match can be compared with the labels."""
    return {
        parse_advisory(p).title: p.stem
        for p in sorted((data_dir / "advisories").glob("*.md"))
        if p.name != "README.md"
    }


def evaluate(mode: Mode, cases, labels, pools, stems) -> dict:
    hit1 = hit3 = shown_total = shown_relevant = empty = labelled = 0
    rr = 0.0
    genuine = genuine_flagged = genuine_scam_example = 0
    scams = type_hits = 0
    for case in cases:
        matches = pools[case["id"]]
        advisories = mode.shown(matches, "advisory")
        examples = mode.shown(matches, "example")
        if case["expected"] == "likely_safe":
            genuine += 1
            genuine_flagged += bool(advisories)
            genuine_scam_example += any(m.label == "scam" for m in examples)
            continue
        scams += 1
        type_hits += any(case["scam_type"] in m.scam_types for m in examples)
        relevant = labels.get(case["id"])
        if not relevant:
            continue
        labelled += 1
        keys = [f"{stems.get(m.title, m.title)}#{m.section}" for m in advisories]
        ok = [k in relevant for k in keys]
        shown_total += len(keys)
        shown_relevant += sum(ok)
        empty += not keys
        hit1 += bool(ok and ok[0])
        hit3 += any(ok)
        rr += next((1 / (i + 1) for i, x in enumerate(ok) if x), 0.0)
    return {
        "precision": shown_relevant / shown_total if shown_total else 0.0,
        "hit@1": hit1 / labelled,
        "hit@3": hit3 / labelled,
        "mrr": rr / labelled,
        "no_advice": empty / labelled,
        "genuine_with_advice": genuine_flagged / genuine,
        "genuine_with_scam_example": genuine_scam_example / genuine,
        "example_type_hit": type_hits / scams,
        "labelled": labelled,
        "genuine": genuine,
    }


ROWS = [
    ("precision", "Advice shown that fits the scam", True),
    ("hit@1", "Top advice fits (hit@1)", True),
    ("hit@3", "Any shown advice fits (hit@3)", True),
    ("mrr", "MRR", True),
    ("no_advice", "Scams shown no advice at all", False),
    ("genuine_with_advice", "Genuine messages shown scam advice", False),
    ("genuine_with_scam_example", "Genuine messages shown a scam example", False),
    ("example_type_hit", "Scams with a same-type example", True),
]


def table(results: dict[str, dict]) -> str:
    names = list(results)
    lines = ["| Metric | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    for key, label, higher in ROWS:
        arrow = "↑" if higher else "↓"
        cells = [f"{results[n][key]:.0%}" if key != "mrr" else f"{results[n][key]:.2f}"
                 for n in names]  # fmt: skip
        lines.append(f"| {label} {arrow} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep", action="store_true", help="try other reranker cut-offs")
    ap.add_argument("--report", type=Path, help="write the results as Markdown")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--rerank-model", help="compare another reranker (default: the configured one)")
    args = ap.parse_args()

    s = get_settings()
    if not s.jina_api_key:
        print("JINA_API_KEY is not set.", file=sys.stderr)
        return 2
    cases, labels = load_cases()
    stems = advisory_keys(s.kb_data_dir)
    db = Database(s.database_url)
    transport = EvalTransport(None if args.no_cache else EVALS / ".cache")
    pools: dict[str, list[Match]] = {}
    async with httpx.AsyncClient(transport=transport, timeout=30) as http:
        retriever = build_retriever(
            s.model_copy(
                update={"rerank_enabled": True, "rerank_model": args.rerank_model or s.rerank_model}
            ),
            http,
            db,
        )
        for case in cases:
            # The same text the agent searches with: redacted, normalised.
            text = normalise_text(case["text"], case["lang"]).text
            pools[case["id"]] = await retriever.search(text, k=s.rerank_pool)
            if any(m.rerank_score is None for m in pools[case["id"]]):
                print(f"{case['id']}: reranker did not answer", file=sys.stderr)
                return 1
    await db.close()

    cut = s.rag_cutoffs
    modes = [Mode("Fused (RRF), before", False, cut), Mode("Reranked, now", True, cut)]
    results = {m.name: evaluate(m, cases, labels, pools, stems) for m in modes}
    labelled, genuine = results[modes[0].name]["labelled"], results[modes[0].name]["genuine"]
    out = [
        "# Retrieval eval",
        "",
        f"{labelled} scam messages with hand-labelled relevant advisory sections, {genuine} "
        f"genuine messages. Top {K} per kind after the cut-off, as the agent sees them. Generated "
        "by `evals/retrieval.py`.",
        "",
        f"Reranker: `{args.rerank_model or s.rerank_model}`.",
        "",
        table(results),
        "",
        f"Cut-offs. Before: cosine ≥ {cut.similarity_advisory} (advice) / {cut.similarity} "
        f"(examples). Now: advice needs reranker ≥ {cut.rerank_advisory} **and** cosine ≥ "
        f"{cut.similarity}; examples need reranker ≥ {cut.rerank}.",
    ]
    if args.sweep:
        rows = {}
        for r in (0.0, 0.05, 0.1, 0.15, 0.2):
            for c in (0.2, 0.25, 0.3):
                m = Mode("", True, replace(cut, rerank_advisory=r, similarity=c))
                rows[f"r≥{r}, cos≥{c}"] = evaluate(m, cases, labels, pools, stems)
        out += ["", "## Advice cut-offs (reranker, cosine)", "", table(rows)]
        rows = {}
        for e in (0.1, 0.2, 0.3, 0.4, 0.5):
            m = Mode("", True, replace(cut, rerank=e))
            rows[f"examples ≥ {e}"] = evaluate(m, cases, labels, pools, stems)
        out += ["", "## Example cut-off (reranker)", "", table(rows)]
    text = "\n".join(out) + "\n"
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
