"""Load test for the Kavach API: many simulated users at once, then a latency/error table.

Run it against an API started in offline mode, so it measures Kavach itself (API, tools,
Postgres, Redis) and spends none of the free LLM quota:

    # terminal 1 (from backend/), with Postgres and Redis running:
    $env:LLM_FAKE="true"; $env:ANALYZE_PER_MINUTE="1000000"; $env:ANALYZE_PER_HOUR="1000000"
    $env:ANALYZE_PER_DAY="1000000"; uvicorn app.main:app --port 8000
    # terminal 2:
    python ../infra/loadtest/loadtest.py --users 20 --duration 60

Leave the ANALYZE_PER_* limits alone to check that rate limiting kicks in (expect 429s; every
simulated user shares one IP). Never point this at the real LLM: 20 users for a minute would use
the whole free daily token budget in seconds.
"""

import argparse
import asyncio
import json
import random
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import httpx

# No links: link checks would hit real outside services (RDAP, redirects). Numbers and UPI IDs
# are checked offline plus a Postgres lookup, which is what we want to load.
MESSAGES = [
    "Dear customer, your electricity will be disconnected tonight. Call 9876543210 immediately.",
    "You have won Rs 25,00,000 in KBC lottery. Pay Rs 12,000 tax to kbc.prize@ybl to claim.",
    "Your Amazon order #402-1234567 has been shipped and will arrive tomorrow.",
    "Sir I sent Rs 5000 by mistake, please return to refund.help@okaxis urgently.",
    "482913 is your OTP for txn of Rs 1,250.00 at AMAZON. Do not share it. -HDFC Bank",
    "This is CBI officer calling. A parcel in your name has drugs. Stay on video call "
    "+923001234567",
    "Part time job: earn Rs 8,000 daily by liking YouTube videos. WhatsApp 8123456789 to join.",
    "आपका बिजली कनेक्शन आज रात काट दिया जाएगा। तुरंत 9876543210 पर कॉल करें।",
]


@dataclass
class Sample:
    scenario: str
    status: int  # 0 = connection error / timeout
    seconds: float
    first_event: float | None = None  # streaming: time to the verdict event


@dataclass
class Results:
    samples: list[Sample] = field(default_factory=list)
    started: float = 0.0
    ended: float = 0.0


async def health(client: httpx.AsyncClient) -> Sample:
    t = time.perf_counter()
    r = await client.get("/health")
    return Sample("GET /health", r.status_code, time.perf_counter() - t)


async def analyze(client: httpx.AsyncClient) -> Sample:
    t = time.perf_counter()
    r = await client.post("/analyze", data={"text": random.choice(MESSAGES)})
    return Sample("POST /analyze", r.status_code, time.perf_counter() - t)


async def analyze_stream(client: httpx.AsyncClient) -> Sample:
    t = time.perf_counter()
    first = None
    status = 0
    async with client.stream(
        "POST", "/analyze/stream", data={"text": random.choice(MESSAGES)}
    ) as r:
        status = r.status_code
        async for line in r.aiter_lines():
            if line.startswith("event: verdict") and first is None:
                first = time.perf_counter() - t
            if line.startswith("event: error"):
                status = 599  # an error event inside a 200 stream
            if line.startswith("event: done"):
                break
    return Sample("POST /analyze/stream", status, time.perf_counter() - t, first)


async def report_lookup_heavy(client: httpx.AsyncClient) -> Sample:
    """A message with several numbers and UPI IDs: several Postgres lookups per analysis."""
    t = time.perf_counter()
    text = (
        "Pay to refund.desk@ybl or kyc.update@paytm, or call 9876543210 / 9123456780 / "
        "+447700900123 today."
    )
    r = await client.post("/analyze", data={"text": text})
    return Sample("POST /analyze (lookups)", r.status_code, time.perf_counter() - t)


SCENARIOS = [
    (health, 0.1),
    (analyze, 0.35),
    (analyze_stream, 0.35),
    (report_lookup_heavy, 0.2),
]


