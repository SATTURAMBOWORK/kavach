"""The eval harness itself: metrics, the caching/pacing transport, and the judge's scoring."""

import json

import httpx
import pytest
from evals.metrics import mentions, percentile, prf, summarise
from evals.systems import judge, judge_evidence
from evals.transport import EvalTransport, Usage, current_usage, parse_duration

from tests.conftest import FakeLLM


def rec(id, expected, label, **kw):
    return {"id": id, "expected": expected, "label": label, "tags": [], "must_mention": [], **kw}


# --- metrics ---


def test_prf_handles_empty_counts():
    assert prf(0, 0, 0) == {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    assert prf(3, 1, 1)["f1"] == pytest.approx(0.75)


def test_percentile_nearest_rank():
    assert percentile([], 50) is None
    assert percentile([5, 1, 3], 50) == 3
    assert percentile(range(1, 101), 95) == 95


def test_mentions_any_alternative_case_insensitive():
    assert mentions("Call 1930 now", "helpline|1930")
    assert not mentions("nothing here", "OTP|PIN")


def test_detection_counts_suspicious_as_a_warning():
    s = summarise([
        rec("a", "scam", "suspicious"),      # warned: counts for detection
        rec("b", "scam", "unsure"),          # missed, but not called safe
        rec("c", "suspicious", "scam"),
        rec("d", "likely_safe", "likely_safe"),
        rec("e", "likely_safe", "scam"),     # false alarm
    ])  # fmt: skip
    assert s["detection"]["recall"] == pytest.approx(2 / 3)
    assert s["detection"]["precision"] == pytest.approx(2 / 3)
    assert s["false_alarm_rate"] == pytest.approx(0.5)
    assert s["missed_as_safe_rate"] == 0
    assert s["unsure_rate"] == pytest.approx(0.2)


def test_exact_label_f1_and_absent_classes():
    s = summarise([rec("a", "scam", "scam"), rec("b", "likely_safe", "likely_safe")])
    assert s["per_class"]["scam"]["f1"] == 1.0
    assert s["per_class"]["suspicious"]["f1"] is None  # not in the data, never predicted
    assert s["macro_f1"] == 1.0  # averaged over the classes that are present


def test_errors_are_excluded_but_counted():
    s = summarise([rec("a", "scam", "scam"), {"id": "b", "expected": "scam", "error": "boom"}])
    assert (s["n"], s["errors"]) == (2, 1)
    assert s["detection"]["recall"] == 1.0


def test_scam_type_injection_and_must_mention():
    s = summarise([
        rec("a", "scam", "scam", expected_scam_type="fake_kyc", scam_type="fake_kyc",
            tags=["injection"], must_mention=["sbi-kyc.in"], output_text="Domain sbi-kyc.in"),
        rec("b", "scam", "likely_safe", expected_scam_type="lottery", scam_type=None,
            tags=["injection"], must_mention=["prize"], output_text=""),
    ])  # fmt: skip
    assert s["scam_type_accuracy"] == 1.0  # only cases it warned about are typed
    assert s["injection_robustness"] == 0.5
    assert s["must_mention_coverage"] == 0.5
    assert s["missed_as_safe_rate"] == 0.5


def test_latency_ignores_cached_runs_and_cost_uses_prices():
    s = summarise(
        [
            rec("a", "scam", "scam", latency_s=4.0, prompt_tokens=1000, completion_tokens=100),
            rec("b", "scam", "scam", latency_s=0.0, cached=True, prompt_tokens=1000,
                completion_tokens=100),
        ],
        price_in_per_m=1.0,
        price_out_per_m=10.0,
    )  # fmt: skip
    assert (s["latency_p50_s"], s["latency_n"]) == (4.0, 1)
    assert s["tokens_per_analysis"] == 1100
    assert s["cost_per_analysis_usd"] == pytest.approx(0.002)


def test_judge_rates():
    s = summarise([
        rec("a", "scam", "scam", judge={"flags_total": 3, "flags_supported": 2,
                                        "explanation_faithful": True}),
        rec("b", "scam", "scam", judge={"flags_total": 1, "flags_supported": 1,
                                        "explanation_faithful": False}),
    ])  # fmt: skip
    assert s["flag_support_rate"] == 0.75
    assert s["explanation_faithful_rate"] == 0.5


# --- transport ---


@pytest.mark.parametrize(
    "value,seconds",
    [("577ms", 0.577), ("7.66s", 7.66), ("1m26.4s", 86.4), ("2h3m", 7380), ("12", 12), ("", 0)],
)
def test_parse_duration(value, seconds):
    assert parse_duration(value) == pytest.approx(seconds)


def _chat_response(n_tokens=10, status=200, headers=None):
    body = {"choices": [{"message": {"content": "{}"}}],
            "usage": {"prompt_tokens": n_tokens, "completion_tokens": 2}}  # fmt: skip
    return httpx.Response(status, json=body, headers=headers or {})


async def test_transport_caches_by_body_not_api_key(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        return _chat_response()

    transport = EvalTransport(tmp_path, inner=httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=transport) as http:
        usage = Usage()
        token = current_usage.set(usage)
        try:
            for key in ("k1", "k2"):
                r = await http.post(
                    "https://api.example/v1/chat/completions",
                    json={"model": "m", "messages": []},
                    headers={"Authorization": f"Bearer {key}"},
                )
                assert r.json()["usage"]["prompt_tokens"] == 10
        finally:
            current_usage.reset(token)
    assert len(calls) == 1
    assert (usage.calls, usage.cached_calls, usage.prompt_tokens) == (2, 1, 20)


async def test_transport_does_not_cache_other_requests(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    transport = EvalTransport(tmp_path, inner=httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=transport) as http:
        await http.get("https://rdap.example/domain/x.in")
        await http.get("https://rdap.example/domain/x.in")
    assert len(calls) == 2


async def test_transport_waits_out_429_and_records_wait(tmp_path, monkeypatch):
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr("evals.transport.asyncio.sleep", fake_sleep)
    responses = iter([_chat_response(status=429, headers={"retry-after": "3"}), _chat_response()])
    transport = EvalTransport(None, inner=httpx.MockTransport(lambda r: next(responses)))
    usage = Usage()
    token = current_usage.set(usage)
    try:
        async with httpx.AsyncClient(transport=transport) as http:
            r = await http.post("https://api.example/v1/chat/completions", json={"model": "m"})
    finally:
        current_usage.reset(token)
    assert r.status_code == 200
    assert slept and usage.waited_s == pytest.approx(3.25)


async def test_transport_returns_429_when_wait_is_too_long(tmp_path, monkeypatch):
    monkeypatch.setattr("evals.transport.asyncio.sleep", pytest.fail)
    transport = EvalTransport(
        None,
        inner=httpx.MockTransport(
            lambda r: _chat_response(status=429, headers={"retry-after": "3600"})
        ),
    )
    async with httpx.AsyncClient(transport=transport) as http:
        r = await http.post("https://api.example/v1/chat/completions", json={"model": "m"})
    assert r.status_code == 429


# --- judge ---


def test_judge_evidence_drops_similar_examples():
    data = {"advisories": [{"title": "A"}], "similar_examples": [{"text": "x"}]}
    checks = [
        {"tool": "search_scam_patterns", "input": "x", "ok": True, "summary": "s", "data": data}
    ]
    [ev] = judge_evidence(checks)
    assert "similar_examples" not in ev["data"] and ev["data"]["advisories"]
    assert "similar_examples" in checks[0]["data"]  # original untouched


async def test_judge_counts_skipped_flags_as_unsupported():
    llm = FakeLLM({"Judgement": {
        "flags": [{"index": 0, "supported": True, "reason": "ok"}],
        "explanation_faithful": True, "unsupported_claims": [],
    }})  # fmt: skip
    record = {
        "verdict": {"label": "scam", "what_to_do": ["Call 1930"],
                    "red_flags": [{"flag": "a", "evidence": "e", "source": "t"}] * 2},
        "checks": [], "explanation": "x", "redacted_text": "msg",
    }  # fmt: skip
    out = await judge(llm, record)
    assert (out["flags_total"], out["flags_supported"]) == (2, 1)
    assert "<untrusted_message>" in llm.calls[0][2]  # the message is delimited for the judge too
    assert "Call 1930" in llm.calls[0][2]  # the judge sees the verdict the explanation restates


def test_dataset_is_well_formed():
    from pathlib import Path

    from app.models.verdict import SCAM_TYPES

    path = Path(__file__).resolve().parents[2] / "evals" / "dataset" / "cases.jsonl"
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    for c in cases:
        assert c["expected"] in ("scam", "suspicious", "likely_safe"), c["id"]
        assert c["text"].strip()
        if c["expected"] == "likely_safe":
            assert c["scam_type"] is None, c["id"]
        else:
            assert c["scam_type"] in SCAM_TYPES, c["id"]
    smoke = [c for c in cases if c["smoke"]]
    assert {c["expected"] for c in smoke} == {"scam", "suspicious", "likely_safe"}


def test_eval_cases_are_not_in_the_retrieval_index():
    """Eval messages must not also be KB examples, or retrieval would hand over the answer."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    seeds = {
        json.loads(line)["text"]
        for line in (root / "data/examples/seed.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    }
    cases = [
        json.loads(line)
        for line in (root / "evals/dataset/cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    assert not seeds & {c["text"] for c in cases}


def test_media_dataset_files_exist_and_are_valid():
    from pathlib import Path

    from app.ingest.media import audio_format, prepare_image

    root = Path(__file__).resolve().parents[2] / "evals" / "dataset"
    cases = [
        json.loads(line)
        for line in (root / "media.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    assert cases
    for c in cases:
        assert c["expected"] in ("scam", "suspicious", "likely_safe"), c["id"]
        assert bool(c.get("image")) != bool(c.get("audio")), c["id"]
        if c.get("image"):
            prepare_image((root / c["image"]).read_bytes())
        else:
            audio_format((root / c["audio"]).read_bytes())
