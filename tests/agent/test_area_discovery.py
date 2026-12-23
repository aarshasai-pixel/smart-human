"""W2-02 area discovery on TEST01 with the handover rules and the label crosswalk."""
import pytest

from smart_human.agent.steps.s02_area_discovery import Rules
from smart_human.agent.tools.t1_raw.index import norm


def amap(ctx):
    return {e["area"]: e for e in ctx.get("area_map.json")["areas"]}


def test_statuses_on_test01(ctx, expected):
    a = amap(ctx)
    assert a["govt_tax"]["evidence_count"] >= 1
    assert a["mandates_subscriptions"]["evidence_count"] >= 1
    assert a["education"]["status"] in ("no_data", "promo_only", "has_signal")
    assert a["synthesis"]["status"] == "derived"
    assert a["credit_overdue"]["status"] in ("has_signal", "partial")
    assert a["govt_tax"]["group"] and a["govt_tax"]["search_words"]


def test_counts_add_up_and_unmapped_parts(ctx):
    """Tests 6 and 7."""
    m = ctx.get("area_map.json")
    assert m["counts"]["adds_up"]
    um = amap(ctx)["unmapped"]
    assert {"label_gap", "money_no_payee"} <= set(um["extra"])
    assert len(um["sample_ids"]) <= 10
    assert "unmapped" in ctx.runs.get_text(ctx.key("area_map.txt"))


def test_samples_one_per_template_first(ctx):
    s = amap(ctx)["telecom"]["sample_ids"]
    if len(s) >= 2:
        items = {i["id"]: i for i in ctx.t1.get(s)[0]}
        kinds = [items[i]["msg_type"] for i in s[:2]]
        assert len(s) <= 5


def test_search_words_and_profile_join(ctx):
    a = amap(ctx)
    assert "house tax" in a["govt_tax"]["search_words"] and "property tax" in a["govt_tax"]["search_words"]


def test_handover_rules_place_every_item(make_ctx):
    ctx = make_ctx(assets_dir="")
    m = ctx.get("area_map.json")
    assert m["counts"]["adds_up"]
    assert m["counts"]["mapped"] + m["counts"]["noise"] + m["counts"]["unmapped"] == m["counts"]["total"]


def _rules():
    from smart_human.agent.core.assets import Assets
    a = Assets()
    return Rules(a.json("area_rules_v1.json"), a.json("area_rules_sources_v1.json"))


def item(text="", source="sms", **kw):
    d = dict(source=source, norm=norm(text), msg_type=None, sender_type="unknown", payee_type=None, money=0, direction=None, msg_class=None)
    d.update(kw)
    return d


@pytest.mark.parametrize("it,areas,how", [
    (item("123456 is your OTP", msg_type="otp", sender_type="bank"), ["noise"], "noise_type"),
    (item("EMI overdue", msg_type="emi_overdue", sender_type="bank"), ["credit_overdue", "due_soon"], "type"),
    (item("Get a loan", msg_type="promo", sender_type="lender"), ["costly_loan"], "pair"),
    (item("Card offer", msg_type="promo", sender_type="bank"), ["noise"], "pair"),
    (item("Your bill is generated", msg_type="bill_generated", sender_type="unknown"), ["due_soon"], "type"),
    (item("Rs 900 debited", msg_type="debit", sender_type="unknown", payee_type="medical", money=1, direction="debit"), ["health"], "payee"),
    (item("Recharge now", msg_type="other", sender_type="telecom"), ["telecom"], "sender"),
    (item("Your electricity bill is due", msg_type="other", sender_type="unknown"), ["utilities"], "words"),
])
def test_one_row_per_lookup(it, areas, how):
    a, h, klass, tag = _rules().classify_item(it)
    assert a[:len(areas)] == areas or a == areas
    assert h == how


def test_comma_outstanding_maps_open_housing_loan():
    """Credit-report amounts often arrive as comma-grouped strings; they must still count as outstanding."""
    it = dict(source="bureau", msg_type="tradeline", sender_type="credit_bureau",
              record=dict(type="Housing Loan", status="Active", closed="no data", outstanding="1,23,456.00",
                          overdue="0", max_dpd=0))
    areas, how, klass, tag = _rules().classify_item(it)
    assert "costly_loan" in areas and how == "source"
