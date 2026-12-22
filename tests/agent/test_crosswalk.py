"""H3b label crosswalk: one invented example per message-type row, then through the area rules."""
import json
import os

import pytest

from smart_human.agent.core.assets import Assets
from smart_human.agent.sources.crosswalk import to_rules_vocab
from smart_human.agent.steps.s02_area_discovery import Rules
from smart_human.agent.tools.t1_raw.index import norm

# Table-driven expected data: one invented N4/N5/N7 example per msg_type row.
ROWS = [
    dict(n=1, text="123456 is your OTP. Do not share.", lab=dict(sender_type="bank", message_class="fact"), expect="otp"),
    dict(n=2, text="OTP 998877 for your loan application.", lab=dict(sender_type="lender_nbfc", message_class="fact"),
         expect="loan_application"),
    dict(n=3, text="Pre-approved loan offer", lab=dict(sender_type="lender_nbfc", message_class="offer"), expect="loan_offer"),
    dict(n=4, text="Card offer for you", lab=dict(sender_type="card_issuer", message_class="offer",
                                                 template_labels=dict(account_type="credit_card")), expect="card_offer"),
    dict(n=5, text="Sale today", lab=dict(sender_type="merchant", message_class="marketing"), expect="promo"),
    dict(n=6, text="Loan rejected", lab=dict(sender_type="lender_nbfc", template_labels=dict(event_type="application_update", status="rejected")),
         expect="loan_rejected"),
    dict(n=7, text="Loan approved", lab=dict(sender_type="lender_nbfc", template_labels=dict(event_type="application_update", status="approved")),
         expect="loan_approved_pending"),
    dict(n=8, text="Disbursed", lab=dict(sender_type="lender_nbfc", template_labels=dict(event_type="application_update", status="disbursal_reported")),
         expect="loan_disbursed"),
    dict(n=9, text="Application received", lab=dict(sender_type="lender_nbfc", template_labels=dict(event_type="application_update")),
         expect="loan_application"),
    dict(n=10, text="Credit report pulled", lab=dict(sender_type="credit_bureau", template_labels=dict(event_type="credit_update")),
         expect="credit_report_pulled"),
    dict(n=11, text="EMI overdue", lab=dict(sender_type="lender_nbfc", template_labels=dict(event_type="alert", alert_type="overdue")),
         expect="emi_overdue"),
    dict(n=12, text="EMI bounced", lab=dict(sender_type="bank", template_labels=dict(event_type="alert", alert_type="bounce")),
         expect="bounce_or_penalty"),
    dict(n=13, text="Low balance", lab=dict(sender_type="bank", template_labels=dict(event_type="alert", alert_type="low_balance")),
         expect="balance_alert"),
    dict(n=14, text="Limit breach", lab=dict(sender_type="card_issuer", template_labels=dict(event_type="alert", alert_type="limit_breach")),
         expect="fee_warning"),
    dict(n=15, text="KYC pending", lab=dict(sender_type="bank", template_labels=dict(event_type="alert", alert_type="kyc")),
         expect="service_notice"),
    dict(n=16, text="You have 1GB data left", lab=dict(sender_type="telecom", template_labels=dict(event_type="alert")), expect="data_usage"),
    dict(n=17, text="Account alert", lab=dict(sender_type="bank", template_labels=dict(event_type="alert", alert_type="other")), expect="other"),
    dict(n=18, text="Card statement", lab=dict(sender_type="card_issuer", template_labels=dict(event_type="bill", account_type="credit_card")),
         expect="card_statement"),
    dict(n=19, text="Simpl bill", lab=dict(sender_type="lender_nbfc", institution="Simpl", template_labels=dict(event_type="bill")),
         expect="bnpl_statement"),
    dict(n=20, text="EMI overdue amount", lab=dict(sender_type="lender_nbfc", facts=dict(amt_overdue="100"),
                                                  template_labels=dict(event_type="bill", account_type="loan")), expect="emi_overdue"),
    dict(n=21, text="EMI paid", lab=dict(sender_type="lender_nbfc", template_labels=dict(event_type="bill", account_type="loan", status="paid")),
         expect="emi_paid"),
    dict(n=22, text="EMI due", lab=dict(sender_type="lender_nbfc", template_labels=dict(event_type="bill", account_type="loan")),
         expect="emi_due"),
    dict(n=23, text="Recharge done", lab=dict(sender_type="telecom", template_labels=dict(event_type="bill", bill_category="mobile", status="paid")),
         expect="recharge_done"),
    dict(n=24, text="Recharge due", lab=dict(sender_type="telecom", template_labels=dict(event_type="bill", bill_category="mobile")),
         expect="recharge_due"),
    dict(n=25, text="Premium due", lab=dict(sender_type="insurer", template_labels=dict(event_type="bill", bill_category="insurance_premium")),
         expect="insurance"),
    dict(n=26, text="Bill paid", lab=dict(sender_type="utility_biller", template_labels=dict(event_type="bill", status="paid")),
         expect="bill_paid"),
    dict(n=27, text="Bill due", lab=dict(sender_type="utility_biller", template_labels=dict(event_type="bill", status="due")),
         expect="bill_due_reminder"),
    dict(n=28, text="Bill generated", lab=dict(sender_type="utility_biller", template_labels=dict(event_type="bill")),
         expect="bill_generated"),
    dict(n=29, text="Mandate coming", lab=dict(sender_type="bank", template_labels=dict(event_type="mandate_update")),
         expect="mandate_upcoming", event_kind="upcoming_debit"),
    dict(n=30, text="NACH failed", lab=dict(sender_type="bank", template_labels=dict(account_type="loan", payment_mode="nach")),
         expect="bounce_or_penalty", event_kind="failed_debit"),
    dict(n=31, text="Wallet top-up", lab=dict(sender_type="wallet", template_labels=dict(event_type="transaction")),
         n7=dict(category="wallet top-up", group="Transfers"), expect="wallet_topup"),
    dict(n=32, text="Simpl spend", lab=dict(sender_type="lender_nbfc", institution="Simpl",
                                           template_labels=dict(event_type="transaction", direction="debit")),
         direction="debit", expect="bnpl_spend"),
    dict(n=33, text="Card payment received", lab=dict(sender_type="card_issuer",
                                                     template_labels=dict(event_type="transaction", account_type="credit_card", direction="credit")),
         direction="credit", expect="card_payment"),
    dict(n=34, text="EMI debit", lab=dict(sender_type="lender_nbfc", template_labels=dict(event_type="transaction", account_type="loan", direction="debit")),
         direction="debit", expect="emi_paid"),
    dict(n=35, text="Rs 10 debited", lab=dict(sender_type="bank", template_labels=dict(event_type="transaction", direction="debit")),
         direction="debit", expect="debit"),
    dict(n=36, text="Rs 10 credited", lab=dict(sender_type="bank", template_labels=dict(event_type="transaction", direction="credit")),
         direction="credit", expect="credit"),
    dict(n=37, text="Avl bal", lab=dict(sender_type="bank", template_labels=dict(event_type="balance")), expect="balance_alert"),
    dict(n=38, text="Policy lapsed", lab=dict(sender_type="insurer", template_labels=dict(event_type="account_update", status="lapsed", account_type="insurance")),
         expect="insurance"),
    dict(n=39, text="Account updated", lab=dict(sender_type="bank", template_labels=dict(event_type="account_update")), expect="service_notice"),
    dict(n=40, text="Claim update", lab=dict(sender_type="insurer", template_labels=dict(event_type="case_update", case_type="insurance_claim")),
         expect="insurance"),
    dict(n=41, text="Case update", lab=dict(sender_type="bank", template_labels=dict(event_type="case_update")), expect="service_notice"),
    dict(n=42, text="Policy issued", lab=dict(sender_type="insurer", template_labels=dict(event_type="document_update", document_type="insurance_policy")),
         expect="insurance"),
    dict(n=43, text="Card statement pdf", lab=dict(sender_type="card_issuer",
                                                  template_labels=dict(event_type="document_update", document_type="account_statement", account_type="credit_card")),
         expect="card_statement"),
    dict(n=44, text="Document ready", lab=dict(sender_type="bank", template_labels=dict(event_type="document_update")), expect="service_notice"),
    dict(n=45, text="Your order is packed", lab=dict(sender_type="merchant", message_class="fact"),
         n7=dict(category="general shopping (online)", group="Shopping and personal"), expect="order_update"),
    dict(n=46, text="Hello", lab=dict(sender_type="other", message_class="none"), expect="other"),
]


