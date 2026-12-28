"""Fan-out, settle, window, advance, busy run, privacy guard."""
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.service import active, dispatch
from smart_human.agent.service.contexts import Service
from smart_human.agent.service.routes import BY_TOOL
from smart_human.agent.tools.cards_platform import advance, cards_build, dossier_build, settle
from smart_human.agent.trigger import build_context
from tests.agent.conftest import config

USER = "TEST01"
_n = [0]


def post(svc, tool, body=None, user=USER):
    h = {"gs-user-id": user}
    if BY_TOOL[tool].side_effect:
        _n[0] += 1
        h["idempotency-key"] = f"p-{_n[0]}"
    status, obj = dispatch.handle(svc, "POST", BY_TOOL[tool].path, h, __import__("json").dumps(body or {}).encode())
    assert status == 200, (tool, status, obj)
    return obj


def _svc(tmp_path, test01):
    cfg = config(tmp_path)
    cfg.extra["investigator_mode"] = "platform_cards"
    cfg.extra["review_requests"] = []
    cfg.extra["advance_tasks"] = []
    out = build_context(USER, f"facts_v1:{test01}", cfg, [USER], llm=MockProvider({}))
    assert out["status"] == "built"
    svc = Service(cfg, allowed_users={USER}, llm=MockProvider({}))
    return svc, cfg, out["context_id"]


def test_busy_run_refused_and_privacy(tmp_path, test01):
    svc, cfg, cid = _svc(tmp_path, test01)
    first = post(svc, "insight_dossier_build", dict(context_id=cid))
    assert first.get("facts")
    again = post(svc, "insight_dossier_build", dict(context_id=cid))
    assert again.get("facts") == first.get("facts")
    refused = dispatch.handle(svc, "POST", BY_TOOL["cards_input"].path, {"gs-user-id": "OTHER"},
                              b'{"stage": "understand"}')
    assert refused[0] == 200 and refused[1].get("error")


def test_window_and_settle_once(tmp_path, test01):
    svc, cfg, cid = _svc(tmp_path, test01)
    ctx = svc.context(USER, cid)
    dossier_build(ctx, {})
    ctx.put("cards/brief.json", {"summary": "brief"})
    ctx.put("cards/specialists.json", {"cards": [], "by_group": {}})
    ctx.put("cards/candidates.json", {"cands": {}})
    built = cards_build(ctx, {"round": "first"})
    assert built.get("ok")
    rec = ctx.get("cards/platform.json")
    window = 8
    assert len(rec.get("open") or []) <= window
    items = list(rec.get("items") or [])
    queued_before = len(cfg.extra["review_requests"])
    for item in reversed(items):
        ctx.put(f"cards/loops/{item}.json", dict(done=True, answer="no"))
        settle(ctx, dict(stage="card", item=item))
    rec = ctx.get("cards/platform.json")
    assert rec.get("queued_next")
    gap = [b for b in cfg.extra["review_requests"] if b.get("intentId") == "insight_cards_gap"]
    assert len(gap) == 1
    settle(ctx, dict(stage="card", item=items[0]))
    gap2 = [b for b in cfg.extra["review_requests"] if b.get("intentId") == "insight_cards_gap"]
    assert len(gap2) == 1
    assert queued_before <= len(cfg.extra["review_requests"])


def test_advance_closes_stall_and_late_settle_noop(tmp_path, test01):
    svc, cfg, cid = _svc(tmp_path, test01)
    ctx = svc.context(USER, cid)
    dossier_build(ctx, {})
    ctx.put("cards/brief.json", {"summary": "brief"})
    ctx.put("cards/specialists.json", {"cards": [dict(id="h001", group="debt", question="q?", title="t")], "by_group": {}})
    ctx.put("cards/candidates.json", {"cands": {}})
    ctx.put("cards/built.json", {"cards": [dict(id="h001", group="debt", question="q?", title="t")]})
    cards_build(ctx, {"round": "first"})
    out = advance(ctx, "card", "first")
    assert out["already_complete"] is False
    assert "h001" in out["closed_items"] or out["closed_items"]
    late = settle(ctx, dict(stage="card", item=(out["closed_items"] or ["h001"])[0]))
    assert late.get("stage_complete") is True
    again = advance(ctx, "card", "first")
    assert again["already_complete"] is True


def test_review_only_after_ready(tmp_path, test01):
    svc, cfg, cid = _svc(tmp_path, test01)
    ctx = svc.context(USER, cid)
    from smart_human.agent.tools.insight import review_when_audited
    active.set_status(ctx.runs, USER, cid, "investigating")
    assert review_when_audited(ctx) is None
