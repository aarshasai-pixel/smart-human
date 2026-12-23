"""T3 calculators on TEST01: cited inputs, ledger filters, refusals."""
import json

from tests.agent.conftest import call, ids_of


def calc(ctx, name, **inputs):
    return call(ctx, "t3_calc", name=name, inputs=json.dumps(inputs))


def test_balance_shortfall_cited(ctx, expected):
    bal = ids_of(ctx, text_any=["avl bal"])[0]
    emi = ids_of(ctx, text_any=["emi of rs.4,597"])[0]
    r = calc(ctx, "balance_shortfall", balance=dict(value=expected["balance"], source=bal), debit=dict(value=expected["emi_due"], source=emi))
    assert r["calc_id"].startswith("calc:") and abs(r["result"]["shortfall"] - expected["shortfall"]) < 0.5
    assert call(ctx, "t3_get", calc_id=r["calc_id"])["result"] == r["result"]


def test_uncited_and_wrong_number_refused(ctx):
    bal = ids_of(ctx, text_any=["avl bal"])[0]
    assert calc(ctx, "balance_shortfall", balance=2104.83, debit=dict(value=4597, source=bal))["error"] == "uncited_input"
    assert calc(ctx, "balance_shortfall", balance=dict(value=9999, source=bal), debit=dict(value=4597, source=bal))["error"] == "number_not_in_source"


def test_list_of_transactions_refused(ctx):
    assert calc(ctx, "sum_evidence", filter=[{"amount": 1285}])["error"] == "use_ledger_filter"


def test_sum_evidence_by_filter(ctx, expected):
    r = calc(ctx, "sum_evidence", filter=dict(payee_type="hospital", **{"from": "2026-09", "to": "2026-09"}))
    assert abs(r["result"]["total"] - sum(expected["hospital_amounts"])) < 0.5


def test_sum_evidence_accepts_flat_cited_values(ctx, expected):
    ids = ids_of(ctx, text_any=["avl bal"])
    bal = expected["balance"]
    nested = calc(ctx, "sum_evidence", values=[dict(value=dict(value=bal, source=ids[0]))])
    flat = calc(ctx, "sum_evidence", values=[dict(value=bal, source=ids[0])])
    assert nested.get("calc_id", "").startswith("calc:") and flat.get("calc_id", "").startswith("calc:")
    assert abs(flat["result"]["total"] - nested["result"]["total"]) < 0.5


def test_short_loan_cost(ctx, expected):
    em = ids_of(ctx, text_any=["your loan of rs.25,500"])[0]
    sl = expected["short_loan"]
    r = calc(ctx, "short_loan_cost", net_received=dict(value=sl["received"], source=em), total_repay=dict(value=sl["repay"], source=em),
             days=dict(value=sl["days"], source=em))
    assert abs(r["result"]["cost"] - sl["cost"]) < 1 and abs(r["result"]["simple_yearly_rate"] - sl["rate"]) < 1


def test_loan_flow_and_proven_cycle(ctx, expected):
    r = calc(ctx, "loan_flow", **{"from": "2026-09", "to": "2026-09"})
    assert r["result"] and "timing_view" in r
    c = calc(ctx, "proven_cycle", filter=dict(counterparty="IDFC First"))
    assert c["result"]["proven"] is True and c["result"]["next_date"] == expected["idfc_next"]


def test_quoted_keys_and_wrong_filter_are_handled(ctx):
    quoted = call(ctx, "t3_calc", name="loan_flow",
                  inputs={'"from"': "2026-09", '"to"': "2026-09"})
    assert quoted.get("calc_id", "").startswith("calc:")
    bad = call(ctx, "t3_calc", name="loan_flow", inputs={'"filter"': {'"is_lender"': True}})
    assert bad["error"] == "bad_input"
    assert "does not take a filter" in bad["reason"]
    assert "from" in bad["reason"]


def test_ported_loan_maths_match_calc_py():
    """Same numbers as instinct-ai calc.py on a made-up loan (no ctx: formulas only)."""
    from smart_human.agent.tools.t3_calc.library import _monthly_rate, _step
    r = _monthly_rate(100000, 3321.43, 36)          # a 36-month loan at 12% a year has EMI 3,321.43
    assert abs(r * 1200 - 12.0) < 0.01
    emi = 100000 * 0.01 / (1 - 1.01 ** -36)
    n, b, interest = _step(100000, emi, 0.01)
    assert n == 36 and abs(interest - (emi * 36 - 100000)) < 1


def test_every_calculator_is_ported():
    from smart_human.agent.tools.t3_calc.registry import CALCS
    assert not [n for n, c in CALCS.items() if c.status == "not_ported"]
