"""H14: auditor and writer runtime, submit_verdict / submit_message checks. Made-up TEST01 data only."""
import json
import os

from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.orchestrator import run_user
from tests.agent.conftest import HERE, call, config

SCRIPT = os.path.join(HERE, "fixtures", "mock_investigator.json")


def _propose(ctx):
    bills = [i["id"] for i in call(ctx, "t1_search", text_any=["house id"], limit=50)["items"]]
    cnt = call(ctx, "t1_count", definition="house tax bills", text_any=["house id"])
    cutoff = ctx.run.data_cutoff
    out = call(ctx, "t6_propose_finding", area="govt_tax", subject="Lucknow Nagar Nigam", kind="check", action="1. Open the latest house tax bill. 2. Pay it before the due date.",
               person="holder", depth="D1", title="House tax bills every month",
               claims=[dict(text="There were 12 house tax bills; the amount went from ₹5,008 to ₹5,354.", type="data",
                            support=[bills[0], bills[-1], cnt["count_id"]], as_of=cutoff)],
               produced_by=dict(phase="areas"))
    assert out["status"] == "proposed", out
    return call(ctx, "get_finding", _role="auditor", finding_id=out["finding_id"])


def _pass_verdict(f):
    claims = []
    ids = []
    for i, c in enumerate(f.get("claims") or []):
        support = list(c.get("support") or [])
        ids += support
        claims.append(dict(index=i, result="supported", severity="none", reason="checked against the cited IDs",
                           checked_ids=support))
    return dict(finding_id=f["finding_id"], verdict="pass", reason="every claim is supported", claims=claims,
                finding_checks=[dict(check="who", result="ok", severity="none", reason="holder", checked_ids=[])],
                checked_ids=ids)


def _valid_message(f):
    support = (f["claims"][0].get("support") or ["action"])[0]
    return dict(finding_ids=[f["finding_id"]], language="en",
                hook="A look at your house tax bills",
                text="There were 12 house tax bills; the amount went from ₹5,008 to ₹5,354.",
                reply_brief=[dict(**{"if": "I already paid", "say": "Thank them and note it."}),
                             dict(**{"if": "This is not mine", "say": "Pass to a person."})],
                numbers_used=[dict(value="12", source=support), dict(value="₹5,008", source=support),
                              dict(value="₹5,354", source=support)],
                howto_ids=[], question_ids=[])


def test_hold_without_reason_code_is_refused(ctx):
    f = _propose(ctx)
    args = _pass_verdict(f)
    args.update(verdict="hold", reason="needs a person")
    out = call(ctx, "submit_verdict", _role="auditor", **args)
    assert out.get("error")


def test_high_with_pass_is_refused(ctx):
    f = _propose(ctx)
    args = _pass_verdict(f)
    args["claims"][0]["severity"] = "HIGH"
    out = call(ctx, "submit_verdict", _role="auditor", **args)
    assert out.get("error") == "high_needs_fix"


def test_missing_claim_index_is_refused(ctx):
    f = _propose(ctx)
    args = _pass_verdict(f)
    args["claims"] = []
    out = call(ctx, "submit_verdict", _role="auditor", **args)
    assert out.get("error") == "claims_incomplete"


def test_verdict_enum_junk_is_stripped(ctx):
    f = _propose(ctx)
    args = _pass_verdict(f)
    args["verdict"] = 'pass"}}]}]; \n'
    args["claims"][0]["result"] = "supported,severity:"
    args["finding_checks"][0]["check"] = "who,result:"
    args["finding_checks"][0]["result"] = "ok,severity:"
    out = call(ctx, "submit_verdict", _role="auditor", **args)
    assert out.get("status") == "passed"


def test_full_verdict_is_stored(ctx):
    f = _propose(ctx)
    args = _pass_verdict(f)
    out = call(ctx, "submit_verdict", _role="auditor", **args)
    assert out.get("status") == "passed"
    stored = call(ctx, "get_finding", _role="auditor", finding_id=f["finding_id"])
    v = stored["verification"]
    assert v["verdict"] == "pass" and v["claims"] and v["finding_checks"]
    assert stored.get("tier0", {}).get("status") == "passed"


