"""Discovery records candidates; each candidate gets a deep session; T6 stores findings only after that.
Audit settle holds a finding whose auditor left no verdict, and review can still close."""
import json

from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.steps import s05_investigator as s5
from smart_human.agent.tools.insight import _coverage_by_area, settle_audit
from tests.agent.conftest import build_ctx, call, ids_of
from tests.agent.test_service import built  # noqa: F401
from tests.agent.test_t6 import house_tax, propose


def test_discovery_refuses_t6_and_stores_a_candidate(ctx):
    ctx.state["_session_phase"] = "discovery"
    refused = propose(ctx, house_tax(ctx))
    assert refused["status"] == "rejected"
    assert "record_candidate" in refused["problems"][0]
    bills = ids_of(ctx, text_any=["house id"])
    call(ctx, "t1_get", ids=bills[:1])
    rec = call(ctx, "record_candidate", area="govt_tax", subject="Lucknow Nagar Nigam",
               issue="house tax bills arrive every month", why="the user may miss a due date",
               evidence_ids=bills[:1])
    assert rec["recorded"] and rec["candidate_id"].startswith("cand:")
    cov = call(ctx, "record_coverage", area="govt_tax", status="findings", finding_ids=[rec["candidate_id"]])
    assert cov.get("recorded") is True
    assert _coverage_by_area(ctx)["govt_tax"]["status"] in ("findings", "candidates")
    ctx.state["_session_phase"] = None
    stored = propose(ctx, house_tax(ctx))
    assert stored["status"] == "proposed", stored


def test_deep_session_finish_needs_a_proposal_or_a_drop(ctx):
    bills = ids_of(ctx, text_any=["house id"])
    rec = call(ctx, "record_candidate", area="govt_tax", subject="Lucknow Nagar Nigam",
               issue="house tax bills arrive every month", why="the user may miss a due date",
               evidence_ids=bills[:1])
    cid = rec["candidate_id"]
    bad = call(ctx, "insight_finish", scope=f"candidate:{cid}")
    assert bad["status"] == "rejected"
    dropped = call(ctx, "drop_candidate", candidate_id=cid, reason="not_supported")
    assert dropped["dropped"] is True
    done = call(ctx, "insight_finish", scope=f"candidate:{cid}")
    assert done["status"] == "finished"


def test_sessions_run_discovery_then_deep_then_closing(tmp_path, test01):
    seen = []

    def turn(messages):
        if len(messages) == 1:
            b = json.loads(messages[0]["text"])
            phase = b["session"].get("phase")
            seen.append((b["session"]["name"], phase))
            if phase == "discovery":
                return {"calls": [{"name": "insight_finish", "args": {"scope": b["session"].get("scope")}}]}
            if phase == "deep":
                cid = b["session"]["candidate_id"]
                return {"calls": [{"name": "drop_candidate", "args": {"candidate_id": cid, "reason": "not_supported"}},
                                  {"name": "insight_finish", "args": {"scope": f"candidate:{cid}"}}]}
            return {"calls": [{"name": "insight_finish", "args": {}}]}
        return {"text": "done"}

    ctx = build_ctx(tmp_path, test01, steps=(0, 1, 2, 3, 4), script={"investigator": turn})
    bills = ids_of(ctx, text_any=["house id"])
    ctx.append("candidates.jsonl", dict(candidate_id="cand:pre/1", area="govt_tax", subject="Lucknow Nagar Nigam",
                                        issue="house tax", why="due date", evidence_ids=bills[:1], status="open"))
    s5.run(ctx)
    phases = [p for _, p in seen]
    assert "discovery" in phases and phases[-1] == "closing"
    assert any(p == "deep" for p in phases)
    names = [r["session"] for r in ctx.get("investigator_sessions.json")["sessions"]]
    assert names[-1] == "closing" and any(n.startswith("deep-") for n in names)
    assert ctx.rows("findings.jsonl") == []
    assert ctx.rows("candidates.jsonl")[0]["status"] == "dropped"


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