def _item(row):
    lab = row["lab"]
    return dict(text=row["text"], subject=None, sender_type=lab.get("sender_type"), entity=lab.get("institution"),
                direction=row.get("direction") or (lab.get("template_labels") or {}).get("direction"),
                amounts=[dict(value=1, role="amt")] if "Rs" in row["text"] or lab.get("facts") else [],
                money_like=bool(lab.get("facts")), msg_class=lab.get("message_class")), lab


@pytest.mark.parametrize("row", ROWS, ids=[f"row{r['n']}" for r in ROWS])
def test_msg_type_row(row):
    item, lab = _item(row)
    out = to_rules_vocab(item, lab, row.get("event_kind"), row.get("n7"))
    assert out["msg_type"] == row["expect"], (row["n"], out)


def _rules():
    a = Assets()
    return Rules(a.json("area_rules_v1.json"), a.json("area_rules_sources_v1.json")), a.json("area_rules_v1.json")


def test_through_the_rules():
    R, _ = _rules()

    def place(text, lab, n7=None, direction=None, event_kind=None):
        item = dict(text=text, sender_type=lab.get("sender_type"), entity=lab.get("institution"), direction=direction,
                    amounts=[dict(value=10, role="amt")] if "Rs" in text else [], money_like="Rs" in text, source="sms")
        v = to_rules_vocab(item, lab, event_kind, n7)
        it = dict(source="sms", norm=norm(text), money=1 if item["amounts"] else 0, amounts=bool(item["amounts"]), **v)
        return R.classify_item(it)[0]

    bounce = place("EMI bounced", dict(sender_type="bank", template_labels=dict(event_type="alert", alert_type="bounce")))
    assert "bank_bounces" in bounce
    jio = place("Jio recharge due", dict(sender_type="telecom", template_labels=dict(event_type="bill", bill_category="mobile")))
    assert "telecom" in jio
    simpl = place("Rs 200 spent", dict(sender_type="lender_nbfc", institution="Simpl",
                                       template_labels=dict(event_type="transaction", direction="debit")),
                  n7=dict(category="groceries (online, quick commerce)", group="Food"), direction="debit")
    assert "paylater_shopping" in simpl
    salary = place("Rs 32000 credited salary", dict(sender_type="employer", template_labels=dict(event_type="transaction", direction="credit")),
                   direction="credit")
    assert "income" in salary
    promo = place("Huge sale today", dict(sender_type="merchant", message_class="marketing"))
    assert promo == ["noise"]


