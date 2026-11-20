import json
from datetime import UTC, datetime, timedelta

import httpx

from app.agent.graph import Analyzer, VerdictDraft, finalise_verdict, follow_ups, plan_checks_for
from app.ingest.text import normalise_text
from app.models.verdict import RedFlag
from app.tools.base import ToolResult
from tests.conftest import FakeLLM


def tool_names(calls):
    return [name for name, _ in calls]


def test_plan_runs_pressure_first_and_skips_age_for_official_domains():
    inp = normalise_text("Check sbi.co.in and sbi-kyc.in and bit.ly/x")
    plan = plan_checks_for(inp)
    assert plan[0] == ("detect_pressure_tactics", "message")
    assert ("expand_short_url", "bit.ly/x") in plan
    assert ("check_lookalike_domain", "sbi.co.in") in plan
    assert ("get_domain_age", "sbi.co.in") not in plan
    assert ("get_domain_age", "sbi-kyc.in") in plan
    assert ("check_lookalike_domain", "bit.ly") not in plan


def test_follow_up_checks_for_short_link_destination():
    r = ToolResult(tool="expand_short_url", input="bit.ly/x", ok=True, summary="",
                   data={"redirected": True, "final_domain": "sbi-kyc.in"})  # fmt: skip
    assert follow_ups(r) == [
        ("check_lookalike_domain", "sbi-kyc.in"),
        ("get_domain_age", "sbi-kyc.in"),
    ]


RESULTS = [
    ToolResult(tool="check_lookalike_domain", input="sbi-kyc.in", ok=True, summary="suspicious"),
    ToolResult(tool="get_domain_age", input="sbi-kyc.in", ok=False, summary="failed"),
]


def draft(label="scam", confidence=0.9, flags=None):
    return VerdictDraft(label=label, confidence=confidence, scam_type="fake_kyc",
                        red_flags=flags or [], what_to_do=["Do not click"])  # fmt: skip


def test_drops_red_flags_without_valid_evidence():
    flags = [
        RedFlag(flag="Lookalike", evidence="imitates SBI", source="check_lookalike_domain"),
        RedFlag(flag="New domain", evidence="3 days old", source="get_domain_age"),  # tool failed
        RedFlag(flag="Made up", evidence="trust me", source=None),
    ]
    v = finalise_verdict(draft(flags=flags), RESULTS, "en", 0.55)
    assert [f.flag for f in v.red_flags] == ["Lookalike"]
    assert v.label == "scam"


def test_scam_without_evidence_becomes_unsure():
    v = finalise_verdict(draft(flags=[]), RESULTS, "en", 0.55)
    assert v.label == "unsure"


def test_low_confidence_becomes_unsure():
    flags = [RedFlag(flag="x", evidence="y", source="check_lookalike_domain")]
    v = finalise_verdict(draft(confidence=0.3, flags=flags), RESULTS, "en", 0.55)
    assert v.label == "unsure"


def test_likely_safe_has_no_scam_type_and_default_steps_in_hindi():
    d = VerdictDraft(label="likely_safe", confidence=0.8, scam_type="fake_kyc", red_flags=[],
                     what_to_do=[])  # fmt: skip
    v = finalise_verdict(d, RESULTS, "hi", 0.55)
    assert v.scam_type is None
    assert "1930" in v.what_to_do[-1]


def _http(req: httpx.Request) -> httpx.Response:
    if req.url.host == "bit.ly":
        return httpx.Response(301, headers={"Location": "https://sbi-kyc-update.in/login"})
    if req.url.host == "sbi-kyc-update.in":
        return httpx.Response(200, text="<html>fake login</html>")
    if req.url.host == "rdap.org":
        created = (datetime.now(UTC) - timedelta(days=3)).isoformat()
        return httpx.Response(200, json={"events": [{"eventAction": "registration",
                                                     "eventDate": created}]})  # fmt: skip
    raise AssertionError(f"unexpected call {req.url}")


def _verdict_from_tools(system: str, user: str) -> dict:
    tools = json.loads(
        user.split("TOOL RESULTS (the only evidence you may cite):\n")[1].split("\n\n")[0]
    )
    by_name = {t["tool"]: t for t in tools}
    return {
        "label": "scam",
        "confidence": 0.93,
        "scam_type": "fake_kyc",
        "red_flags": [
            {"flag": "Fake SBI website", "evidence": by_name["check_lookalike_domain"]["summary"],
             "source": "check_lookalike_domain"},
            {"flag": "Website is 3 days old", "evidence": by_name["get_domain_age"]["summary"],
             "source": "get_domain_age"},
        ],
        "what_to_do": ["Do not click the link", "Call 1930 if you paid"],
    }  # fmt: skip


async def test_full_analyse_flow(make_ctx):
    llm = FakeLLM(
        {
            "IntentDecision": {"intent": "analyse"},
            "PressureAnalysis": {"tactics": [{"tactic": "urgency", "quote": "within 24 hours"}]},
            "VerdictDraft": _verdict_from_tools,
            "Explanation": {"explanation": "This is a scam. Do not click the link."},
        }
    )
    analyzer = Analyzer(make_ctx(_http, llm=llm))
    inp = normalise_text("Dear SBI user, update KYC within 24 hours: bit.ly/kyc123")
    out = await analyzer.run(inp)

    assert out.intent == "analyse"
    assert out.verdict.label == "scam"
    assert len(out.verdict.red_flags) == 2
    names = [r.tool for r in out.results]
    # The short link was expanded, then its destination was checked as a follow-up.
    assert names[:2] == ["detect_pressure_tactics", "expand_short_url"]
    assert {"check_lookalike_domain", "get_domain_age"} <= set(names)
    lookalike = next(r for r in out.results if r.tool == "check_lookalike_domain")
    assert lookalike.input == "sbi-kyc-update.in"
    assert out.explanation.startswith("This is a scam")


async def test_tool_budget_is_enforced(make_ctx):
    llm = FakeLLM(
        {
            "IntentDecision": {"intent": "analyse"},
            "PressureAnalysis": {"tactics": []},
            "VerdictDraft": {
                "label": "unsure",
                "confidence": 0.4,
                "scam_type": None,
                "red_flags": [],
                "what_to_do": [],
            },  # fmt: skip
            "Explanation": {"explanation": "Not sure."},
        }
    )
    domains = " ".join(f"site{i}.com" for i in range(10))

    def http(req):
        return httpx.Response(404)

    analyzer = Analyzer(make_ctx(http, llm=llm), max_tool_calls=8)
    out = await analyzer.run(normalise_text(f"Visit {domains}"))
    assert len(out.results) == 8


async def test_tool_crash_becomes_failed_result(make_ctx, monkeypatch):
    from app.tools import lookalike

    async def boom(domain):
        raise RuntimeError("bug")

    monkeypatch.setattr(lookalike, "check_lookalike_domain", boom)
    llm = FakeLLM(
        {
            "IntentDecision": {"intent": "analyse"},
            "PressureAnalysis": {"tactics": []},
            "VerdictDraft": {
                "label": "unsure",
                "confidence": 0.3,
                "scam_type": None,
                "red_flags": [],
                "what_to_do": [],
            },  # fmt: skip
            "Explanation": {"explanation": "Not sure."},
        }
    )
    out = await Analyzer(make_ctx(lambda r: httpx.Response(404), llm=llm)).run(
        normalise_text("see sbi.co.in")
    )
    failed = next(r for r in out.results if r.tool == "check_lookalike_domain")
    assert failed.ok is False and "bug" in failed.error
