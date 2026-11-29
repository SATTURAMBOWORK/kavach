"""Lookalike-domain eval: how many fake domains does check_lookalike_domain catch, and how many
genuine ones does it wrongly flag? Offline: no API calls, no tokens, no domain is contacted.

    cd backend
    python ../evals/lookalike.py                              # current rules
    python ../evals/lookalike.py --compare 85990e4            # also the rules at a git commit
    python ../evals/lookalike.py --split dev --misses         # what to fix
    python ../evals/lookalike.py --tranco top-1m.csv.zip      # false-alarm check on real sites

False alarms matter most here: a lookalike finding overrides a "likely safe" verdict.

`dataset/lookalike.jsonl`: the fakes are seeded random dnstwist typos and "brand + scam word"
names. The genuine domains' TLS certificates name a verified organisation. Use `dev` to improve
the rules. Never tune on `heldout`.

`--tranco` takes Tranco's popular-sites list (https://tranco-list.eu) and runs the tool on the
top sites: odd ranks are `dev`, even ranks `heldout`. Popular doesn't mean safe, so each flagged
site still needs a human look, but nearly all of them should be genuine.
"""

import argparse
import asyncio
import io
import json
import subprocess
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evals" / "dataset" / "lookalike.jsonl"
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

from app.tools import lookalike  # noqa: E402

TRANCO_TOP = 100_000
Check = Callable[[str], dict]  # domain -> the tool's data


def checker(module: ModuleType) -> Check:
    def check(domain: str) -> dict:
        return asyncio.run(module.check_lookalike_domain(domain)).data

    return check


def rules_at(ref: str) -> ModuleType:
    """The tool and its domain list as committed at `ref` in this repository."""

    def load(name: str, file: str) -> ModuleType:
        path = f"backend/app/tools/{file}"
        source = subprocess.run(
            ["git", "show", f"{ref}:{path}"], cwd=ROOT, check=True, capture_output=True
        ).stdout.decode("utf-8")
        module = ModuleType(name)
        sys.modules[name] = module
        source = source.replace("from app.tools.known_domains", "from old_known_domains")
        exec(compile(source, f"{ref}:{path}", "exec"), module.__dict__)
        return module

    load("old_known_domains", "known_domains.py")
    return load("old_lookalike", "lookalike.py")


def load_cases(split: str | None = None) -> list[dict]:
    cases = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
    return [c for c in cases if split in (None, c["split"])]


def wrong(cases: list[dict], check: Check) -> list[dict]:
    return [c for c in cases if bool(check(c["domain"]).get("suspicious")) != is_fake(c)]


def is_fake(case: dict) -> bool:
    return case["expected"] == "fake"


ROWS: list[tuple[str, Callable[[dict], bool]]] = [
    ("Fake domains caught ↑", is_fake),
    ("– typos (dnstwist)", lambda c: c["kind"] == "typo"),
    ("– brand name + scam word", lambda c: c["kind"] == "brand+word"),
    ("– of brands already listed", lambda c: is_fake(c) and c["listed_before"]),
    ("– of brands added", lambda c: is_fake(c) and not c["listed_before"]),
    ("Genuine domains not flagged ↑", lambda c: not is_fake(c)),
]


def table(cases: list[dict], systems: dict[str, Check]) -> str:
    failed = {name: {c["id"] for c in wrong(cases, fn)} for name, fn in systems.items()}
    lines = [f"| Metric | {' | '.join(systems)} |", "|---|" + "---:|" * len(systems)]
    for label, include in ROWS:
        ids = {c["id"] for c in cases if include(c)}
        cells = [f"{len(ids - f)}/{len(ids)} ({1 - len(ids & f) / len(ids):.0%})"
                 for f in failed.values()]  # fmt: skip
        lines.append(f"| {label} | {' | '.join(cells)} |")
    return "\n".join(lines)


def tranco(path: Path, split: str) -> list[str]:
    remainder = 1 if split == "dev" else 0
    domains = []
    with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as f:
        for line in io.TextIOWrapper(f, "utf-8"):
            rank, domain = line.strip().split(",")
            if int(rank) > TRANCO_TOP:
                break
            if int(rank) % 2 == remainder:
                domains.append(domain)
    return domains


async def _flagged(domains: list[str], module: ModuleType) -> list[str]:
    out = []
    for d in domains:
        result = await module.check_lookalike_domain(d)
        if result.data.get("suspicious"):
            out.append(f"{d}: {'; '.join(result.data['reasons'])}")
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--split", choices=["dev", "heldout"])
    ap.add_argument("--compare", metavar="REF", help="also score the rules at this git commit")
    ap.add_argument("--misses", action="store_true", help="list what the current rules get wrong")
    ap.add_argument("--tranco", type=Path, help="Tranco top-1m.csv.zip, for false alarms")
    ap.add_argument("--report", type=Path, help="write the results to this Markdown file")
    args = ap.parse_args()

    modules: dict[str, ModuleType] = {}
    if args.compare:
        modules[f"Before ({args.compare})"] = rules_at(args.compare)
    modules["Current"] = lookalike
    systems = {name: checker(m) for name, m in modules.items()}
    details = args.misses or args.report

    parts = [
        "# Lookalike-domain eval",
        "Generated by `evals/lookalike.py`. Fakes are seeded random names that nobody picked by "
        "hand, and none are known to be real scam sites. Brands were chosen by the project, so "
        "this doesn't measure brands that still aren't on the list.",
    ]
    for split in [args.split] if args.split else ["dev", "heldout"]:
        cases = load_cases(split)
        parts += [f"## {split} ({len(cases)} domains)", table(cases, systems)]
        if details:
            lines = [f"- `{c['domain']}` ({c['expected']}, {c['kind']})"
                     for c in wrong(cases, systems["Current"])]  # fmt: skip
            parts += ["Still wrong:", "\n".join(lines) or "- nothing"]
        if args.tranco:
            domains = tranco(args.tranco, split)
            hits = {name: asyncio.run(_flagged(domains, m)) for name, m in modules.items()}
            counts = ", ".join(f"{name}: **{len(h)}**" for name, h in hits.items())
            parts.append(f"Popular sites flagged, of {len(domains):,} from Tranco. {counts}")
            if details:
                parts.append("\n".join(f"- {h}" for h in hits["Current"]) or "- none")
    text = "\n\n".join(parts) + "\n"
    print(text)
    if args.report:
        args.report.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
