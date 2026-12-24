"""v1-style rule checks over dossier facts. Each hit is a lead (ids + title), not a finding.

About 60 checks, reading field labels and ids only. No lender names and no amounts in the check text.
ideas.topics_held is not used (that helper was never committed on the source branch).
"""
import re
from datetime import date

from smart_human.agent.dossier.facts import parse_date

CARD = re.compile(r"credit card|\bcard\b", re.I)
CLOSED = re.compile(r"(?i)^\s*closed\b")
ACTIVE = re.compile(r"(?i)active|open|current|standard")
SETTLED = re.compile(r"(?i)settled|written[- ]?off")
OVERDUE_F = re.compile(r"(?i)overdue")
DPD_F = re.compile(r"(?i)\bdpd\b|days past due")
STATUS_F = re.compile(r"(?i)^(status|account status)$")
RATE_F = re.compile(r"(?i)interest rate|\brate\b|\broi\b|\bapr\b")
LIMIT_F = re.compile(r"(?i)limit|sanctioned|high credit")
OUT_F = re.compile(r"(?i)^(outstanding|principal outstanding|current balance|balance)$")
EMI_F = re.compile(r"(?i)^(emi|emi amount|instal+ment)")
SCORE_F = re.compile(r"(?i)score")
ENQ_F = re.compile(r"(?i)enquir")
BOUNCE = re.compile(r"(?i)\bbounce|returned unpaid|ecs return|nach return|mandate fail")
MANDATE = re.compile(r"(?i)mandate|autopay|auto[- ]debit|nach|ecs")
FEE = re.compile(r"(?i)\b(fee|charge|penalty|penal|late fee|minimum balance)\b")
COVER = re.compile(r"(?i)insur|policy|premium|cover|pmsby|pmjjby|esic")
VEHICLE = re.compile(r"(?i)vehicle|motor|two[- ]wheeler|car insurance|fastag")
KYC = re.compile(r"(?i)\bkyc\b|freeze|frozen|inoperative|dormant")
TAX = re.compile(r"(?i)\b(tax|gst|tds|notice|itr|80c|24b)\b")
IDLE = re.compile(r"(?i)balance|idle")
GOLD = re.compile(r"(?i)\bgold\b")
UNKNOWN = re.compile(r"(?i)unknown owner|owner unknown")
MIN_DUE = re.compile(r"(?i)min(imum)? due|revolving")
DUE = re.compile(r"(?i)\bdue\b")
ZERO = re.compile(r"(?i)^\s*0+(\.0+)?\s*$")


def _n(r):
    return r.get("number")


def _txt(r):
    return f"{r.get('item') or ''} {r.get('field') or ''} {r.get('value') or ''} {r.get('note') or ''}"


def _hit(hunch_id, title, entity, support, says="", move=""):
    return dict(hunch_id=hunch_id, title=title, entity=entity, support=list(support), says=says, move=move)


def _loans(facts):
    return [(item, rows) for (sec, item), rows in facts.entities.items() if sec == "loans_and_cards" and item]


def _field(rows, pat):
    return [r for r in rows if pat.search(r.get("field") or "")]


def _latest(rows):
    dated = [(parse_date(r.get("as_of")) or date.min, r) for r in rows]
    dated.sort(key=lambda x: x[0])
    return dated[-1][1] if dated else (rows[0] if rows else None)


