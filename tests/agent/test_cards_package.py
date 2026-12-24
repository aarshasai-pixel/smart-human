"""Cards packaging: review states, distinct moves stay apart, audit only for send."""
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.orchestrator import run_user
from smart_human.agent.steps.s_cards_package import move_carried, review_bundle, send_ids
from tests.agent.conftest import config as base_config
from tests.agent.test_cards import _cfg, _script


def test_move_carried_keeps_two_moves_apart():
    pay = dict(action="1. Pay the overdue bill on this account this week.", steps=["1. Pay the overdue bill"])
    refinance = dict(title="Ask for a lower rate", claim="The rate is high.",
                     action="1. Ask the lender to reprice this loan after the next statement.",
                     steps=["1. Ask the lender to reprice this loan after the next statement."])
    merged = dict(title="Pay the overdue bill", claim="The bill is overdue.",
                  action="1. Pay the overdue bill on this account this week.",
                  steps=["1. Pay the overdue bill"])
    assert move_carried(pay, merged) >= 0.3
    assert move_carried(refinance, merged) < 0.3


def test_review_bundle_lists_every_finding_once(tmp_path, test01):
    script = _script(fix_empty=False)
    script["finding_support"] = lambda user: {"verdicts": []}
    script["group"] = {"stories": []}
    script["repeats"] = {"stories": []}
    script["consolidate"] = {"insights": []}
    script["prioritize"] = lambda user: {"order": []}
    ctx = run_user("TEST01", f"facts_v1:{test01}", _cfg(tmp_path), llm=MockProvider(script))
    bundle = ctx.get("review_bundle.json") or review_bundle(ctx)
    ids = [i["finding_id"] for i in bundle["items"] if str(i.get("finding_id") or "").startswith("find:")]
    stored = [f["finding_id"] for f in ctx.rows("findings.jsonl")]
    assert sorted(ids) == sorted(stored)
    assert len(ids) == len(set(ids))
    allowed = {"ready", "held", "removed", "did_not_finish"}
    assert all(i["state"] in allowed for i in bundle["items"])
    assert bundle["counts"]["ready"] + bundle["counts"]["held"] + bundle["counts"]["removed"] + bundle["counts"]["did_not_finish"] == len(bundle["items"])


def test_audit_queued_only_for_send(tmp_path, test01):
    from smart_human.agent.service.contexts import Service
    from smart_human.api import agent_worker
    from smart_human.agent.trigger import build_context

    script = _script(fix_empty=False)
    n = {"i": 0}

    def card(user):
        n["i"] += 1
        title = "Pay the overdue bill" if n["i"] == 1 else "Ask for a lower rate"
        action = "1. Pay the overdue bill this week." if n["i"] == 1 else "1. Ask the lender to reprice the loan."
        return {"action": "final", "answer": "yes",
                "candidate": dict(title=title, claim="The cited profile line is present.",
                                  evidence_ids=["f0003"], action=action, steps=[],
                                  unpriced_reason="check only", kind="check" if n["i"] == 1 else "act",
                                  area="unmapped" if n["i"] == 1 else "savings",
                                  subject="general")}

    def prioritize(user):
        ids = []
        for token in user.replace('"', " ").replace(",", " ").split():
            if token.startswith("find:"):
                ids.append(token)
        seen, order = set(), []
        for i in ids:
            if i not in seen:
                seen.add(i)
                order.append(i)
        out = []
        for i, fid in enumerate(order):
            out.append(dict(id=fid, route="send" if i == 0 else "note", value="medium", depth=2, why_here="fixture"))
        return {"order": out}

    script["investigate_card"] = card
    script["finding_support"] = {"verdicts": []}
    script["group"] = {"stories": []}
    script["repeats"] = {"stories": []}
    script["consolidate"] = {"insights": []}
    script["prioritize"] = prioritize

    cfg = _cfg(tmp_path)
    cfg.extra["review_requests"] = []
    cfg.extra["tasks"] = []
    llm = MockProvider(script)
    built = build_context("TEST01", f"facts_v1:{test01}", cfg, allowed_users={"TEST01"}, force=True, llm=llm)
    svc = Service(cfg, allowed_users={"TEST01"}, llm=llm)
    agent_worker.configure(svc)
    agent_worker.run_investigate(svc, "TEST01", built["context_id"])
    ctx = svc.context("TEST01", built["context_id"])
    queued = [(r.get("inputs") or {}).get("finding_id") for r in cfg.extra["review_requests"]
              if r.get("intentId") == "insight_audit_finding"]
    send = send_ids(ctx)
    notes = [f["finding_id"] for f in ctx.rows("findings.jsonl") if f.get("route") == "note"]
    assert queued == send
    assert notes
    assert not (set(queued) & set(notes))
    bundle = ctx.get("review_bundle.json")
    assert bundle
    listed = [i["finding_id"] for i in bundle["items"] if str(i.get("finding_id") or "").startswith("find:")]
    assert sorted(listed) == sorted(f["finding_id"] for f in ctx.rows("findings.jsonl"))