def test_crosswalk_outputs_exist_in_rules():
    rules = Assets().json("area_rules_v1.json")
    labels = rules.get("labels")
    known_msg = set(rules.get("noise_types") or []) | set(rules.get("offer_types") or []) | set(rules.get("lookup_1_type") or {})
    known_msg |= set(rules.get("generic_bill_types") or [])
    for p in rules.get("lookup_2a_pair") or []:
        known_msg.add(p["msg_type"])
    known_msg |= {"debit", "credit", "other", "service_notice", "balance_alert", "promo"}
    known_sender = set(rules.get("lookup_2b_sender") or {}) | {p["sender_type"] for p in rules.get("lookup_2a_pair") or []}
    known_sender |= {"unknown", "bank", "lender", "card", "bnpl"}
    known_payee = {p["payee_type"] for p in rules.get("lookup_3_payee") or []} | {""}
    table = json.load(open(Assets().path("label_crosswalk_v1.json")))
    for row in table["sender_type"]:
        assert row["to"] in known_sender or row["to"] == "unknown", row
    for row in table["msg_type"]:
        assert row["to"] in known_msg or row["to"] in ("other", "otp", "promo"), row
    for row in table["payee_type"]:
        assert row["to"] in known_payee, row


def test_coverage_on_test01(ctx):
    m = ctx.get("area_map.json")
    mapping_ok = m["counts"]["adds_up"]
    assert mapping_ok
    gaps = m.get("labels_no_rule_covers") or []
    print("label_gap values:", gaps)
    idx = ctx.t1
    placed = {r[0] for r in idx.db.execute("select id from item_area")}
    ids = {r[0] for r in idx.db.execute("select id from items")}
    assert ids == placed