def test_submit_message_number_missing_is_refused(ctx):
    f = _propose(ctx)
    call(ctx, "submit_verdict", _role="auditor", **_pass_verdict(f))
    msg = _valid_message(f)
    msg["numbers_used"] = [dict(value="12", source=msg["numbers_used"][0]["source"])]
    out = call(ctx, "submit_message", _role="writer", **msg)
    assert out.get("error") == "message_refused"
    assert any(x["error"] == "number_missing" for x in out.get("failures") or [])


def test_submit_message_url_not_from_howto_is_refused(ctx):
    f = _propose(ctx)
    call(ctx, "submit_verdict", _role="auditor", **_pass_verdict(f))
    msg = _valid_message(f)
    msg["text"] = msg["text"] + " See https://example.com/pay"
    out = call(ctx, "submit_message", _role="writer", **msg)
    assert out.get("error") == "message_refused"
    assert any(x["error"] == "url_not_from_howto" for x in out.get("failures") or [])


def test_submit_message_hook_with_digits_is_refused(ctx):
    f = _propose(ctx)
    call(ctx, "submit_verdict", _role="auditor", **_pass_verdict(f))
    msg = _valid_message(f)
    msg["hook"] = "Your 12 house tax bills"
    out = call(ctx, "submit_message", _role="writer", **msg)
    assert out.get("error") == "message_refused"
    assert any(x["error"] == "hook_has_digits" for x in out.get("failures") or [])


def test_valid_message_is_stored(ctx):
    f = _propose(ctx)
    call(ctx, "submit_verdict", _role="auditor", **_pass_verdict(f))
    out = call(ctx, "submit_message", _role="writer", **_valid_message(f))
    assert out.get("received") is True
    rows = ctx.rows("messages.jsonl")
    assert rows and rows[-1]["hook"] == "A look at your house tax bills"
    assert rows[-1]["finding_ids"] == [f["finding_id"]]


def _auditor_script(messages):
    body = json.loads(messages[0]["text"])
    assert "investigator" not in json.dumps(body).lower() or "finding" in body
    assert set(body) >= {"run_context", "current_state", "finding", "tier0"}
    f = body["finding"]
    return dict(calls=[dict(name="submit_verdict", args=_pass_verdict(f))])


def _writer_script(messages):
    body = json.loads(messages[0]["text"])
    assert "age_at_send" in body
    f = body["finding"]
    return dict(calls=[dict(name="submit_message", args=_valid_message(f))])


def test_mock_auditor_and_writer_one_session_per_finding(tmp_path, test01):
    script = json.load(open(SCRIPT))
    script["auditor"] = _auditor_script
    script["writer"] = _writer_script
    llm = MockProvider(script)
    cfg = config(tmp_path)
    cfg.extra["investigator_mode"] = "single"     # the scripted investigator is one conversation
    ctx = run_user("TEST01", f"facts_v1:{test01}", cfg, llm=llm)
    found = ctx.rows("findings.jsonl")
    assert found
    auditor_starts = [c for c in llm.calls if c["role"] == "auditor" and len(c["messages"]) == 1]
    writer_starts = [c for c in llm.calls if c["role"] == "writer" and len(c["messages"]) == 1]
    assert len(auditor_starts) == len(found)
    passed = [f for f in found if f.get("status") == "passed"]
    assert len(writer_starts) == len(passed) == len(found)
    first = json.loads(writer_starts[0]["messages"][0]["text"])
    assert first.get("age_at_send")
    assert all("days" in row for row in first["age_at_send"])
    for start in auditor_starts:
        text = start["messages"][0]["text"]
        assert "investigator_transcript" not in text
        body = json.loads(text)
        assert "tier0" in body and "finding" in body
