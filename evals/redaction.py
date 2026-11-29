"""Redaction eval: how much sensitive data do the rules catch, and how much harmless data do they
hide by mistake? Offline: no API calls, no tokens.

    cd backend
    python ../evals/redaction.py                              # current rules
    python ../evals/redaction.py --compare 85990e4            # also the rules at a git commit
    python ../evals/redaction.py --compare 85990e4 --report ../evals/REDACTION.md
    python ../evals/redaction.py --split dev --misses         # what to fix

Labels are inline in `dataset/redaction.jsonl`: `{{otp|482913}}` must be hidden and
`{{keep|1930}}` must survive. Use `dev` to improve the rules. Never tune on `heldout`: it
estimates how the rules do on wording they weren't written for.
"""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evals" / "dataset" / "redaction.jsonl"
RULES = "backend/app/core/redaction.py"
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

from app.core.redaction import redact  # noqa: E402

TYPES = ("otp", "card_number", "account_number", "aadhaar", "pan")
LANGS = ("en", "hinglish", "hi")
_MARK = re.compile(r"\{\{(\w+)\|(.+?)\}\}")
_PLACEHOLDER = re.compile(r"\[(?:OTP|AADHAAR|PAN|(?:CARD|ACCOUNT) ending \d{4})\]")

Redact = Callable[[str], str]


def parse(marked: str) -> tuple[str, list[tuple[str, str]], list[str]]:
    """The plain message, its secrets as (type, value), and the values that must be kept."""
    marks = _MARK.findall(marked)
    secrets = [(t, v) for t, v in marks if t != "keep"]
    return _MARK.sub(r"\2", marked), secrets, [v for t, v in marks if t == "keep"]


def is_hidden(value: str, output: str) -> bool:
    """No part of the value is left. The last four digits inside a placeholder are intended."""
    rest = _PLACEHOLDER.sub(" ", output)
    parts = [x for x in re.split(r"[ -]", value) if len(x) >= 3] or [value]
    return not any(x in rest for x in parts)


@dataclass
class Score:
    total: Counter = field(default_factory=Counter)  # secrets: all, by type, by language
    caught: Counter = field(default_factory=Counter)
    false_redactions: int = 0  # placeholders that don't correspond to a caught secret
    keep_total: int = 0
    kept: int = 0
    problems: list[str] = field(default_factory=list)


def evaluate(cases: list[dict], fn: Redact) -> Score:
    s = Score()
    for case in cases:
        text, secrets, keep = parse(case["text"])
        out = fn(text)
        hidden = 0
        for kind, value in secrets:
            keys = ("all", kind, case["lang"])
            s.total.update(keys)
            if is_hidden(value, out):
                hidden += 1
                s.caught.update(keys)
            else:
                s.problems.append(f"`{case['id']}` missed {kind}: {text} → {out}")
        s.false_redactions += max(0, len(_PLACEHOLDER.findall(out)) - hidden)
        for value in keep:
            s.keep_total += 1
            if value in out:
                s.kept += 1
            else:
                s.problems.append(f"`{case['id']}` wrongly hid {value}: {text} → {out}")
    return s


def load_cases(split: str | None = None) -> list[dict]:
    cases = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
    return [c for c in cases if split in (None, c["split"])]


def rules_at(ref: str) -> Redact:
    """The redaction rules as committed at `ref` in this repository."""
    source = subprocess.run(
        ["git", "show", f"{ref}:{RULES}"], cwd=ROOT, check=True, capture_output=True
    ).stdout.decode("utf-8")
    module = ModuleType("old_redaction")
    sys.modules[module.__name__] = module  # dataclasses look their module up here
    exec(compile(source, f"{ref}:{RULES}", "exec"), module.__dict__)
    return lambda text: module.redact(text).text


def _share(done: int, total: int) -> str:
    return f"{done}/{total} ({done / total:.0%})" if total else "n/a"


def table(scores: dict[str, Score]) -> str:
    rows: list[tuple[str, Callable[[Score], str]]] = [
        ("Sensitive values caught (recall) ↑", lambda s: _share(s.caught["all"], s.total["all"])),
        (
            "Redactions that were right (precision) ↑",
            lambda s: _share(s.caught["all"], s.caught["all"] + s.false_redactions),
        ),
        ("Harmless values kept ↑", lambda s: _share(s.kept, s.keep_total)),
    ]
    for key in (*TYPES, *LANGS):
        rows.append((f"Recall: {key}", lambda s, k=key: _share(s.caught[k], s.total[k])))
    lines = [f"| Metric | {' | '.join(scores)} |", "|---|" + "---:|" * len(scores)]
    lines += [f"| {name} | " + " | ".join(f(s) for s in scores.values()) + " |" for name, f in rows]
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--split", choices=["dev", "heldout"])
    ap.add_argument("--compare", metavar="REF", help="also score the rules at this git commit")
    ap.add_argument("--misses", action="store_true", help="list what the current rules get wrong")
    ap.add_argument("--report", type=Path, help="write the results to this Markdown file")
    args = ap.parse_args()

    systems: dict[str, Redact] = {}
    if args.compare:
        systems[f"Before ({args.compare})"] = rules_at(args.compare)
    systems["Current"] = lambda text: redact(text).text

    parts = [
        "# Redaction eval",
        "Generated by `evals/redaction.py`. All messages and numbers are made up. The held-out "
        "messages were written before the rules were changed and not used to tune them, but by "
        "the same author, so real messages will probably score lower.",
    ]
    for split in [args.split] if args.split else ["dev", "heldout"]:
        cases = load_cases(split)
        scores = {name: evaluate(cases, fn) for name, fn in systems.items()}
        parts += [f"## {split} ({len(cases)} messages)", table(scores)]
        if args.misses or args.report:
            problems = scores["Current"].problems
            parts += ["Still wrong:", "\n".join(f"- {p}" for p in problems) or "- nothing"]
    text = "\n\n".join(parts) + "\n"
    print(text)
    if args.report:
        args.report.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
