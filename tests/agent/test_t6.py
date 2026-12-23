"""T6 propose_finding: the exact checks (T6 §6), keys, warnings, limits."""
import json

from tests.agent.conftest import call, ids_of
from tests.agent.test_t4 import ref_ctx


def house_tax(ctx, **over):
    bills = ids_of(ctx, text_any=["house id"])
    cnt = call(ctx, "t1_count", definition="house tax bills", text_any=["house id"])
    f = dict(area="govt_tax", subject="Lucknow Nagar Nigam", kind="check", action="1. Open the latest house tax bill. 2. Pay it before the due date.", person="holder", depth="D1",
             title="House tax bills every month",
             claims=[dict(text="There were 12 house tax bills; the amount went from ₹5,008 to ₹5,354.", type="data",
                          support=[bills[0], bills[-1], cnt["count_id"]], as_of=ctx.run.data_cutoff)],
             produced_by=dict(phase="areas"))
    f.update(over)
    return f


def propose(ctx, f):
    return call(ctx, "t6_propose_finding", **f)


def test_accepts_and_stores(ctx):
    r = propose(ctx, house_tax(ctx))
    assert r["status"] == "proposed", r
    assert r["insight_key"] == "govt_tax:lucknownagarnigam" and r["finding_id"].startswith("find:")
    stored = ctx.rows("findings.jsonl")
    assert stored[-1]["finding_id"] == r["finding_id"] and stored[-1]["status"] == "proposed"
    assert "no deadline and no money at stake" in r["warnings"]
    dup = propose(ctx, house_tax(ctx))                              # same key, kind and subject: one issue, one finding
    assert dup["status"] == "rejected" and 11 in dup["checks_failed"] and r["finding_id"] in " ".join(dup["problems"])
    fix = propose(ctx, house_tax(ctx, title="House tax went up", related=[r["finding_id"]]))
    assert fix["status"] == "proposed", fix                         # a fix that lists the old finding is allowed


def test_card_needs_kind_and_steps(ctx):
    r = propose(ctx, house_tax(ctx, kind="recurring_bill"))
    assert 10 in r["checks_failed"] and "kind must be one of" in r["problems"][0]
    r = propose(ctx, house_tax(ctx, action=""))
    assert 10 in r["checks_failed"] and "numbered steps" in " ".join(r["problems"])
    r = propose(ctx, house_tax(ctx, kind="question", action=""))
    assert 10 in r["checks_failed"]
    ok = propose(ctx, house_tax(ctx, kind="question", action="", questions=["Is this house yours or a family member's?"]))
    assert ok["status"] == "proposed", ok


def test_number_not_in_sources(ctx):
    f = house_tax(ctx)
    f["claims"][0]["text"] = "There were 12 house tax bills totalling ₹62,174."
    r = propose(ctx, f)
    assert r["status"] == "rejected" and 3 in r["checks_failed"]
    assert "62,174" in r["problems"][0] and "t3_calc" in r["problems"][0]
    assert r["findings"] == len(ctx.rows("findings.jsonl"))


def test_ids_must_exist_and_match_type(ctx):
    f = house_tax(ctx)
    f["claims"][0]["support"].append("sms:TEST01:999999")
    assert 2 in propose(ctx, f)["checks_failed"]
    f = house_tax(ctx)
    f["claims"][0]["type"] = "derived"
    f["claims"][0]["support"] = [s for s in f["claims"][0]["support"] if s.startswith("sms:")]
    assert 2 in propose(ctx, f)["checks_failed"]
    f = house_tax(ctx)
    f["claims"][0]["type"] = "knowledge"
    assert 2 in propose(ctx, f)["checks_failed"]