async def user(client: httpx.AsyncClient, until: float, results: Results, think: float) -> None:
    funcs, weights = zip(*SCENARIOS, strict=True)
    while time.perf_counter() < until:
        fn = random.choices(funcs, weights)[0]
        try:
            sample = await fn(client)
        except httpx.HTTPError:
            sample = Sample(fn.__name__, 0, 0.0)
        results.samples.append(sample)
        await asyncio.sleep(random.uniform(0, think))


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(p) - 1]


def report(results: Results) -> dict:
    elapsed = results.ended - results.started
    by: dict[str, list[Sample]] = defaultdict(list)
    for s in results.samples:
        by[s.scenario].append(s)
    rows = {}
    for name, ss in sorted(by.items()):
        ok = [s.seconds * 1000 for s in ss if 200 <= s.status < 300]
        first = [s.first_event * 1000 for s in ss if s.first_event is not None]
        rows[name] = {
            "requests": len(ss),
            "rps": round(len(ss) / elapsed, 2),
            "ok": len(ok),
            "statuses": dict(Counter(s.status for s in ss)),
            "p50_ms": round(pct(ok, 50), 1),
            "p95_ms": round(pct(ok, 95), 1),
            "p99_ms": round(pct(ok, 99), 1),
            "verdict_p50_ms": round(pct(first, 50), 1) if first else None,
        }
    total = len(results.samples)
    good = sum(1 for s in results.samples if 200 <= s.status < 300)
    return {
        "seconds": round(elapsed, 1),
        "requests": total,
        "rps": round(total / elapsed, 2) if elapsed else 0,
        "success_rate": round(good / total, 4) if total else None,
        "scenarios": rows,
    }


def print_table(out: dict) -> None:
    print(f"\n{out['requests']} requests in {out['seconds']} s = {out['rps']} req/s, "
          f"{100 * (out['success_rate'] or 0):.1f}% succeeded\n")  # fmt: skip
    head = f"{'scenario':<26}{'reqs':>6}{'ok':>6}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}  statuses"
    print(head)
    print("-" * len(head))
    for name, r in out["scenarios"].items():
        statuses = ", ".join(f"{k}: {v}" for k, v in sorted(r["statuses"].items()))
        print(f"{name:<26}{r['requests']:>6}{r['ok']:>6}{r['p50_ms']:>9}{r['p95_ms']:>9}"
              f"{r['p99_ms']:>9}  {statuses}")  # fmt: skip
        if r["verdict_p50_ms"] is not None:
            print(f"{'  (verdict shown, p50)':<26}{'':>12}{r['verdict_p50_ms']:>9}")
    print("\nstatus 0 = connection error or timeout; 599 = error event inside a stream")


async def run() -> tuple[argparse.Namespace, dict]:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    # 127.0.0.1, not localhost: on Windows "localhost" tries IPv6 first and adds ~200 ms.
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--users", type=int, default=20, help="simulated users at once")
    ap.add_argument("--duration", type=float, default=60, help="seconds")
    ap.add_argument("--ramp", type=float, default=5, help="seconds to start all users")
    ap.add_argument("--think", type=float, default=1.0, help="max pause between requests (s)")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--out", help="also write the results as JSON to this file")
    args = ap.parse_args()

    limits = httpx.Limits(max_connections=args.users * 2, max_keepalive_connections=args.users)
    async with httpx.AsyncClient(base_url=args.url, timeout=args.timeout, limits=limits) as c:
        (await c.get("/health")).raise_for_status()
        results = Results(started=time.perf_counter())
        until = results.started + args.duration
        tasks = []
        for _ in range(args.users):
            tasks.append(asyncio.create_task(user(c, until, results, args.think)))
            await asyncio.sleep(args.ramp / args.users)
        await asyncio.gather(*tasks)
        results.ended = time.perf_counter()

    return args, report(results)


if __name__ == "__main__":
    args, out = asyncio.run(run())
    print_table(out)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"args": vars(args), **out}, f, indent=2)
