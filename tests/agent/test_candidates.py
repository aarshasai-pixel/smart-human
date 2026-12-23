"""Propose sessions store draft findings; each draft then gets an investigation session.
Audit settle holds a finding whose auditor left no verdict, and review can still close."""
import json

from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.steps import s05_investigator as s5
from smart_human.agent.tools.insight import _coverage_by_area, settle_audit
from tests.agent.conftest import build_ctx, call
from tests.agent.test_service import built  # noqa: F401
from tests.agent.test_t6 import house_tax, propose


def test_propose_session_stores_a_draft_without_code_checks(ctx):
    ctx.state["_session_phase"] = "propose"
    stored = propose(ctx, house_tax(ctx, claims=[dict(text="A draft claim.", type="data",
                                                      support=["sms:does-not-exist"], as_of=ctx.run.data_cutoff)]))
    assert stored["status"] == "draft", stored
    row = ctx.rows("findings.jsonl")[-1]
    assert row["status"] == "draft" and row["finding_id"] == stored["finding_id"]
    cov = call(ctx, "record_coverage", area="govt_tax", status="findings", finding_ids=[stored["finding_id"]])
    assert cov.get("recorded") is True
    assert _coverage_by_area(ctx)["govt_tax"]["status"] in ("findings", "finding")
    ctx.state["_session_phase"] = None


def test_investigation_updates_or_drops_the_draft(ctx):
    ctx.state["_session_phase"] = "propose"
    stored = propose(ctx, house_tax(ctx))
    fid = stored["finding_id"]
    ctx.state["_session_phase"] = "investigate"
    ctx.state["_finding_id"] = fid
    bad = call(ctx, "insight_finish", scope=f"finding:{fid}")
    assert bad["status"] == "rejected"
    updated = call(ctx, "t6_propose_finding", finding_id=fid, **house_tax(ctx, title="House tax bills every month, checked"))
    assert updated["status"] == "proposed", updated
    done = call(ctx, "insight_finish", scope=f"finding:{fid}")
    assert done["status"] == "finished"
    ctx.state["_session_phase"] = "propose"
    other = propose(ctx, house_tax(ctx, title="Another house tax view", kind="fix"))
    ctx.state["_session_phase"] = "investigate"
    dropped = call(ctx, "drop_finding", finding_id=other["finding_id"], reason="not_supported")
    assert dropped["dropped"] is True
    assert call(ctx, "insight_finish", scope=f"finding:{other['finding_id']}")["status"] == "finished"


def test_sessions_run_propose_then_investigate_then_closing(tmp_path, test01):
    seen = []

    def turn(messages):
        if len(messages) == 1:
            b = json.loads(messages[0]["text"])
            phase = b["session"].get("phase")
            seen.append((b["session"]["name"], phase, bool(b.get("all_areas"))))
            if phase == "propose":
                return {"calls": [{"name": "insight_finish", "args": {"scope": b["session"].get("scope")}}]}
            if phase == "investigate":
                fid = b["session"]["finding_id"]
                assert b["finding"]["finding_id"] == fid and b["finding"].get("claims")
                return {"calls": [{"name": "drop_finding", "args": {"finding_id": fid, "reason": "not_supported"}},
                                  {"name": "insight_finish", "args": {"scope": f"finding:{fid}"}}]}
            return {"calls": [{"name": "insight_finish", "args": {}}]}
        return {"text": "done"}

    ctx = build_ctx(tmp_path, test01, steps=(0, 1, 2, 3, 4), script={"investigator": turn})
    ctx.append("findings.jsonl", dict(finding_id="find:pre/1", area="govt_tax", subject="Lucknow Nagar Nigam",
                                      title="House tax", claims=[dict(text="bill", type="data", support=["sms:x"], as_of="2026-01-01")],
                                      status="draft"))
    s5.run(ctx)
    phases = [p for _, p, _ in seen]
    assert "propose" in phases and phases[-1] == "closing"
    assert any(p == "investigate" for p in phases)
    assert all(has_all for _, phase, has_all in seen if phase in ("propose", "investigate", "closing"))
    names = [r["session"] for r in ctx.get("investigator_sessions.json")["sessions"]]
    assert "closing" in names and any(n.startswith("investigate-") for n in names)
    assert names.index("closing") > next(i for i, n in enumerate(names) if n.startswith("investigate-"))
    row = next(f for f in ctx.rows("findings.jsonl") if f["finding_id"] == "find:pre/1")
    assert row["status"] == "removed"


def test_closing_draft_is_investigated(tmp_path, test01):
    seen = []

    def turn(messages):
        if len(messages) == 1:
            b = json.loads(messages[0]["text"])
            phase = b["session"].get("phase")
            seen.append(phase)
            if phase == "propose":
                return {"calls": [{"name": "insight_finish", "args": {"scope": b["session"].get("scope")}}]}
            if phase == "closing":
                return {"calls": [{"name": "t6_propose_finding", "args": dict(
                    area="govt_tax", subject="Lucknow Nagar Nigam", kind="check", person="holder", depth="D1",
                    title="House tax from closing", produced_by="phase2",
                    claims=[dict(text="A closing draft.", type="data", support=["sms:x"], as_of="2026-01-01")])},
                    {"name": "insight_finish", "args": {"no_d4_reason": "none", "no_opportunity_reason": "none"}}]}
            if phase == "investigate":
                fid = b["session"]["finding_id"]
                return {"calls": [{"name": "drop_finding", "args": {"finding_id": fid, "reason": "not_supported"}},
                                  {"name": "insight_finish", "args": {"scope": f"finding:{fid}"}}]}
            return {"calls": [{"name": "insight_finish", "args": {}}]}
        return {"text": "done"}

    ctx = build_ctx(tmp_path, test01, steps=(0, 1, 2, 3, 4), script={"investigator": turn})
    s5.run(ctx)
    drafts = [f for f in ctx.rows("findings.jsonl") if f.get("title") == "House tax from closing"]
    assert drafts and drafts[0]["status"] == "removed"
    assert seen.index("closing") < len(seen) - 1 and seen[-1] == "investigate"


def test_audit_settle_holds_a_finding_with_no_verdict(built):
    from smart_human.agent.service import active
    from smart_human.agent.service.contexts import Service
    from tests.agent.test_service import USER
    cfg, cid = built
    cfg.extra["review_requests"] = []
    svc = Service(cfg, allowed_users={USER}, llm=MockProvider({}))
    ctx = svc.context(USER, cid)
    active.set_status(ctx.runs, USER, cid, "ready")
    ctx.append("findings.jsonl", dict(finding_id="find:t/1", area="govt_tax", status="proposed"))
    out = settle_audit(ctx, dict(finding_id="find:t/1"))
    assert out["held"] == ["find:t/1"]
    row = ctx.rows("findings.jsonl")[0]
    assert row["status"] == "held" and row["status_reason"] == "audit_incomplete"
    assert out["review"] is True
    assert cfg.extra["review_requests"][0]["intentId"] == "insight_review"
