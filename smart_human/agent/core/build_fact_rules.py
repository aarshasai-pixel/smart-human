"""Build the ordered fact rules (area_rules_v1.json "fact_rules") from the Rules tab of the area-rules sheet.

    python -m smart_human.agent.core.build_fact_rules            # reads assets/area_rules_sheet_v1.tsv, rewrites the section
    python -m smart_human.agent.core.build_fact_rules --check    # exits 1 if the file is out of date

The sheet is the source of truth (Decisions tab, no. 18: this sheet, not Codex's routing zip). Export the Rules tab as
TSV over assets/area_rules_sheet_v1.tsv and run this. Rows are kept in sheet order and the first match wins
(steps/fact_rules.py). Lookup rows (payee type, label alone, document type, sender) are read from the sheet text;
rows whose condition needs more than a lookup have their condition written out below, keyed by rule number, so a
changed condition in the sheet must be changed here too (the --check run and tests/agent/test_fact_rules.py catch a
new or renumbered row that has no condition).

Match keys (all must hold): label_in, label_none, payment, not_payment, not_label_in, status_in, account_type_in,
sender_type_in, fact_type_in, document_type_in, payee_type_in, has_all, has_any, has_none, gt {field: n}, text_any,
text_all, text_none, sender_any, flag_true, any_of [match, ...].
Outcomes: areas (a list) | none (no area on purpose) | unknown_payee | same_as_main | words. plus_payee_area adds the
area that the payment's payee type gives (step 4). not_spent marks money not paid yet.
"""
import argparse
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(os.path.dirname(HERE), "assets")
SHEET = os.path.join(ASSETS, "area_rules_sheet_v1.tsv")
RULES = os.path.join(ASSETS, "area_rules_v1.json")

LOAN_AMOUNTS = ["amt_loan", "amt_max_loan_amount", "amt_offer_limit", "amt_requested_amount"]
NOT_SENDER_LABELS = ["other", "compliance_notice", "legal_notice", "service_disconnection", "escrow_release"]
CRYPTO_EXCHANGES = ["coindcx", "wazirx", "coinswitch", "zebpay", "mudrex", "bitbns", "giottus", "binance"]
NESL = ["nesl"]
NOT_PAID = ["scheduled", "promised", "due"]

# Conditions that are more than a lookup, by rule number. The look_at column still gives the labels or document types.
CONDITIONS = {
    1: dict(flag_true=["suspected_scam"]),
    2: dict(sender_any=NESL, text_any=["default"]),
    3: dict(sender_any=NESL, text_all=["debt information", "submit"], text_none=["default"]),
    4: dict(sender_any=NESL),
    8: dict(gt=dict(amt_overdue=1)),
    9: dict(label_in=["credit_enquiry"]),
    10: dict(label_in=["credit_report_summary"]),
    11: dict(),
    15: dict(account_type_in=["loan"]),
    16: dict(account_type_in=["bank_account", "investment"]),
    17: dict(status_in=["failed"]),
    18: dict(payee_type_in=["digital gold"]),
    19: dict(sender_type_in=["investment"]),
    20: dict(sender_type_in=["telecom"]),
    21: dict(status_in=NOT_PAID, account_type_in=["credit_card"]),
    22: dict(status_in=NOT_PAID),
    23: dict(account_type_in=["credit_card"]),
    24: dict(document_type_in=["invoice"], sender_type_in=["payments", "payment app", "payments app"], has_none=["due_date"]),
    25: dict(sender_type_in=["investment"]),
    26: dict(gt=dict(amt_overdue=1), account_type_in=["loan"]),
    27: dict(gt=dict(amt_overdue=1), account_type_in=["credit_card"]),
    28: dict(has_any=["policy_number", "amt_premium"]),
    29: dict(any_of=[dict(has_any=["loan_account_number", "amt_emi"]), dict(account_type_in=["loan"])]),
    30: dict(has_any=["card_number", "amt_minimum_due"]),
    31: dict(sender_type_in=["telecom"]),
    32: dict(has_any=["consumer_number"]),
    33: dict(has_all=["card_number"], has_any=LOAN_AMOUNTS),
    34: dict(has_any=LOAN_AMOUNTS),
    35: dict(sender_any=CRYPTO_EXCHANGES),
    36: dict(has_any=["folio_number", "scheme_name", "amt_nav", "units_quantity", "units_balance"]),
    37: dict(has_any=["amt_portfolio_value", "amt_invested_value"]),
    38: dict(sender_type_in=["investment"]),
    39: dict(sender_type_in=["lender", "loan app company"], has_any=["amt_outstanding"]),
    40: dict(has_any=["amt_ledger_balance"]),
    41: dict(has_any=["order_id"], sender_type_in=["merchant"]),
    42: dict(has_any=["reward_points_balance", "amt_reward_value"]),
    43: dict(sender_type_in=["investment"]),
    44: dict(sender_type_in=["telecom"]),
    45: dict(account_type_in=["credit_card"]),
    46: dict(sender_type_in=["government"]),
    47: dict(sender_type_in=["bank"]),
    48: dict(account_type_in=["loan"]),
    49: dict(account_type_in=["loan"]),
    50: dict(sender_type_in=["insurance"]),
    51: dict(sender_type_in=["credit bureau"]),
    52: dict(account_type_in=["bank_account"]),
    53: dict(any_of=[dict(has_any=["vehicle_number"]), dict(text_any=["challan"])]),
    54: dict(sender_type_in=["government"]),
    55: dict(sender_type_in=["telecom"]),
    56: dict(sender_type_in=["utility"]),
    57: dict(fact_type_in=["credit_update"], text_any=["checked", "accessed", "enquiry", "generated"]),
    58: dict(fact_type_in=["credit_update"]),
    59: dict(has_any=["complaint_number", "service_request_id"]),
    60: dict(fact_type_in=["bill"]),
    61: dict(fact_type_in=["mandate_update"]),
    62: dict(fact_type_in=["application_update"]),
    63: dict(fact_type_in=["case_update"]),
    64: dict(fact_type_in=["hold_placed", "hold_release", "hold_released"]),
}
NOT_SPENT = {21, 22}   # "Not paid yet, so do not count it as money spent"


