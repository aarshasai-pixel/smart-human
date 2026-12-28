"""Dossier tools on invented fixture data. No user-specific figures."""
from smart_human.agent.service import dispatch
from smart_human.agent.service.contexts import Service
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.trigger import build_context
from tests.agent.conftest import config

USER = "TEST01"


def _svc(tmp_path, test01):
    cfg = config(tmp_path)
    cfg.extra["investigator_mode"] = "cards"
    out = build_context(USER, f"facts_v1:{test01}", cfg, [USER], llm=MockProvider({}))
    assert out["status"] == "built", out
    return Service(cfg, allowed_users={USER}, llm=MockProvider({})), out["context_id"]


def _post(svc, tool, body=None, step=None):
    from smart_human.agent.service.routes import BY_TOOL
    headers = {"gs-user-id": USER}
    if BY_TOOL[tool].side_effect:
        headers["idempotency-key"] = f"k-{tool}-{id(body)}"
    payload = dict(body or {})
    if step:
        payload["_step"] = step
    status, obj = dispatch.handle(svc, "POST", BY_TOOL[tool].path, headers, __import__("json").dumps(payload).encode())
    assert status == 200, (tool, status, obj)
    return obj


def test_dossier_facts_by_id_search_and_errors(tmp_path, test01):
    svc, cid = _svc(tmp_path, test01)
    got = _post(svc, "dossier_facts", dict(context_id=cid, ids=["f0003", "f9999"]))
    assert got["facts"] and got["facts"][0]["id"] == "f0003"
    assert "f9999" in got["missing"]
    searched = _post(svc, "dossier_facts", dict(context_id=cid, search="loan", limit=5))
    assert isinstance(searched["facts"], list)
    assert _post(svc, "dossier_facts", dict(context_id=cid))["error"] == "bad_args"
    too_many = _post(svc, "dossier_facts", dict(context_id=cid, ids=[f"f{i:04d}" for i in range(1, 42)]))
    assert too_many["error"] == "too_many_ids"


def test_dossier_timeline_ledger_calc_reference(tmp_path, test01):
    svc, cid = _svc(tmp_path, test01)
    facts = _post(svc, "dossier_facts", dict(context_id=cid, search="account", limit=5))
    item = next((f["item"] for f in facts["facts"] if f.get("item")), "x")
    tl = _post(svc, "dossier_timeline", dict(context_id=cid, item=item))
    assert tl.get("error") in (None, "not_found", "ambiguous") or tl.get("facts") is not None
    missing = _post(svc, "dossier_timeline", dict(context_id=cid, item="no-such-item-zzzz"))
    assert missing["error"] == "not_found"
    led = _post(svc, "dossier_ledger", dict(context_id=cid, search="pay"))
    assert led.get("error") in (None, "no_ledger")
    bad = _post(svc, "dossier_calc", dict(context_id=cid, formula="1 + 2"))
    assert bad["error"] == "bare_constant"
    unk = _post(svc, "dossier_calc", dict(context_id=cid, formula="f9999 + f9998"))
    assert unk["error"] in ("unknown_id", "no_value")
    parse = _post(svc, "dossier_calc", dict(context_id=cid, formula="f0001 +"))
    assert parse["error"] == "parse_error"
    fn = _post(svc, "dossier_calc", dict(context_id=cid, formula="sqrt(f0001)"))
    assert fn["error"] in ("bad_function", "parse_error", "unknown_id", "no_value")
    ref = _post(svc, "dossier_reference", dict(context_id=cid, id="r_bank_home_loan_rate"))
    assert ref["values"][0]["illustrative"] is True
    assert _post(svc, "dossier_reference", dict(context_id=cid, id="r_nope"))["error"] == "unknown_id"


def test_card_investigator_cannot_call_outside_allow_list(tmp_path, test01):
    svc, cid = _svc(tmp_path, test01)
    out = _post(svc, "t2_fact", dict(context_id=cid, fact_ids=["fact:x"]), step="card_investigator")
    assert out["error"] == "not_allowed"
    ok = _post(svc, "dossier_facts", dict(context_id=cid, ids=["f0003"]), step="card_investigator")
    assert ok.get("facts")


def test_cards_run_still_works_on_test01(tmp_path, test01):
    from tests.agent.test_cards import _cfg, _script
    from smart_human.agent.orchestrator import run_user
    ctx = run_user("TEST01", f"facts_v1:{test01}", _cfg(tmp_path), llm=MockProvider(_script()))
    assert ctx.get("investigator_sessions.json")["mode"] == "cards"
