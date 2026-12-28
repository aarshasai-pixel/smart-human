"""The synchronous platform twin: planner refs, a mock insight_user_run, and the grounding check."""
import json

from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.platform_twin import fill_param_refs, grounded_reply, resolve_step_params, run_twin
from tests.agent.conftest import config


def test_planner_fills_inputs_and_step_outputs():
    inputs = dict(context_id="r1", finding_id="find:1")
    assert fill_param_refs("{inputs.context_id}", inputs, lambda sid: None) == "r1"
    step = dict(params={"body.context_id": "{inputs.context_id}", "body.finding_id": "{steps.s1.output.finding_id}"})
    results = {"s1": dict(finding_id="find:1", area="govt_tax")}
    got = resolve_step_params(step, inputs, results)
    assert got == dict(body=dict(context_id="r1", finding_id="find:1"))


def test_grounding_rejects_an_amount_not_in_tool_data():
    missing = grounded_reply("The fee is ₹450.", [dict(amount=12)], ["instructions"])
    assert missing
    assert grounded_reply("The fee is ₹12.", [dict(amount=12)], []) == []


def test_twin_runs_user_run_on_test01(tmp_path, test01):
    def investigator(messages):
        if len(messages) == 1:
            b = json.loads(messages[0]["text"])
            phase = (b.get("session") or {}).get("phase")
            if phase == "investigate":
                fid = b["session"]["finding_id"]
                return {"calls": [{"name": "drop_finding", "args": {"finding_id": fid, "reason": "not_supported"}},
                                  {"name": "insight_finish", "args": {"scope": f"finding:{fid}"}}]}
            if phase in ("propose", "closing"):
                scope = (b.get("session") or {}).get("scope")
                args = {"scope": scope} if scope else {}
                if phase == "closing":
                    args.update(no_d4_reason="none", no_opportunity_reason="none")
                return {"calls": [{"name": "insight_finish", "args": args}]}
        return {"text": "done"}

    cfg = config(tmp_path, llm="mock", allow_real_users=False)
    cfg.extra = {}
    out = run_twin("TEST01", f"facts_v1:{test01}", cfg, str(tmp_path / "twin"),
                   llm=MockProvider({"investigator": investigator, "auditor": [{"text": "hold"}], "writer": [{"text": "ok"}]}),
                   write_messages=False)
    assert out["ok"] is True
    summary = out["summary"]
    assert summary["sessions"] >= 1
    assert "closing" in summary["session_names"]
    assert (tmp_path / "twin" / "twin_log.jsonl").exists()
    assert (tmp_path / "twin" / "twin_summary.json").exists()


def test_twin_runs_cards_mode_on_test01(tmp_path, test01):
    from tests.agent.test_cards import _script
    cfg = config(tmp_path, llm="mock", allow_real_users=False)
    cfg.extra = dict(investigator_mode="cards")
    script = _script(fix_empty=False)
    script["finding_support"] = {"verdicts": []}
    script["group"] = {"stories": []}
    script["repeats"] = {"stories": []}
    script["consolidate"] = {"insights": []}
    script["prioritize"] = {"order": []}
    script["auditor"] = lambda messages: {"text": "hold"}
    out = run_twin("TEST01", f"facts_v1:{test01}", cfg, str(tmp_path / "twin-cards"),
                   llm=MockProvider(script), write_messages=False)
    assert out["ok"] is True
    summary = out["summary"]
    assert summary["investigator_mode"] == "cards"
    assert summary["cards"] >= 1
    assert "cached_share" in summary and "send" in summary
    assert (tmp_path / "twin-cards" / "twin_summary.json").exists()


def test_twin_runs_platform_cards_on_test01(tmp_path, test01):
    from tests.agent.test_cards import _script
    cfg = config(tmp_path, llm="mock", allow_real_users=False)
    cfg.extra = dict(investigator_mode="platform_cards")
    script = _script(fix_empty=False)
    script["finding_support"] = {"verdicts": []}
    script["group"] = {"stories": []}
    script["repeats"] = {"stories": []}
    script["consolidate"] = {"insights": []}
    script["prioritize"] = {"order": []}
    script["auditor"] = lambda messages: {"calls": [{"name": "submit_verdict", "args": {
        "finding_id": "x", "verdict": "hold", "reason": "mock", "reason_code": "evidence_conflict"}}]}
    out = run_twin("TEST01", f"facts_v1:{test01}", cfg, str(tmp_path / "twin-platform"),
                   llm=MockProvider(script), write_messages=False)
    assert out["ok"] is True
    summary = out["summary"]
    assert summary["investigator_mode"] == "platform_cards"
    assert (tmp_path / "twin-platform" / "twin_summary.json").exists()
    from smart_human.agent.twin_report import report
    rep = report(str(tmp_path / "twin-platform"))
    assert rep["coverage"]["catalogue_total"] > 0 and "by_role" in rep and "didnt_finish" in rep
    text = __import__("json").dumps(rep)
    assert "claim" not in text and "title" not in text