def _split(text):
    return [x.strip() for x in str(text or "").split(",") if x.strip()]


def outcome(area_text):
    t = (area_text or "").strip()
    low = t.lower()
    if low == "no area on purpose":
        return dict(outcome="none")
    if low == "unknown payee":
        return dict(outcome="unknown_payee")
    if low == "same area as the main payment":
        return dict(outcome="same_as_main")
    if low == "the area whose words match":
        return dict(outcome="words")
    parts = _split(t)
    plus = any(p.lower().startswith("and the payee") for p in parts)
    areas = [p for p in parts if not p.lower().startswith("and the payee")]
    out = dict(outcome="areas", areas=areas)
    if plus:
        out["plus_payee_area"] = True
    return out


def match_for(no, step, look_at, condition):
    s = int(step.split(".")[0])
    m = {}
    if s == 1:
        pass
    elif s in (2, 6):
        m["document_type_in"] = _split(look_at)
    elif s == 3:
        if look_at.strip().lower() == "no label":
            m["label_none"] = True
        else:
            m["label_in"] = _split(look_at)
    elif s == 4:
        m["payee_type_in"] = [look_at.strip()]
        m["payment"] = True
    elif s == 5:
        m["label_in"] = [look_at.strip()]
    elif s == 7:
        m["sender_type_in"] = _split(look_at.split("=", 1)[1])
        m["not_payment"] = True
        m["not_label_in"] = list(NOT_SENDER_LABELS)
    elif s == 8:
        pass
    if s in (1, 2, 3) and (condition.strip() or no in CONDITIONS):
        if no not in CONDITIONS:
            raise SystemExit(f"rule {no} (step {s}) has a condition this builder does not know: {condition!r}. "
                             f"Add it to CONDITIONS in {__file__}.")
        m.update(CONDITIONS[no])
    return m


def build(sheet=SHEET):
    rows = list(csv.DictReader(open(sheet, encoding="utf-8"), delimiter="\t"))
    out = []
    for r in rows:
        no = int(r["no"])
        row = dict(no=no, step=r["step"], look_at=r["look_at"], condition=r["condition"], area_text=r["area"],
                   note=r["note"], status=r["status"], match=match_for(no, r["step"], r["look_at"], r["condition"]))
        row.update(outcome(r["area"]))
        if no in NOT_SPENT:
            row["not_spent"] = True
        out.append(row)
    nos = [r["no"] for r in out]
    if nos != list(range(1, len(nos) + 1)):
        raise SystemExit("rule numbers must run 1..n in sheet order")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sheet", default=SHEET)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    rules = build(a.sheet)
    doc = json.load(open(RULES, encoding="utf-8"))
    if a.check:
        ok = doc.get("fact_rules") == rules
        print("fact_rules up to date" if ok else "fact_rules out of date: run build_fact_rules")
        return 0 if ok else 1
    doc["fact_rules"] = rules
    with open(RULES, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    print(f"{len(rules)} fact rules written to {RULES}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
