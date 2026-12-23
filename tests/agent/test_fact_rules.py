"""The area-rules sheet in code: every Rules-tab row is a fact rule, in order; first match wins; the fixes for copies,
paid bills and NeSL repeats; the no-area report; v3 run folders read without the crosswalk. Made-up data only."""
import json
import os
import shutil

import pytest

from smart_human.agent.core import build_fact_rules as B
from smart_human.agent.core.assets import Assets
from smart_human.agent.steps import fact_rules as FR
from smart_human.agent.steps.s02_area_discovery import Rules
from smart_human.agent.sources.facts_v1 import FactsV1
from tests.agent.conftest import build_ctx


@pytest.fixture(scope="module")
def rules():
    a = Assets()
    R = Rules(a.json("area_rules_v1.json"), a.json("area_rules_sources_v1.json"))
    return FR.FactRules(R.r, R.word_areas)


def fact(fid="f1", **kw):
    base = dict(fact_id=fid, item_id=None, label=None, fact_type=None, status=None, account_type=None, sender_type=None,
                document_type=None, company=None, sender=None, fields={}, payee_type=None, payment_id=None, in_ledger=False,
                ts="2026-10-01T10:00:00", text="")
    base.update(kw)
    return base


# ------------------------------------------------------------------ the sheet is in the file
def test_every_sheet_row_is_a_rule_in_order():
    doc = json.load(open(B.RULES, encoding="utf-8"))
    sheet = B.build()
    assert doc["fact_rules"] == sheet, "run python -m smart_human.agent.core.build_fact_rules"
    assert [r["no"] for r in doc["fact_rules"]] == list(range(1, 285))
    assert B.main(["--check"]) == 0


def test_every_rule_area_is_a_known_area():
    a = Assets()
    known = {x["id"] for x in a.json("areas_v1.json")["areas"]}
    for r in a.json("area_rules_v1.json")["fact_rules"]:
        assert set(r.get("areas") or []) <= known, r["no"]
    for new in ("refunds_failed_payments", "recovery_legal", "credit_score", "loan_changes", "govt_benefits",
                "complaints_disputes", "everyday_spending"):
        assert new in known
    assert "food_delivery" not in known


def test_an_unknown_area_in_the_rules_stops_the_run(tmp_path):
    src = os.path.dirname(B.RULES)
    for name in ("areas_v1.json", "area_rules_sources_v1.json"):
        shutil.copy(os.path.join(src, name), tmp_path / name)
    doc = json.load(open(B.RULES, encoding="utf-8"))
    doc["fact_rules"][0]["areas"] = ["no_such_area"]
    json.dump(doc, open(tmp_path / "area_rules_v1.json", "w"))
    from smart_human.agent.core.assets import AssetError
    with pytest.raises(AssetError):
        Assets(overrides=str(tmp_path)).json("areas_v1.json")


def test_govt_benefit_words_moved_out_of_income():
    r = Assets().json("area_rules_v1.json")
    for sec in ("lookup_4_words_classify", "word_guide"):
        for w in ("pm kisan", "scholarship", "dbt", "subsidy"):
            assert w not in r[sec].get("income", [])
        assert {"pm kisan", "scholarship"} <= set(r[sec]["govt_benefits"])


# ------------------------------------------------------------------ the engine
def test_label_alone_and_payee_type(rules):
    assert rules.classify(fact(label="emi_bounce"))["areas"] == ["bank_bounces"]
    r = rules.classify(fact(label="debit", payee_type="groceries (kirana)"))
    assert r["areas"] == ["everyday_spending"] and r["rule"] == 83
    assert rules.classify(fact(label=None, fact_type="transaction", payee_type="salary"))["areas"] == ["income"]


def test_first_match_wins(rules):
    r = rules.classify(fact(label="debit", status="failed", payee_type="groceries (kirana)"))
    assert r["rule"] == 17 and r["areas"] == ["refunds_failed_payments"]
    r = rules.classify(fact(label="bill_due", account_type="loan", fields=dict(amt_overdue="2,500")))
    assert r["rule"] == 26 and r["areas"] == ["credit_overdue"]


def test_not_paid_yet_adds_the_payee_area_and_is_not_spent(rules):
    r = rules.classify(fact(label="debit", status="scheduled", account_type="credit_card", payee_type="OTT and streaming"))
    assert r["rule"] == 21 and r["areas"] == ["credit_cards", "due_soon", "mandates_subscriptions"] and r["not_spent"]


def test_outcomes_none_and_unknown_payee(rules):
    assert rules.classify(fact(label="balance"))["outcome"] == "none"
    r = rules.classify(fact(label="debit", payee_type="unknown"))
    assert r["outcome"] == "unknown_payee" and r["rule"] == 103


def test_sender_rule_is_not_for_payments(rules):
    assert rules.classify(fact(label="telecom_usage_x", sender_type="insurance"))["areas"] == ["insurance"]
    r = rules.classify(fact(label="debit", sender_type="insurance", payee_type="not a known type"))
    assert r["outcome"] == "no_match"
    assert rules.classify(fact(label="other", sender_type="insurance"))["outcome"] == "no_match"   # label other: not by sender