def evaluate(facts, hunches, today):
    """Return a list of leads. `hunches` is used only to keep titles aligned with the library when present."""
    by_id = {h["id"]: h for h in hunches or []}
    today_d = parse_date(today) or date.today()
    leads = []

    def add(hid, title, entity, support, says="", move=""):
        h = by_id.get(hid) or {}
        leads.append(_hit(hid, h.get("question") or title, entity, support, says, move or (h.get("why") or "")))

    # --- bureau / credit ---
    overdue_rows = [r for r in facts.rows if OVERDUE_F.search(r.get("field") or "") and (_n(r) or 0) > 0]
    if overdue_rows:
        r = _latest(overdue_rows)
        add("overdue_now", "An overdue amount is on the latest figures", r.get("item") or "credit report",
            [x["fid"] for x in overdue_rows[:8]], says="an overdue field is above zero")

    dpd_rows = [r for r in facts.rows if DPD_F.search(_txt(r)) and (_n(r) or 0) > 0]
    if dpd_rows:
        r = dpd_rows[0]
        add("dpd_positive", "Days-past-due above zero", r.get("item") or "credit report",
            [x["fid"] for x in dpd_rows[:8]])

    scores = [r for r in facts.rows if SCORE_F.search(r.get("field") or "") and _n(r) and 300 <= _n(r) <= 900]
    if scores:
        latest = max(scores, key=lambda r: parse_date(r.get("as_of")) or date.min)
        d = parse_date(latest.get("as_of"))
        if d and (today_d - d).days > 90:
            add("bureau_report_stale", "The latest score is older than 90 days", "credit report", [latest["fid"]])
        if len(scores) >= 2:
            older = min(scores, key=lambda r: parse_date(r.get("as_of")) or date.max)
            if _n(latest) < _n(older) - 20:
                add("score_move_near_new_loan", "The score fell against an earlier reading", "credit report",
                    [latest["fid"], older["fid"]])

    enq = [r for r in facts.rows if ENQ_F.search(_txt(r))]
    if len(enq) >= 3:
        add("enquiry_burst", "Several credit enquiries are listed", "credit seeking", [r["fid"] for r in enq[:8]])
        add("enquiry_no_account", "Enquiries without a matching new account to check", "credit seeking",
            [r["fid"] for r in enq[:6]])
        add("enquiry_burst_v2", "Enquiry burst", "credit seeking", [r["fid"] for r in enq[:8]])

    settled = [r for r in facts.rows if SETTLED.search(_txt(r))]
    if settled:
        add("written_off_settled", "A settled or written-off mark is on the report", settled[0].get("item") or "credit",
            [r["fid"] for r in settled[:8]])
        add("settled_or_written_off", "Settled or written-off accounts", settled[0].get("item") or "credit",
            [r["fid"] for r in settled[:8]])
        add("score_monitoring_dispute", "A mark that may need a dispute or a close-out", "credit report",
            [r["fid"] for r in settled[:6]])

    # --- loans and cards ---
    rates = []
    for item, rows in _loans(facts):
        st = _latest(_field(rows, STATUS_F))
        status = str((st or {}).get("value") or "")
        closed = bool(st and CLOSED.search(status))
        out = _latest(_field(rows, OUT_F))
        emi = _latest(_field(rows, EMI_F))
        rate = _latest(_field(rows, RATE_F))
        lim = _latest(_field(rows, LIMIT_F))
        ov = [r for r in rows if OVERDUE_F.search(r.get("field") or "")]
        ids = [r["fid"] for r in rows[:12]]

        if CARD.search(item) and lim and out and _n(lim) and _n(out) is not None and _n(lim) > 0:
            util = 100 * _n(out) / _n(lim)
            if util >= 30:
                add("card_utilisation_high", "Card utilisation is high", item, [out["fid"], lim["fid"]])
                add("high_card_utilisation", "High card utilisation", item, [out["fid"], lim["fid"]])
            if MIN_DUE.search(" ".join(_txt(r) for r in rows)) or (emi and out and _n(out) and _n(emi) and _n(out) > 3 * (_n(emi) or 1)):
                add("min_due_habit", "A card balance that looks like revolving credit", item, ids[:6])
                add("card_revolving_debt", "Revolving card debt", item, ids[:6])

        if not closed and out and _n(out) == 0 and st and ACTIVE.search(status):
            add("zero_balance_still_active", "Zero balance but the account is still active", item,
                [out["fid"], st["fid"]])

        if not closed and (not rate or not _n(rate)):
            add("loan_rate_missing", "An open loan has no stated rate", item, ids[:4])

        if rate and _n(rate) and _n(rate) >= 1:
            rates.append((_n(rate), item, rate["fid"], out))
            if _n(rate) >= 14 and not CARD.search(item):
                add("nbfc_rate_refinance", "A loan rate well above typical bank rates", item, [rate["fid"]])
                add("loan_rate_vs_published", "Loan rate vs a typical published rate", item, [rate["fid"]])
                add("costly_apr_vs_kfs", "A costly rate to check against the letter", item, [rate["fid"]])

        if not closed and out and emi and _n(out) and _n(emi) and _n(emi) > 0 and _n(out) <= 3 * _n(emi):
            add("stalled_loan", "Few EMIs appear to remain", item, [out["fid"], emi["fid"]])
            add("prepay_small_expensive_loan", "A small remaining balance on a loan", item, [out["fid"], emi["fid"]])

        if GOLD.search(item) and not closed:
            add("gold_ltv", "A gold loan to check against the pledged value", item, ids[:6])
            add("gold_loan_rollover", "A gold loan that may roll over", item, ids[:6])
            add("gold_rollover", "Gold loan rollover", item, ids[:6])
            add("interest_only", "Interest-only gold or bullet repayment to check", item, ids[:6])

        if ov and any((_n(r) or 0) > 0 for r in ov):
            add("overdue_notices", "Overdue notices or amounts on a loan", item, [r["fid"] for r in ov[:6]])

        if UNKNOWN.search(" ".join(_txt(r) for r in rows)) or any(r.get("owner_unknown") for r in rows):
            add("unknown_owner_accounts", "An account whose owner is unknown", item, ids[:6])

        if not closed and CARD.search(item) is None and rate and _n(rate) and _n(rate) < 1 and emi:
            add("zero_cost_emi", "A near-zero stated rate with an EMI: check it is a no-cost EMI", item,
                [rate["fid"], emi["fid"]])

    if len(rates) >= 2:
        rates.sort()
        low, high = rates[0], rates[-1]
        if high[0] - low[0] >= 0.5:
            add("rate_gap_same_lender", "Two loans with different rates", high[1], [high[2], low[2]])
            add("repayment_order", "Repayment order: dearest loan first", high[1], [high[2], low[2]])
            add("rate_bureau_vs_letter", "Rates that disagree across sources", high[1], [high[2], low[2]])

    # opened as another closed
    opened, closed_items = [], []
    for item, rows in _loans(facts):
        st = _latest(_field(rows, STATUS_F))
        if st and CLOSED.search(str(st.get("value") or "")):
            closed_items.append((item, st["fid"]))
        else:
            opened.append((item, rows[0]["fid"] if rows else ""))
    if opened and closed_items:
        add("loan_opened_as_another_closed", "A loan opened around the time another closed", opened[0][0],
            [opened[0][1], closed_items[0][1]])
        add("loan_rollover", "A possible rollover from a closed loan", opened[0][0],
            [opened[0][1], closed_items[0][1]])

    # --- cash, income, obligations ---
    bals = []
    for (sec, item), rows in facts.entities.items():
        if sec != "accounts_and_balances":
            continue
        for r in rows:
            if IDLE.search(r.get("field") or "") and _n(r) is not None:
                bals.append(r)
    if bals:
        best = max(bals, key=lambda r: _n(r) or 0)
        if (_n(best) or 0) > 0 and rates:
            add("idle_cash_vs_costly_debt", "A stated balance next to costly debt", best.get("item") or "account",
                [best["fid"], rates[-1][2]])
            add("idle_cash_vs_loan", "Idle cash vs a loan", best.get("item") or "account", [best["fid"]])
            add("idle_cash_vs_debt", "Idle cash vs debt", best.get("item") or "account", [best["fid"]])
        if (_n(best) or 0) < 25000:
            add("no_emergency_buffer", "The largest stated balance is a small buffer", best.get("item") or "account",
                [best["fid"]])
        if (_n(best) or 0) == 0:
            add("low_balance_account_fees", "A zero or low stated balance", best.get("item") or "account", [best["fid"]])

    income = [r for r in facts.rows if r["section"] == "income" and _n(r)]
    emis = [e for _, rows in _loans(facts) for e in _field(rows, EMI_F) if _n(e)]
    if income and emis:
        add("emi_over_salary", "EMIs next to stated income", "income", [income[0]["fid"], emis[0]["fid"]])
        add("emi_burden_high", "EMI burden against income", "income", [income[0]["fid"], emis[0]["fid"]])
        add("affordability_unknown", "Affordability: income and EMIs both present, check the share", "income",
            [income[0]["fid"], emis[0]["fid"]])
    elif emis and not income:
        add("affordability_unknown", "EMIs with no readable income", "income", [emis[0]["fid"]])

    mandates = [r for r in facts.rows if MANDATE.search(_txt(r))]
    if mandates and closed_items:
        add("mandate_graveyard", "A mandate still listed after a loan closed", mandates[0].get("item") or "obligation",
            [mandates[0]["fid"], closed_items[0][1]])

    bounces = [r for r in facts.rows if BOUNCE.search(_txt(r))]
    if bounces:
        add("bounces", "Bounce or returned-payment rows", bounces[0].get("item") or "payments",
            [r["fid"] for r in bounces[:8]])
        add("missed_or_bounced_payments", "Missed or bounced payments", bounces[0].get("item") or "payments",
            [r["fid"] for r in bounces[:8]])

    dues = [r for r in facts.rows if DUE.search(r.get("field") or "") and parse_date(r.get("as_of") or r.get("value"))]
    soon = []
    for r in dues:
        d = parse_date(r.get("as_of") or r.get("value"))
        if d and 0 <= (d - today_d).days <= 7:
            soon.append(r)
    if soon:
        add("dues_next_7_days", "A due date in the next 7 days", soon[0].get("item") or "dues", [r["fid"] for r in soon[:6]])
        add("utility_due", "A bill due soon", soon[0].get("item") or "dues", [soon[0]["fid"]])

    fees = [r for r in facts.rows if FEE.search(_txt(r))]
    if fees:
        add("fees_and_charges", "Fee or charge rows", fees[0].get("item") or "fees", [r["fid"] for r in fees[:8]])
        add("low_balance_account_fees", "Balance-related fees to check", fees[0].get("item") or "fees", [fees[0]["fid"]])

    # --- protection, tax, identity ---
    cover = [r for r in facts.rows if COVER.search(_txt(r))]
    vehicles = [r for r in facts.rows if VEHICLE.search(_txt(r))]
    if not cover:
        add("protection_gap", "No cover evidence in the profile facts", "protection",
            [facts.rows[0]["fid"]] if facts.rows else [])
        add("no_term_cover", "No term-cover evidence", "protection", [facts.rows[0]["fid"]] if facts.rows else [])
        add("no_health_cover", "No health-cover evidence", "protection", [facts.rows[0]["fid"]] if facts.rows else [])
        add("protection_mix", "Protection mix: no cover rows found", "protection",
            [facts.rows[0]["fid"]] if facts.rows else [])
    else:
        add("policy_renewal_soon", "Cover rows to check for a renewal date", cover[0].get("item") or "protection",
            [r["fid"] for r in cover[:6]])
        if any(re.search(r"(?i)loan|disburs", _txt(r)) for r in cover):
            add("bundled_policy_at_disbursal", "Cover mentioned next to a loan", cover[0].get("item") or "protection",
                [cover[0]["fid"]])
            add("loan_linked_insurance", "Loan-linked insurance", cover[0].get("item") or "protection", [cover[0]["fid"]])
    if vehicles and not any(COVER.search(_txt(r)) for r in vehicles):
        add("vehicle_no_cover", "A vehicle with no cover row", vehicles[0].get("item") or "vehicle",
            [r["fid"] for r in vehicles[:6]])
        add("vehicle_challan_fastag", "Vehicle rows to check for challan or FASTag", vehicles[0].get("item") or "vehicle",
            [vehicles[0]["fid"]])

    kyc = [r for r in facts.rows if KYC.search(_txt(r))]
    if kyc:
        add("kyc_or_freeze", "KYC, freeze or dormant-account rows", kyc[0].get("item") or "identity",
            [r["fid"] for r in kyc[:6]])

    tax = [r for r in facts.rows if TAX.search(_txt(r))]
    if tax:
        add("tax_notice_or_compliance", "Tax or notice rows", tax[0].get("item") or "tax", [r["fid"] for r in tax[:6]])
        add("tax_regime", "Tax rows to check", tax[0].get("item") or "tax", [tax[0]["fid"]])
        add("housing_interest_certificates", "Housing-loan tax rows to check", tax[0].get("item") or "tax", [tax[0]["fid"]])
        add("missed_tax_deductions", "Deductions that may be unused", tax[0].get("item") or "tax", [tax[0]["fid"]])

    spend = [r for r in facts.rows if r["section"] == "spending"]
    if spend:
        add("spend_labels_too_thin", "Spending rows to check for unlabelled outflow", "spending",
            [r["fid"] for r in spend[:6]])
        add("subscription_stack", "Recurring spend rows", "spending", [r["fid"] for r in spend[:6]])
        add("recurring_spend_leak", "Recurring spend", "spending", [r["fid"] for r in spend[:6]])
        add("telecom_plan_cost", "Telecom or plan rows", "spending", [r["fid"] for r in spend[:4]])
        add("subscription_stepup", "A subscription amount that may have stepped up", "spending", [spend[0]["fid"]])
        add("recurring_bill_long_validity", "A recurring bill to check", "spending", [spend[0]["fid"]])
        add("rewards_expiry", "Rewards rows to check", "spending", [spend[0]["fid"]])
        add("paylater_not_free", "Pay-later rows to check", "spending", [spend[0]["fid"]])

    # card statement vs bureau
    cards = [(item, rows) for item, rows in _loans(facts) if CARD.search(item)]
    if len(cards) >= 2:
        add("card_statement_vs_bureau", "More than one card row: check statement vs bureau", cards[0][0],
            [cards[0][1][0]["fid"], cards[1][1][0]["fid"]])

    # loan in messages/letters not on bureau: letters section vs loans
    letters = [r for r in facts.rows if "letter" in (r.get("section") or "") or "letter" in (r.get("part") or "").lower()]
    if letters and not _loans(facts):
        add("loan_not_on_bureau", "Lender letters with no loan rows", letters[0].get("item") or "letters",
            [letters[0]["fid"]])

    deposits = [r for r in facts.rows if re.search(r"(?i)deposit|fixed deposit|\bfd\b", _txt(r))]
    if deposits and rates:
        add("deposit_vs_loan_same_body", "A deposit next to a loan", deposits[0].get("item") or "deposit",
            [deposits[0]["fid"], rates[-1][2]])

    # slow principal paydown from derived-like facts
    for item, rows in _loans(facts):
        s = _latest(_field(rows, re.compile(r"(?i)sanctioned|loan amount|high credit")))
        o = _latest(_field(rows, OUT_F))
        if s and o and _n(s) and _n(o) is not None and _n(s) > 0 and _n(o) / _n(s) > 0.9:
            add("slow_principal_paydown", "Most of the sanctioned amount is still owed", item, [s["fid"], o["fid"]])

    # foreclosure
    if any(re.search(r"(?i)floating|foreclos", _txt(r)) for r in facts.rows):
        r = next(r for r in facts.rows if re.search(r"(?i)floating|foreclos", _txt(r)))
        add("foreclosure_fee_floating", "A floating-rate or foreclosure row", r.get("item") or "loan", [r["fid"]])

    # epf
    epf = [r for r in facts.rows if re.search(r"(?i)\b(epf|pf|provident)\b", _txt(r))]
    if not epf and income:
        add("epf_gap", "Income rows with no PF contribution visible", "income", [income[0]["fid"]])

    # emi date mismatch: income date vs emi date
    if income and emis:
        add("emi_date_mismatch", "EMI dates vs income dates to check", "cash flow", [income[0]["fid"], emis[0]["fid"]])

    # unregulated
    if any(re.search(r"(?i)unregulated|unregistered", _txt(r)) for r in facts.rows):
        r = next(r for r in facts.rows if re.search(r"(?i)unregulated|unregistered", _txt(r)))
        add("unregulated_lender", "An unregulated-lender row", r.get("item") or "loan", [r["fid"]])

    # retirement
    age = [r for r in facts.rows if re.search(r"(?i)age|retire", _txt(r))]
    if age and emis:
        add("loan_past_retirement", "Loan end vs age or retirement rows", age[0].get("item") or "identity",
            [age[0]["fid"], emis[0]["fid"]])

    # aa consents
    aa = [r for r in facts.rows if re.search(r"(?i)account aggregator|\baa consent", _txt(r))]
    if aa:
        add("aa_consents", "Account-aggregator consent rows", aa[0].get("item") or "identity", [aa[0]["fid"]])

    # de-dupe by (hunch, entity)
    seen, out = set(), []
    for d in leads:
        key = (d["hunch_id"], d["entity"])
        if key in seen or not d.get("support"):
            continue
        seen.add(key)
        out.append(d)
    return out
