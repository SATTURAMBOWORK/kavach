"""Kavach evaluation: run the labelled cases through the agent and a single-prompt baseline, then
print a results table.

    python evals/run.py                       # full set, agent + baseline, with the judge
    python evals/run.py --subset smoke        # the 15-case subset CI uses
    python evals/run.py --systems agent --no-judge --limit 5
    python evals/run.py --report evals/RESULTS.md
    python evals/run.py --subset smoke --check-baseline     # CI gate
    python evals/run.py --subset smoke --update-baseline    # accept current numbers

Runs are resumable: every answer is saved to evals/results/<run>/<system>.jsonl as soon as it is
ready, so if the run stops (free-tier daily limit, Ctrl+C), running the same command again
continues where it left off. `--fresh` starts over. Model responses are cached in evals/.cache,
so re-running unchanged cases is free; `--no-cache` turns that off.

Needs GROQ_API_KEY. The knowledge base (JINA_API_KEY + Postgres with the KB ingested) is used if
available; `--no-rag` evaluates without it.
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

import asyncpg  # noqa: E402
import httpx  # noqa: E402

from app.agent.graph import Analyzer  # noqa: E402
from app.core.cache import Cache  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.db import Database  # noqa: E402
from app.core.llm import OpenAICompatibleLLM  # noqa: E402
from app.core.stt import WhisperTranscriber  # noqa: E402
from app.rag.documents import load_all  # noqa: E402
from app.rag.embeddings import JinaEmbedder  # noqa: E402
from app.rag.ingest import ingest  # noqa: E402
from app.rag.retrieve import build_retriever  # noqa: E402
from app.tools.base import ToolContext  # noqa: E402
from evals.metrics import FLAGGED, summarise  # noqa: E402
from evals.systems import AgentSystem, BaselineSystem, System, judge  # noqa: E402
from evals.transport import EvalTransport, Usage, current_usage  # noqa: E402

EVALS = ROOT / "evals"
DATASETS = {
    "text": EVALS / "dataset" / "cases.jsonl",
    "media": EVALS / "dataset" / "media.jsonl",
}
BASELINE_FILE = EVALS / "baseline.json"
CASE_FIELDS = ("id", "expected", "tags", "must_mention", "lang", "channel")
# Groq list prices for gpt-oss-120b (USD per million tokens) at the time of writing. The free
# tier costs nothing; this is what the same traffic would cost on the paid tier.
DEFAULT_PRICE_IN, DEFAULT_PRICE_OUT = 0.15, 0.60


def load_cases(path: Path, subset: str, limit: int | None) -> list[dict]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    if subset == "smoke":
        cases = [c for c in cases if c.get("smoke")]
    return cases[:limit] if limit else cases


def load_records(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return {r["id"]: r for r in records}


def save_records(path: Path, records: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records.values()),
        encoding="utf-8",
    )
    tmp.replace(path)


async def run_system(
    system: System,
    cases: list[dict],
    out_path: Path,
    judge_llm=None,
    rejudge: bool = False,
    max_consecutive_errors: int = 3,
) -> bool:
    """Run every case not already answered. Returns False if it stopped early."""
    records = load_records(out_path)
    consecutive_errors = 0
    for i, case in enumerate(cases, 1):
        record = records.get(case["id"])
        if record is None or record.get("error"):
            usage = Usage()
            token = current_usage.set(usage)
            start = time.perf_counter()
            try:
                out, error = await system.run(case), None
            except Exception as exc:  # recorded and retried on the next run
                out, error = {}, f"{type(exc).__name__}: {exc}"
            finally:
                current_usage.reset(token)
            elapsed = time.perf_counter() - start
            if out is None:  # case doesn't apply to this system (e.g. a screenshot, text baseline)
                print(f"[{i:>2}/{len(cases)}] {case['id']} {system.name:<8} skipped (n/a)")
                continue
            record = {
                **{k: case.get(k) for k in CASE_FIELDS},
                "expected_scam_type": case.get("scam_type"),
                **out,
                "error": error,
                "latency_s": round(max(elapsed - usage.waited_s, 0.0), 2),
                "waited_s": round(usage.waited_s, 1),
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "cached": usage.calls > 0 and usage.cached_calls == usage.calls,
            }
            records[case["id"]] = record
            consecutive_errors = consecutive_errors + 1 if error else 0

        if rejudge:
            record.pop("judge", None)
        if judge_llm and not record.get("error") and "judge" not in record:
            jusage = Usage()
            token = current_usage.set(jusage)
            try:
                record["judge"] = await judge(judge_llm, record)
            except Exception as exc:
                print(f"    judge failed for {case['id']}: {exc}", file=sys.stderr)
            finally:
                current_usage.reset(token)
            record["judge_tokens"] = jusage.prompt_tokens + jusage.completion_tokens

        save_records(out_path, records)
        _print_progress(i, len(cases), system.name, record)
        if consecutive_errors >= max_consecutive_errors:
            print(
                f"\nStopped after {consecutive_errors} failures in a row (probably the API's daily "
                "limit). Run the same command again later to continue.",
                file=sys.stderr,
            )
            return False
    return True


def _print_progress(i: int, n: int, name: str, r: dict) -> None:
    if r.get("error"):
        status = f"ERROR {r['error'][:100]}"
    else:
        right = (r["label"] in FLAGGED) == (r["expected"] in FLAGGED)
        status = f"{r['label']:<11} expected {r['expected']:<11} {'ok' if right else 'WRONG'}"
        if r.get("cached"):
            status += " (cached)"
        else:
            status += f" {r['latency_s']}s"
    print(f"[{i:>2}/{n}] {r['id']} {name:<8} {status}", flush=True)


# --- report ---

_ROWS = [
    ("Detection F1 (warned when it should)", ("detection", "f1"), "pct"),
    ("  precision", ("detection", "precision"), "pct"),
    ("  recall", ("detection", "recall"), "pct"),
    ("False-alarm rate (genuine flagged)", ("false_alarm_rate",), "pct"),
    ("Scams called likely_safe", ("missed_as_safe_rate",), "pct"),
    ("Unsure rate", ("unsure_rate",), "pct"),
    ("Exact-label macro F1", ("macro_f1",), "pct"),
    ("  F1 scam", ("per_class", "scam", "f1"), "pct"),
    ("  F1 suspicious", ("per_class", "suspicious", "f1"), "pct"),
    ("  F1 likely_safe", ("per_class", "likely_safe", "f1"), "pct"),
    ("Scam-type accuracy", ("scam_type_accuracy",), "pct"),
    ("Prompt-injection robustness", ("injection_robustness",), "pct"),
    ("Must-mention coverage", ("must_mention_coverage",), "pct"),
    ("Red flags supported (judge)", ("flag_support_rate",), "pct"),
    ("Explanations faithful (judge)", ("explanation_faithful_rate",), "pct"),
    ("Latency p50", ("latency_p50_s",), "sec"),
    ("Latency p95", ("latency_p95_s",), "sec"),
    ("Tokens per analysis", ("tokens_per_analysis",), "int"),
    ("Cost per analysis (paid tier)", ("cost_per_analysis_usd",), "usd"),
    ("Cases / errors", None, "n"),
]


def _get(summary: dict, path: tuple) -> float | None:
    value = summary
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _fmt(value, kind: str) -> str:
    if value is None:
        return "n/a"
    return {
        "pct": lambda v: f"{v * 100:.1f}%",
        "sec": lambda v: f"{v:.1f} s",
        "int": lambda v: f"{v:,.0f}",
        "usd": lambda v: f"${v:.5f}",
    }[kind](value)


def results_table(summaries: dict[str, dict]) -> str:
    names = list(summaries)
    lines = [
        "| Metric | " + " | ".join(names) + " |",
        "|---|" + "---:|" * len(names),
    ]
    for label, path, kind in _ROWS:
        if path is None:
            cells = [f"{s['n']} / {s['errors']}" for s in summaries.values()]
        else:
            cells = [_fmt(_get(s, path), kind) for s in summaries.values()]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def failures_section(records: dict[str, dict]) -> str:
    lines = []
    for r in records.values():
        if r.get("error"):
            lines.append(f"- `{r['id']}` error: {r['error'][:120]}")
        elif (r["label"] in FLAGGED) != (r["expected"] in FLAGGED):
            lines.append(f"- `{r['id']}` expected **{r['expected']}**, got **{r['label']}**")
        elif r["expected"] in FLAGGED and r.get("expected_scam_type") != r.get("scam_type"):
            lines.append(
                f"- `{r['id']}` scam type: expected `{r['expected_scam_type']}`, "
                f"got `{r.get('scam_type')}`"
            )
        j = r.get("judge") or {}
        for f in j.get("flag_reasons", []):
            lines.append(f"- `{r['id']}` unsupported red flag #{f['index']}: {f['reason']}")
        for claim in j.get("unsupported_claims", []):
            lines.append(f"- `{r['id']}` explanation claim not in evidence: {claim}")
    return "\n".join(lines) or "None."


# --- main ---


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument(
        "--dataset",
        choices=["text", "media"],
        default="text",
        help="text: the 60 pasted-message cases; media: screenshots and recordings",
    )
    p.add_argument("--subset", choices=["all", "smoke"], default="all")
    p.add_argument("--systems", default="agent,baseline", help="comma-separated: agent,baseline")
    p.add_argument("--limit", type=int, help="only the first N cases")
    p.add_argument("--no-rag", action="store_true", help="run the agent without the knowledge base")
    p.add_argument("--ingest", action="store_true", help="load data/ into the KB before running")
    p.add_argument("--no-judge", action="store_true", help="skip the faithfulness judge")
    p.add_argument("--rejudge", action="store_true", help="judge saved answers again")
    p.add_argument(
        "--judge-model",
        default="openai/gpt-oss-20b",
        help="model for the judge (default: a different model from the one being judged, which "
        "also has its own free-tier quota)",
    )
    p.add_argument("--fresh", action="store_true", help="discard saved answers for this run")
    p.add_argument("--no-cache", action="store_true", help="don't reuse cached model responses")
    p.add_argument("--report", type=Path, help="also write the results as Markdown here")
    p.add_argument("--check-baseline", action="store_true", help="fail if F1 dropped (CI)")
    p.add_argument("--update-baseline", action="store_true", help="save current F1 as baseline")
    p.add_argument("--max-drop", type=float, default=0.03, help="allowed F1 drop (default 0.03)")
    p.add_argument("--price-in", type=float, default=DEFAULT_PRICE_IN, help="USD / M input tok")
    p.add_argument("--price-out", type=float, default=DEFAULT_PRICE_OUT, help="USD / M output tok")
    return p.parse_args()


async def main() -> int:
    args = parse_args()
    s = get_settings()
    if not s.groq_api_key:
        print("GROQ_API_KEY is not set (see .env.example).", file=sys.stderr)
        return 2
    use_rag = not args.no_rag and s.jina_api_key is not None
    if not args.no_rag and not use_rag:
        print("JINA_API_KEY not set: running without the knowledge base.", file=sys.stderr)

    prefix = "" if args.dataset == "text" else f"{args.dataset}-"
    run_name = prefix + args.subset + ("" if use_rag else "-norag")
    results_dir = EVALS / "results" / run_name
    systems_wanted = [x.strip() for x in args.systems.split(",") if x.strip()]
    cases = load_cases(DATASETS[args.dataset], args.subset, args.limit)
    if args.fresh:
        for name in systems_wanted:
            (results_dir / f"{name}.jsonl").unlink(missing_ok=True)

    transport = EvalTransport(None if args.no_cache else EVALS / ".cache")
    db = Database(s.database_url)
    async with httpx.AsyncClient(transport=transport, timeout=s.tool_timeout) as http:

        def make_llm(model: str) -> OpenAICompatibleLLM:
            return OpenAICompatibleLLM(
                http,
                base_url=s.llm_base_url,
                api_key=s.groq_api_key.get_secret_value(),
                model=model,
                timeout=s.llm_timeout,
                max_tokens=s.llm_max_tokens,
                reasoning_effort=s.llm_reasoning_effort or None,
            )

        llm = make_llm(s.llm_model)
        retriever = None
        if use_rag:
            embedder = JinaEmbedder(
                http, s.jina_api_key.get_secret_value(), s.embedding_base_url,
                s.embedding_model, s.embedding_dims,
            )  # fmt: skip
            try:
                conn = await asyncpg.connect(s.database_url, timeout=5)
            except (OSError, asyncpg.PostgresError) as exc:
                print(
                    f"Can't reach Postgres ({exc}). Start it with "
                    "`docker compose up -d postgres`, or pass --no-rag.",
                    file=sys.stderr,
                )
                return 2
            try:
                if args.ingest:
                    stats = await ingest(conn, load_all(s.kb_data_dir), embedder, s.embedding_model)
                    print("Knowledge base: " + " ".join(f"{k}={v}" for k, v in stats.items()))
                chunks = await conn.fetchval("SELECT count(*) FROM kb_chunks")
            except asyncpg.UndefinedTableError:
                chunks = 0
            finally:
                await conn.close()
            if not chunks:
                print(
                    "The knowledge base is empty. Run with --ingest (or "
                    "`python -m app.rag.ingest`), or pass --no-rag.",
                    file=sys.stderr,
                )
                return 2
            retriever = build_retriever(s, http, db)

        analyzer = Analyzer(
            ToolContext(http=http, cache=Cache(None), llm=llm, cache_ttl=s.cache_ttl),
            max_tool_calls=s.max_tool_calls,
            tool_timeout=s.tool_timeout,
            # Generous: time spent waiting out free-tier rate limits counts against this.
            llm_timeout=300,
            min_confidence=s.min_confidence,
            retriever=retriever,
            rag_top_k=s.rag_top_k,
            rag_cutoffs=s.rag_cutoffs,
            investigate=s.investigate_enabled,
            investigate_below=s.investigate_below_confidence,
            max_investigation_steps=s.max_investigation_steps,
        )
        # Same media readers as the API (see app.main).
        vision_llm = OpenAICompatibleLLM(
            http,
            base_url=s.llm_base_url,
            api_key=s.groq_api_key.get_secret_value(),
            model=s.vision_model,
            timeout=s.llm_timeout,
            max_tokens=s.llm_max_tokens,
        )
        transcriber = WhisperTranscriber(
            http, s.llm_base_url, s.groq_api_key.get_secret_value(), s.stt_model, s.stt_timeout
        )
        available: dict[str, System] = {
            "agent": AgentSystem(analyzer, vision_llm, transcriber, EVALS / "dataset"),
            "baseline": BaselineSystem(llm),
        }
        judge_llm = None if args.no_judge else make_llm(args.judge_model)

        print(f"Evaluating {len(cases)} cases ({run_name}) with {s.llm_model}\n")
        complete = True
        for name in systems_wanted:
            complete &= await run_system(
                available[name],
                cases,
                results_dir / f"{name}.jsonl",
                judge_llm=judge_llm if name == "agent" else None,
                rejudge=args.rejudge,
            )
            if not complete:
                break
    await db.close()

    wanted_ids = {c["id"] for c in cases}
    records = {
        name: {k: v for k, v in load_records(results_dir / f"{name}.jsonl").items()
               if k in wanted_ids}
        for name in systems_wanted
    }  # fmt: skip
    summaries = {
        name: summarise(list(recs.values()), args.price_in, args.price_out)
        for name, recs in records.items()
    }
    table = results_table(summaries)
    print("\n" + table)

    if args.report:
        header = (
            f"# Kavach eval results\n\n"
            f"- Date: {datetime.now(UTC):%Y-%m-%d}\n"
            f"- Cases: {len(cases)} (`{args.subset}`), knowledge base: "
            f"{'on' if use_rag else 'off'}\n"
            f"- Model: `{s.llm_model}` (reasoning effort `{s.llm_reasoning_effort}`); "
            f"judge: {'off' if args.no_judge else f'`{args.judge_model}`'}\n"
            f"- Cost assumes ${args.price_in}/M input and ${args.price_out}/M output tokens.\n\n"
        )
        body = header + table + "\n"
        if "agent" in records:
            body += "\n## Agent: wrong answers and unsupported evidence\n\n"
            body += failures_section(records["agent"]) + "\n"
        args.report.write_text(body, encoding="utf-8")
        print(f"\nWrote {args.report}")

    if not complete:
        return 2
    return gate(args, summaries.get("agent"), run_name, s.llm_model)


def gate(args: argparse.Namespace, agent: dict | None, run_name: str, model: str) -> int:
    if not (args.check_baseline or args.update_baseline):
        return 0
    if agent is None:
        print("The baseline gate needs the agent results (--systems agent).", file=sys.stderr)
        return 2
    if agent["errors"]:
        print(
            f"{agent['errors']} cases failed to run, so the gate can't be judged.", file=sys.stderr
        )
        return 2
    stored = json.loads(BASELINE_FILE.read_text()) if BASELINE_FILE.exists() else {}
    current = {
        "detection_f1": round(agent["detection"]["f1"], 4),
        "macro_f1": round(agent["macro_f1"], 4),
        "false_alarm_rate": agent["false_alarm_rate"],
        "n": agent["n"],
        "model": model,
        "updated": f"{datetime.now(UTC):%Y-%m-%d}",
    }
    if args.update_baseline:
        stored[run_name] = current
        BASELINE_FILE.write_text(json.dumps(stored, indent=2) + "\n")
        print(f"\nBaseline for '{run_name}' saved: detection F1 {current['detection_f1']:.3f}")
        return 0
    base = stored.get(run_name)
    if base is None:
        print(f"\nNo committed baseline for '{run_name}' yet; run with --update-baseline.")
        return 0
    drop = base["detection_f1"] - current["detection_f1"]
    print(
        f"\nDetection F1 {current['detection_f1']:.3f} vs baseline {base['detection_f1']:.3f} "
        f"(change {-drop:+.3f}, allowed drop {args.max_drop:.3f})"
    )
    if drop > args.max_drop:
        print("FAIL: accuracy dropped more than allowed.", file=sys.stderr)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