def test_nesl_and_words(rules):
    r = rules.classify(fact(label="other", company="NeSL", text="your loan account is in default as reported"))
    assert r["rule"] == 2 and r["areas"] == ["credit_overdue", "recovery_legal"]
    assert rules.classify(fact(label=None, text="the furniture rental is due"))["areas"] == ["rentals"]
    assert rules.classify(fact(label=None, text="nothing to see"))["outcome"] == "no_match"


def test_copies_paid_bills_and_nesl_repeats(rules):
    facts = [fact("main", label="debit", payee_type="electricity", payment_id="p1"),
             fact("copy", label="debit", payee_type="counted on the paired row", payment_id="p1"),
             fact("lonely", label="debit", payee_type="counted on the paired row", payment_id="p9"),
             fact("paid", label="bill_due", status="completed", fields=dict(consumer_number="X1")),
             fact("n1", company="NeSL", label="other", text="Debt ID: AB1234 default", ts="2026-08-01"),
             fact("n2", company="NeSL", label="other", text="Debt ID: AB1234 default", ts="2026-09-01")]
    res = FR.classify_all(rules, facts)
    assert res["copy"]["areas"] == ["utilities"]
    assert res["lonely"]["outcome"] == "no_match"
    assert res["paid"]["areas"] == ["utilities"] and "paid" in res["paid"]["reason"]
    assert res["n2"]["areas"] == ["credit_overdue", "recovery_legal"]
    assert res["n1"]["outcome"] == "none" and "NeSL" in res["n1"]["reason"]


def test_coverage_counts_unknown_payees_apart(rules):
    facts = [fact("a", label="emi_bounce"), fact("b", label="debit", payee_type="unknown"), fact("c", label="zzz")]
    cov = FR.coverage(facts, FR.classify_all(rules, facts))
    assert cov["facts"] == 3 and cov["unknown_payee"] == 1 and cov["no_area"] == 1
    assert cov["pct_no_area"] == 66.7 and cov["pct_no_area_excluding_unknown_payee"] == 33.3
    assert cov["no_area_by_label"] == [dict(label="zzz", n=1, examples=["c"])]


# ------------------------------------------------------------------ a v3 run folder
def make_v3(folder):
    """Turn the made-up TEST01 run folder into a v3 one: n4 facts for its messages, a ledger with payment_id/members."""
    msgs = [json.loads(l) for l in open(os.path.join(folder, "n3/messages.jsonl")) if l.strip()]
    sms = [m for m in msgs if m.get("kind") != "email"]
    rows, ledger = [], []
    for n, m in enumerate(sms[:6]):
        rows.append(dict(fact_id=f"n4f{n}", msg_id=m["msg_id"], kind="sms", ts_iso=m.get("ts_iso"), event="debit",
                         fact_type="transaction", status="completed", account_type="bank_account", sender_type="bank",
                         company="Example Bank", fields=dict(amt_transaction="100")))
    rows[0]["event"] = "emi_bounce"
    rows[1]["event"] = "balance"
    rows.append(dict(fact_id="n4copy", msg_id=sms[2]["msg_id"], kind="sms", event="debit", fact_type="transaction",
                     status="completed", sender_type="bank", fields={}))
    ledger.append(dict(payment_id="pay1", ts="2026-10-01", amount=100.0, status="completed",
                       members=[dict(fact_id="n4f2"), dict(fact_id="n4copy")]))
    ledger.append(dict(payment_id="pay2", ts="2026-10-02", amount=50.0, status="completed", members=[dict(fact_id="n4f3")]))
    with open(os.path.join(folder, "n4/facts.jsonl"), "w") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in rows)
    os.makedirs(os.path.join(folder, "n7"), exist_ok=True)
    with open(os.path.join(folder, "n7/labels.jsonl"), "w") as fh:
        fh.write(json.dumps(dict(payment_id="pay1", category="electricity")) + "\n")
        fh.write(json.dumps(dict(fact_id="n4copy", category="counted on the paired row")) + "\n")
        fh.write(json.dumps(dict(payment_id="pay2", category="unknown")) + "\n")
    with open(os.path.join(folder, "n5/ledger.jsonl"), "a") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in ledger)
    return rows


