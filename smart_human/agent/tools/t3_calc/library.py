"""The calculator library for v1 (T3 §5). Each function gets (ctx, v) with checked inputs and returns
{result, warnings?, timing_view?}. Rounding happens only in the result: ₹ to the rupee, rates to one decimal (rule 6).

From calc.py (not in this repo yet):
  spec_derived  formulas the T3 spec writes out (short_loan_cost, GST, per-28-days, share, days): built here, to be
                replaced by calc.py's versions when the file arrives;
  not_ported    the rest: registered, refuse with not_ported.
"""
import statistics
from collections import defaultdict
from datetime import date, timedelta

from smart_human.agent.tools.t3_calc.registry import Refuse, calculator, not_ported

C = dict(kind="cited")
F = dict(kind="filter")


def P(default=None, optional=False):
    d = dict(kind="param")
    if default is not None:
        d["default"] = default
    if optional:
        d["optional"] = True
    return d


def rupees(x):
    return int(round(x))


def rate1(x):
    return round(x, 1)


def D(s):
    return date.fromisoformat(str(s)[:10])


def month_end(ym):
    y, m = map(int, ym.split("-"))
    return (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))


def months_between(frm, to):
    y, m = map(int, frm.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= to:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


# ================================================================= new calculators (T3 §5 "To build")
@calculator("sum_evidence", dict(filter=dict(kind="filter", optional=True), values=dict(kind="list", item=dict(value="cited"), optional=True)),
            "sum of the amounts of every row the filter matches, or of the cited values", "a total, with every row used")
def sum_evidence(ctx, v):
    if v.get("filter") is None and not v.get("values"):
        raise Refuse("missing_input", "give a ledger filter or a list of cited values")
    if v.get("filter") is not None:
        rows = v["filter"]
        return dict(result=dict(total=rupees(sum(r["amount"] for r in rows)), rows=len(rows), unit="INR"))
    return dict(result=dict(total=rupees(sum(x["value"] for x in v["values"])), values=len(v["values"]), unit="INR"))


@calculator("fees_total", dict(filter=F, fee_kind=P()), "sum of rows whose payee type or payee contains the fee kind",
            "fees of a kind over a period")
def fees_total(ctx, v):
    k = str(v["fee_kind"]).lower()
    rows = [r for r in v["filter"] if k in str(r.get("payee_type") or "").lower() or k in str(r.get("counterparty") or "").lower()]
    return dict(result=dict(total=rupees(sum(r["amount"] for r in rows)), rows=len(rows), fee_kind=v["fee_kind"], unit="INR",
                            rows_used=[r["id"] for r in rows]))


@calculator("utilisation", dict(cards=dict(kind="list", item=dict(name="param", balance="cited", limit="cited"))),
            "balance ÷ limit per card; overall = sum of balances ÷ sum of limits", "card utilisation")
def utilisation(ctx, v):
    per, tb, tl = [], 0.0, 0.0
    for c in v["cards"]:
        if c["limit"] <= 0:
            raise Refuse("bad_input", f"{c['name']}: limit must be positive")
        per.append(dict(name=c["name"], share=round(c["balance"] / c["limit"], 4), percent=rate1(100 * c["balance"] / c["limit"])))
        tb, tl = tb + c["balance"], tl + c["limit"]
    return dict(result=dict(cards=per, overall_share=round(tb / tl, 4), overall_percent=rate1(100 * tb / tl), unit="share of limit"))


@calculator("cheapest_money_order", dict(debts=dict(kind="list", item=dict(name="param", yearly_rate="cited"))),
            "debts ordered by yearly rate, dearest first", "which debt to clear first (pay the dearest first)",
            ["rates are taken as given: simple rates from short_loan_cost, APRs from references"])
def cheapest_money_order(ctx, v):
    ds = sorted(v["debts"], key=lambda d: -d["yearly_rate"])
    show = lambda r: rate1(r * 100 if r < 1.5 else r)  # 0.42 -> 42%, 736 -> 736%
    return dict(result=dict(order=[f"{d['name']} ({show(d['yearly_rate'])}% a year)" for d in ds],
                            rates=[dict(name=d["name"], yearly_rate=d["yearly_rate"]) for d in ds]))


def _chance(events, frm, to, window):
    """Share of all days in [frm, to] that fall within `window` days after an event (excluding the event day)."""
    days = (to - frm).days + 1
    covered = set()
    for e in events:
        for k in range(1, window + 1):
            d = e + timedelta(days=k)
            if frm <= d <= to:
                covered.add(d)
    return len(covered) / days if days > 0 else 0.0


def timing_view(payouts, repayments, frm, to, window):
    if not payouts or not repayments:
        return None
    pd_ = [D(p) for p in payouts]
    within = sum(1 for r in repayments if any(0 < (D(r) - p).days <= window for p in pd_))
    share = within / len(repayments)
    chance = _chance(pd_, frm, to, window)
    above = share - chance >= 0.15
    return dict(window_days=window, share_within_window=round(share, 2), chance_level=round(chance, 2),
                note="above chance" if above else "not above chance: do not use timing as evidence")


@calculator("loan_flow", {"from": P(), "to": P(), "window_days": P(7), "payout_floor": P(1000)},
            "per month: sum of loan payouts in ÷ sum of loan repayments out", "how much of the loan repayments new loans paid for",
            ["payouts = ledger credits categorised as loan disbursals; repayments = debits to lenders",
             "timing view: share of repayments within window_days after a payout, next to the chance level (rule 4)"])
def loan_flow(ctx, v):
    frm, to = str(v["from"])[:7], str(v["to"])[:7]
    from smart_human.agent.tools.t3_calc.inputs import ledger_rows
    rows = ledger_rows(ctx, {"from": frm, "to": to, "is_lender": True})
    by = {m: dict(month=m, new_loans_in=0.0, repaid_out=0.0, rows_in=0, rows_out=0) for m in months_between(frm, to)}
    pays, reps = [], []
    for r in rows:
        m = by.setdefault(r["date"][:7], dict(month=r["date"][:7], new_loans_in=0.0, repaid_out=0.0, rows_in=0, rows_out=0))
        if r["direction"] == "credit" and r.get("is_payout"):
            m["new_loans_in"] += r["amount"]
            m["rows_in"] += 1
            pays.append(r["date"])
        elif r["direction"] == "debit":
            m["repaid_out"] += r["amount"]
            m["rows_out"] += 1
            reps.append(r["date"])
    tin, tout = sum(m["new_loans_in"] for m in by.values()), sum(m["repaid_out"] for m in by.values())
    warnings = []
    captured = any(m["new_loans_in"] >= float(v["payout_floor"]) for m in by.values())
    if not captured:
        warnings.append("loan payouts not captured in the ledger")
    months = [dict(m, new_loans_in=rupees(m["new_loans_in"]), repaid_out=rupees(m["repaid_out"])) for m in sorted(by.values(), key=lambda m: m["month"])]
    totals = dict(new_loans_in=rupees(tin), repaid_out=rupees(tout),
                  share_funded_by_new_loans=round(tin / tout, 2) if captured and tout > 0 else None)
    out = dict(result=dict(months=months, totals=totals, unit="INR"), warnings=warnings,
               rows_used=[r["id"] for r in rows])
    tv = timing_view(pays, reps, date.fromisoformat(frm + "-01"), month_end(to), int(v["window_days"])) if captured else None
    if tv:
        out["timing_view"] = tv
    return out


def _cycle(dates, tolerance):
    """dates (sorted) -> (proven, info). Monthly: one date per month, consecutive months, day-of-month spread <= tolerance."""
    by_month = {}
    for d in dates:
        by_month.setdefault(d[:7], d)
    ds = sorted(by_month.values())
    if len(ds) < 3:
        return False, dict(reason=f"fewer than 3 past dates ({len(ds)})", dates=ds)
    ms = [d[:7] for d in ds]
    if ms != months_between(ms[0], ms[-1]):
        return False, dict(reason="gaps between months", dates=ds)
    days = [int(d[8:10]) for d in ds]
    if max(days) - min(days) > tolerance:
        return False, dict(reason=f"day of month moves by more than {tolerance} days", dates=ds)
    last = D(ds[-1])
    ny, nm = (last.year + 1, 1) if last.month == 12 else (last.year, last.month + 1)
    nd = min(min(days), month_end(f"{ny:04d}-{nm:02d}").day)
    return True, dict(cycle="monthly", dates=ds, day_range=[min(days), max(days)], next_date=f"{ny:04d}-{nm:02d}-{nd:02d}")


@calculator("proven_cycle", dict(filter=F, tolerance_days=P(2)),
            "a monthly cycle is proven when >= 3 consecutive months each have a payment within tolerance_days of the same day",
            "whether one payment stream recurs on a fixed cycle, and the next date")
def proven_cycle(ctx, v):
    rows = v["filter"]
    ok, info = _cycle(sorted(r["date"] for r in rows), int(v["tolerance_days"]))
    amts = [r["amount"] for r in rows]
    res = dict(proven=ok, **info)
    if ok and amts:
        res["amount_median"] = rupees(statistics.median(amts))
    if not ok:
        res["status"] = "not_proven"
    return dict(result=res, warnings=[] if ok else ["not proven: say 'check the app' instead of a date"])


@calculator("cash_calendar", dict(month=P(), from_day=P(1), to_day=P(10), history_months=P(6)),
            "dues on proven cycles in the month, day by day, against the user's own median money in for those days",
            "the crunch in the first days of the month",
            ["dues: debit streams (one payee) with a proven monthly cycle before the month",
             "expected money in: the median, over the previous history_months, of credits in days from_day..to_day (loan payouts excluded)"])
def cash_calendar(ctx, v):
    from smart_human.agent.tools.t3_calc.inputs import ledger_rows
    month = str(v["month"])[:7]
    start = date.fromisoformat(month + "-01")
    before = (start - timedelta(days=1)).isoformat()
    rows = [r for r in ledger_rows(ctx, {"to": before})]
    streams = defaultdict(list)
    for r in rows:
        if r["direction"] == "debit" and r.get("counterparty"):
            streams[r["counterparty"]].append(r)
    days = defaultdict(lambda: dict(dues=0.0, items=[]))
    for cp, rs in sorted(streams.items()):
        ok, info = _cycle(sorted(r["date"] for r in rs), 2)
        if ok and info["next_date"][:7] == month:
            amt = sorted(rs, key=lambda r: r["date"])[-1]["amount"]
            dd = int(info["next_date"][8:10])
            days[dd]["dues"] += amt
            days[dd]["items"].append(f"{cp}, proven cycle (last {rupees(amt)})")
    fd, td, hm = int(v["from_day"]), int(v["to_day"]), int(v["history_months"])
    hist = []
    y, m = start.year, start.month
    for _ in range(hm):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        ym = f"{y:04d}-{m:02d}"
        hist.append(sum(r["amount"] for r in rows if r["direction"] == "credit" and not r.get("is_payout")
                        and r["date"][:7] == ym and fd <= int(r["date"][8:10]) <= td))
    expected = statistics.median(hist) if hist else 0.0
    dues = sum(d["dues"] for k, d in days.items() if fd <= k <= td)
    return dict(result=dict(days=[dict(day=k, dues=rupees(d["dues"]), items=d["items"]) for k, d in sorted(days.items())],
                            crunch=dict(from_day=fd, to_day=td, dues=rupees(dues), expected_in=rupees(expected),
                                        shortfall=rupees(max(0.0, dues - expected))), unit="INR"),
                warnings=[f"expected money in is the median of the user's own days {fd}–{td} over the last {hm} months"])


@calculator("balance_shortfall", dict(balance=C, debit=C), "shortfall = debit − balance when the balance is lower",
            "whether the balance covers the next debit")
def balance_shortfall(ctx, v):
    b, d = v["balance"], v["debit"]
    if d <= 0:
        raise Refuse("bad_input", "debit must be positive")
    return dict(result=dict(covers=b >= d, shortfall=rupees(max(0.0, d - b)), balance=round(b, 2), debit=round(d, 2), unit="INR"))


@calculator("unusual_months", dict(category=P(optional=True), floor=P(1000), min_history=P(3)),
            "per category: months ranked by ₹ spent above the user's own median month for that category",
            "which months stand out (a ranking, never a yes/no)",
            ["debits only", "a category needs min_history months with spending", "months less than `floor` above the median are left out"])
def unusual_months(ctx, v):
    from smart_human.agent.tools.t3_calc.inputs import ledger_rows
    by = defaultdict(lambda: defaultdict(float))
    for r in ledger_rows(ctx, {"direction": "debit"}):
        cat = r.get("payee_type") or "unknown"
        if v.get("category") and cat != v["category"]:
            continue
        by[cat][r["date"][:7]] += r["amount"]
    ranking, skipped = [], []
    for cat, ms in by.items():
        if len(ms) < int(v["min_history"]):
            skipped.append(cat)
            continue
        med = statistics.median(ms.values())
        for m, amt in ms.items():
            if amt - med >= float(v["floor"]):
                ranking.append(dict(category=cat, month=m, amount=rupees(amt), median=rupees(med), above_median=rupees(amt - med)))
    if not ranking and not any(len(ms) >= int(v["min_history"]) for ms in by.values()):
        raise Refuse("not_enough_history", f"no category has {v['min_history']} months of history")
    ranking.sort(key=lambda x: (-x["above_median"], x["category"], x["month"]))
    return dict(result=dict(ranking=ranking, unit="INR"), warnings=[f"categories with too little history: {sorted(skipped)}"] if skipped else [])


@calculator("money_at_stake", dict(items=dict(kind="list", item=dict(value="cited", period="param"))),
            "per year: one_time and year as given, month × 12", "a finding's money at stake per year",
            ["each value must cite a calc: result"])
def money_at_stake(ctx, v):
    mult = dict(one_time=1, year=1, month=12)
    tot = 0.0
    for it in v["items"]:
        if it["period"] not in mult:
            raise Refuse("bad_input", f"period is one of {', '.join(mult)}")
        tot += it["value"] * mult[it["period"]]
    return dict(result=dict(per_year=rupees(tot), unit="INR per year"))


# ================================================================= from calc.py: formulas written in the spec
@calculator("short_loan_cost", dict(net_received=C, total_repay=C, days=C), "(repay − received) ÷ received × 365 ÷ days",
            "the cost of one short loan, and its simple yearly rate", ["simple rate, not compounded"], status="spec_derived")
def short_loan_cost(ctx, v):
    r, t, d = v["net_received"], v["total_repay"], v["days"]
    if r <= 0 or d <= 0:
        raise Refuse("bad_input", "amount received and days must be positive")
    if t < r:
        raise Refuse("inconsistent_inputs", "the amount to repay is less than the amount received")
    cost = t - r
    return dict(result=dict(cost=rupees(cost), simple_yearly_rate=rate1(cost / r * 365 / d * 100),
                            unit="INR; rate in % per year (simple)"))


@calculator("days_between", dict(from_date=P(), to_date=P()), "to_date − from_date in days", "days between two dates", status="spec_derived")
def days_between(ctx, v):
    return dict(result=dict(days=(D(v["to_date"]) - D(v["from_date"])).days, unit="days"))


@calculator("age_at_send", dict(as_of=P()), "send_date − as_of in days (A6: age is computed at send time)", "how old a fact is when sent",
            status="spec_derived")
def age_at_send(ctx, v):
    send = ctx.run.send_date or ctx.run.data_cutoff
    return dict(result=dict(days=(D(send) - D(v["as_of"])).days, send_date=send, unit="days"))


@calculator("share", dict(part=C, whole=C), "part ÷ whole", "a share", status="spec_derived")
def share(ctx, v):
    if v["whole"] == 0:
        raise Refuse("bad_input", "whole is zero")
    return dict(result=dict(share=round(v["part"] / v["whole"], 4), percent=rate1(100 * v["part"] / v["whole"])))


@calculator("total_with_gst", dict(base=C, gst_percent=P(18)), "base × (1 + GST%)", "a price with GST", status="spec_derived")
def total_with_gst(ctx, v):
    return dict(result=dict(total=round(v["base"] * (1 + float(v["gst_percent"]) / 100), 2), unit="INR"))


@calculator("base_from_gst_inclusive", dict(total=C, gst_percent=P(18)), "total ÷ (1 + GST%)", "the price before GST",
            status="spec_derived")
def base_from_gst_inclusive(ctx, v):
    return dict(result=dict(base=round(v["total"] / (1 + float(v["gst_percent"]) / 100), 2), unit="INR"))


@calculator("plan_cost_per_28_days", dict(price=C, days=C), "price × 28 ÷ days", "a plan's cost per 28 days", status="spec_derived")
def plan_cost_per_28_days(ctx, v):
    if v["days"] <= 0:
        raise Refuse("bad_input", "days must be positive")
    return dict(result=dict(per_28_days=rupees(v["price"] * 28 / v["days"]), unit="INR per 28 days"))


# ================================================================= from calc.py (instinct-ai build/smart-human/agent/lib/calc.py)
# Ported 22 Dec 2026 with the same formulas. Differences: every number is cited; rates are yearly percents (9.35, not
# 0.0935: a value under 1.5 is read as a fraction, as cheapest_money_order does); results are rounded for messages.
CO = dict(kind="cited", optional=True)
RATE_NOTE = "rates are yearly percents (a value under 1.5 is read as a fraction)"


def frac(r):
    r = float(r)
    return r if r < 1.5 else r / 100


def _monthly_rate(principal, emi, n):
    if emi * n <= principal:
        return 0.0
    lo, hi = 1e-9, 1.0
    for _ in range(200):
        r = (lo + hi) / 2
        pv = emi * (1 - (1 + r) ** -n) / r
        lo, hi = (r, hi) if pv > principal else (lo, r)
    return r


def _positive(v, *names):
    for n in names:
        if v.get(n) is None or v[n] <= 0:
            raise Refuse("bad_input", f"{n} must be positive")


@calculator("monthly_rate_from_emi", dict(principal=C, emi=C, months=C), "solve principal = EMI × (1 − (1+r)^−n) ÷ r for r",
            "the rate an EMI really implies (true cost against the rate shown)",
            ["equal EMIs from the first month; no fees", "yearly nominal = monthly × 12; yearly effective = (1+r)^12 − 1"])
def monthly_rate_from_emi(ctx, v):
    _positive(v, "principal", "emi", "months")
    r = _monthly_rate(v["principal"], v["emi"], int(v["months"]))
    warn = ["EMIs add up to no more than the principal: no interest"] if r == 0 else []
    return dict(result=dict(monthly_rate=round(r * 100, 3), yearly_nominal=rate1(r * 1200), yearly_effective=rate1(((1 + r) ** 12 - 1) * 100),
                            unit="% a month; % a year"), warnings=warn)


@calculator("apr_from_cashflows", dict(net_received=C, emi=C, months=C), "effective yearly rate on the money actually received, (1+r)^12 − 1",
            "the true yearly cost when fees were taken from the payout", ["equal EMIs; fees already deducted from net_received"])
def apr_from_cashflows(ctx, v):
    _positive(v, "net_received", "emi", "months")
    r = _monthly_rate(v["net_received"], v["emi"], int(v["months"]))
    return dict(result=dict(yearly_effective=rate1(((1 + r) ** 12 - 1) * 100), monthly_rate=round(r * 100, 3), unit="% a year"))


def _step(balance, emi, r, months=None):
    n, b, interest = 0, float(balance), 0.0
    while b > 0.005 and n < (months or 600):
        i = b * r
        interest += i
        b = b + i - emi
        n += 1
    return n, b, interest


@calculator("remaining_emis", dict(balance=C, emi=C, yearly_rate=C), "step the balance month by month: balance + interest − EMI",
            "how many EMIs are left and the interest still to pay (for a loan's end date against retirement, or money freed on a date)",
            ["reducing balance, monthly rest", RATE_NOTE])
def remaining_emis(ctx, v):
    _positive(v, "balance", "emi")
    r = frac(v["yearly_rate"]) / 12
    if v["emi"] <= v["balance"] * r:
        raise Refuse("inconsistent_inputs", "the EMI does not cover the monthly interest: the balance never falls")
    n, b, interest = _step(v["balance"], v["emi"], r)
    return dict(result=dict(emis_left=n, interest_to_pay=rupees(interest), last_emi=rupees(v["emi"] + b), unit="months; INR"))


@calculator("payoff_amount", dict(principal_outstanding=C, yearly_rate=C, days_since_last_due=P(), fee=CO),
            "principal + principal × rate × days ÷ 365 + fee", "what closes a loan today, with accrued interest",
            ["simple interest since the last due date", RATE_NOTE])
def payoff_amount(ctx, v):
    _positive(v, "principal_outstanding")
    days = int(v["days_since_last_due"])
    accrued = v["principal_outstanding"] * frac(v["yearly_rate"]) * days / 365
    fee = v.get("fee") or 0.0
    return dict(result=dict(payoff=rupees(v["principal_outstanding"] + accrued + fee), accrued_interest=rupees(accrued), fee=rupees(fee), unit="INR"))


@calculator("interest_saved_by_prepaying", dict(amount=C, running_yearly_rate=C, months_early=P()),
            "amount × ((1 + yearly rate ÷ 12)^months − 1)", "interest avoided by paying an amount sooner",
            ["the rate still running on the loan, not an APR that includes fees already paid", RATE_NOTE])
def interest_saved_by_prepaying(ctx, v):
    _positive(v, "amount")
    m = int(v["months_early"])
    if m <= 0:
        raise Refuse("bad_input", "months_early must be positive")
    saved = v["amount"] * ((1 + frac(v["running_yearly_rate"]) / 12) ** m - 1)
    return dict(result=dict(interest_saved=rupees(saved), unit="INR"))


@calculator("rate_cut_saving", dict(balance=C, emi=C, rate_now=C, rate_new=C, months=P(12)),
            "interest over the next months at the current rate − at the new rate, same EMI, balance stepped monthly",
            "what a lower rate on the same loan saves (repricing, a same-lender rate gap, a balance transfer before fees)",
            ["same EMI kept (the tenure shortens)", "fees for repricing or transfer not included: subtract them separately", RATE_NOTE])
def rate_cut_saving(ctx, v):
    _positive(v, "balance", "emi")
    m = int(v["months"])
    now, new = frac(v["rate_now"]), frac(v["rate_new"])
    if new >= now:
        raise Refuse("inconsistent_inputs", "rate_new must be lower than rate_now")
    _, _, i_now = _step(v["balance"], v["emi"], now / 12, m)
    _, _, i_new = _step(v["balance"], v["emi"], new / 12, m)
    _, _, life_now = _step(v["balance"], v["emi"], now / 12)
    _, _, life_new = _step(v["balance"], v["emi"], new / 12)
    return dict(result=dict(saving_in_period=rupees(i_now - i_new), months=m, saving_over_loan=rupees(life_now - life_new), unit="INR"))


@calculator("yearly_from_window", dict(total=C, months_in_window=C), "total ÷ months in the window × 12",
            "a yearly figure from a total seen over some months (never a multi-month total × 12)",
            ["assumes the months seen are typical; say so in the claim"])
def yearly_from_window(ctx, v):
    _positive(v, "total", "months_in_window")
    per_month = v["total"] / v["months_in_window"]
    return dict(result=dict(per_month=rupees(per_month), per_year=rupees(per_month * 12), unit="INR"))


@calculator("collateral_after_margin_call", dict(loan_outstanding=C, max_ltv=C), "margin call ⇒ collateral value < loan ÷ max LTV",
            "the collateral value a margin call implies", ["max_ltv as a percent (75) or a fraction (0.75)"])
def collateral_after_margin_call(ctx, v):
    _positive(v, "loan_outstanding", "max_ltv")
    return dict(result=dict(collateral_below=rupees(v["loan_outstanding"] / frac(v["max_ltv"])), unit="INR",
                            direction="the collateral is now worth less than this"))


@calculator("yearly_saving_switching", dict(price_now=C, days_now=C, price_new=C, days_new=C), "price × 365 ÷ validity, now − new",
            "the yearly saving from switching plans (positive saves money)")
def yearly_saving_switching(ctx, v):
    _positive(v, "days_now", "days_new")
    a, b = v["price_now"] * 365 / v["days_now"], v["price_new"] * 365 / v["days_new"]
    return dict(result=dict(saving_per_year=rupees(a - b), yearly_now=rupees(a), yearly_new=rupees(b), unit="INR a year"))


@calculator("savings_gap", dict(target=C, months=P(), monthly_saving=C, already_saved=CO), "target − (saved + monthly × months)",
            "whether a monthly saving reaches a target in time, and the monthly amount needed")
def savings_gap(ctx, v):
    m = int(v["months"])
    if m <= 0:
        raise Refuse("bad_input", "months must be positive")
    saved = v.get("already_saved") or 0.0
    reach = saved + v["monthly_saving"] * m
    return dict(result=dict(gap=rupees(v["target"] - reach), reaches=reach >= v["target"],
                            monthly_needed=rupees(max(0.0, (v["target"] - saved) / m)), unit="INR"))


@calculator("sweep_fd_gain", dict(avg_balance_above_threshold=C, fd_rate=C, savings_rate=C, months=P(12)),
            "average balance above the threshold × (FD rate − savings rate) × months ÷ 12", "the extra interest from an auto-sweep FD",
            ["only the AVERAGE balance above the sweep threshold earns the FD rate", RATE_NOTE])
def sweep_fd_gain(ctx, v):
    g = v["avg_balance_above_threshold"] * (frac(v["fd_rate"]) - frac(v["savings_rate"])) * int(v["months"]) / 12
    return dict(result=dict(gain=rupees(g), unit="INR"))