def test_money_at_stake_from_a_calc(ctx):
    assert 4 in propose(ctx, house_tax(ctx, money_at_stake=dict(value=5354, unit="INR", period="month", source="sms:TEST01:000001")))["checks_failed"]
    calc = call(ctx, "t3_calc", name="sum_evidence", inputs=json.dumps(dict(filter=dict(payee_type="hospital"))))
    total = calc["result"]["total"]
    r = propose(ctx, house_tax(ctx, money_at_stake=dict(value=total, unit="INR", period="one_time", source=calc["calc_id"])))
    assert r["status"] == "proposed", r
    assert 4 in propose(ctx, house_tax(ctx, money_at_stake=dict(value=total + 100, unit="INR", period="one_time", source=calc["calc_id"])))["checks_failed"]


def test_person_unknown_needs_question(ctx):
    assert 6 in propose(ctx, house_tax(ctx, person="unknown"))["checks_failed"]
    ok = propose(ctx, house_tax(ctx, person="unknown", questions=[dict(text="Is this your house?", why="whose bill")]))
    assert ok["status"] == "proposed"


def test_as_of(ctx):
    f = house_tax(ctx)
    f["claims"][0]["as_of"] = "2026-12-01"
    assert 7 in propose(ctx, f)["checks_failed"]
    f["claims"][0]["as_of"] = ""
    assert 7 in propose(ctx, f)["checks_failed"]


def test_area_and_fields(ctx):
    assert 1 in propose(ctx, house_tax(ctx, area="moon_tax"))["checks_failed"]
    assert 1 in propose(ctx, house_tax(ctx, depth="D9"))["checks_failed"]
    assert propose(ctx, house_tax(ctx, claims=[]))["error"] == "missing_input"


def test_howto_must_be_approved(ctx):
    r = propose(ctx, house_tax(ctx, action=dict(text="Cancel it", cites=["howto:upi_autopay_cancel_gpay"])))
    assert 8 in r["checks_failed"] and "draft" in " ".join(r["problems"])


def test_subject_from_the_data(ctx):
    r = propose(ctx, house_tax(ctx, subject="Some Bank I made up"))
    assert 9 in r["checks_failed"]
    assert propose(ctx, house_tax(ctx, subject="general"))["status"] == "proposed"


def test_depth_warning_and_limit(ctx):
    r = propose(ctx, house_tax(ctx, depth="D3"))
    assert any("D3" in w for w in r["warnings"])
    ctx.state["_t6_calls"] = ctx.limits("investigator")["max_proposals"]
    assert propose(ctx, house_tax(ctx))["problems"] == ["limit_reached"]


def _knowledge(ctx, ref, text):
    return house_tax(ctx, claims=house_tax(ctx)["claims"] + [dict(text=text, type="knowledge", support=[ref], as_of=ctx.run.data_cutoff)])


def test_knowledge_claim_needs_found_and_supported(make_ctx):
    ctx = ref_ctx(make_ctx, "yes")
    r = call(ctx, "t4_lookup", question="What is the PMJJBY premium and cover?", kind="rule")
    ok = propose(ctx, _knowledge(ctx, r["ref_id"] + "#s1", "PMJJBY costs ₹436 a year for ₹2 lakh of cover."))
    assert ok["status"] == "proposed", ok
    again = dict(related=[ok["finding_id"]])                       # not a duplicate of the first
    assert 5 in propose(ctx, _knowledge(ctx, r["ref_id"], "PMJJBY costs ₹436 a year.") | again)["checks_failed"]   # whole lookup, no #sN
    assert 3 in propose(ctx, _knowledge(ctx, r["ref_id"] + "#s1", "PMJJBY costs ₹199 a year.") | again)["checks_failed"]


def test_knowledge_partly_is_rejected(make_ctx):
    ctx = ref_ctx(make_ctx, "partly")
    r = call(ctx, "t4_lookup", question="What is the PMJJBY premium and cover?", kind="rule")
    res = propose(ctx, _knowledge(ctx, r["ref_id"] + "#s1", "PMJJBY costs ₹436 a year, the best deal anywhere."))
    assert 5 in res["checks_failed"] and "partly" in " ".join(res["problems"])