def test_v3_folder_goes_through_the_fact_rules(tmp_path, copy_user):
    folder = copy_user("v3")
    make_v3(folder)
    src = FactsV1(folder, "TEST01")
    facts = {f["fact_id"]: f for f in src.facts()}
    assert facts["n4f2"]["payee_type"] == "electricity" and facts["n4f2"]["payment_id"] == "pay1"
    assert facts["n4copy"]["payee_type"] == "counted on the paired row" and facts["n4f2"]["in_ledger"]
    assert facts["n4f0"]["label"] == "emi_bounce" and facts["n4f0"]["item_id"]
    ctx = build_ctx(tmp_path, folder, steps=(0, 1, 2))
    rows = {r["fact_id"]: r for r in ctx.rows("fact_areas.jsonl")}
    assert rows["n4f0"]["areas"] == ["bank_bounces"] and rows["n4f0"]["rule"] == 240
    assert rows["n4f1"]["outcome"] == "none"
    assert rows["n4copy"]["areas"] == ["utilities"]
    assert rows["n4f3"]["outcome"] == "unknown_payee"
    assert all("text" not in r for r in rows.values())                      # no message text in the fact file
    am = ctx.get("area_map.json")
    cov = am["fact_coverage"]
    assert cov["facts"] == len(rows) and cov["unknown_payee"] >= 1
    assert "not counting unknown payees" in am["report"]
    assert "Facts " in ctx.runs.get_text(ctx.key("area_map.txt"))
    item0 = facts["n4f0"]["item_id"]
    got = ctx.t1.db.execute("select area from item_area where id = ?", (item0,)).fetchall()
    assert {r[0] for r in got} == {"bank_bounces"}


def test_ledger_rows_without_kind_are_movements(tmp_path, copy_user):
    folder = copy_user("v3b")
    before = len(FactsV1(folder, "TEST01").ledger())
    with open(os.path.join(folder, "n5/ledger.jsonl"), "a") as fh:
        fh.write(json.dumps(dict(row_id="v3row", ts="2026-10-05T09:00:00", amount=10.0, status="completed", direction="debit")) + "\n")
        fh.write(json.dumps(dict(row_id="gap", kind="unexplained", status="open", amount=5.0)) + "\n")
    assert len(FactsV1(folder, "TEST01").ledger()) == before + 1


def test_a_loan_in_two_credit_reports_is_one_line():
    a = dict(lender="Example Finance", opened="2024-01-10", sanctioned="50,000", date_reported="2026-08-31", source="bureau_a", last4="1111")
    b = dict(a, date_reported="2026-09-30", source="bureau_b", last4="2222")
    other = dict(lender="Other Bank", opened="2023-05-01", sanctioned="10000", date_reported="2026-09-30")
    out = FactsV1._bureau_accounts(dict(accounts=[a, b, other]))
    assert len(out) == 2
    kept = next(x for x in out if x["lender"] == "Example Finance")
    assert kept["source"] == "bureau_b" and kept["also_reported_as"][0]["source"] == "bureau_a"


def test_area_check_command_prints_counts_only(copy_user, capsys):
    from smart_human.agent import area_check
    folder = copy_user("v3c")
    make_v3(folder)
    msgs = [json.loads(l) for l in open(os.path.join(folder, "n3/messages.jsonl")) if l.strip()]
    rc = area_check.main(["--folder", folder, "--user", "TEST01"])
    out = capsys.readouterr().out
    got = json.loads(out)
    assert rc in (0, 2) and got["folder_layout"] == "v3 facts" and got["facts"]["facts"] == 7
    assert "examples" not in out
    for m in msgs[:6]:
        assert (m.get("text") or "")[:25] not in out or not m.get("text")


def test_review_fixes(rules, copy_user):
    # N6 document types come as "kind / subtype"
    r = rules.classify(fact(document_type="loan_document / interest certificate", account_type="loan"))
    assert r["rule"] == 15 and r["areas"] == ["costly_loan"]
    # an amount field is not a Debt ID
    assert FR._debt_id(dict(fields=dict(amt_debt="5000"), text="")) is None
    assert FR._debt_id(dict(fields=dict(debt_id="AB12"), text="")) == "AB12"
    # N5 prefixes members with their node
    folder = copy_user("v3d")
    make_v3(folder)
    with open(os.path.join(folder, "n5/ledger.jsonl"), "a") as fh:
        fh.write(json.dumps(dict(group_id="g7", ts="2026-10-03", amount=1.0, status="completed", fids=["n4:n4f4", "n4:n4f5"])) + "\n")
    with open(os.path.join(folder, "n7/labels.jsonl"), "a") as fh:
        fh.write(json.dumps(dict(group_id="g7", category="salary")) + "\n")
    facts = {f["fact_id"]: f for f in FactsV1(folder, "TEST01").facts()}
    assert facts["n4f4"]["payment_id"] == "g7" and facts["n4f5"]["payee_type"] == "salary"


def test_suspected_scam_message_without_facts_gets_rule_1(rules, copy_user):
    folder = copy_user("v3e")
    make_v3(folder)
    labs = [json.loads(l) for l in open(os.path.join(folder, "n4/labelled_messages.jsonl")) if l.strip()]
    used = {json.loads(l)["msg_id"] for l in open(os.path.join(folder, "n4/facts.jsonl")) if l.strip()}
    target = next(l for l in labs if l["msg_id"] not in used)
    target["suspected_scam"] = True
    with open(os.path.join(folder, "n4/labelled_messages.jsonl"), "w") as fh:
        fh.writelines(json.dumps(l) + "\n" for l in labs)
    f = next(x for x in FactsV1(folder, "TEST01").facts() if x["fact_id"] == f"scam:{target['msg_id']}")
    assert rules.classify(f)["rule"] == 1
