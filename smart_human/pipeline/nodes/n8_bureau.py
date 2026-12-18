"""N8 part 1: the credit report as structured facts (bureau adapter). The loan dossier (linking) is n8_loans.py.

Node: run(ctx) reads ctx.user_dir and writes under ctx.run_dir.
Reads  the newest <user_dir>/chat_api_*/ (credit_report.json, score_trend.json): an API dump or N1's BigQuery adapter
Writes <run_dir>/n8/bureau.json: report (bureau, as-of, score, summary as reported), accounts (every tradeline, as reported,
       plus counts from its payment history), recomputed totals with their formulas, score history; n8/n8_log.json
Rules: values are copied as reported; anything the report does not state is "no data" (never filled). Recomputed totals
carry their formula and inputs (principle: every number auditable); a recomputed total that disagrees with the reported one
is listed under disagreements. Card limit comes from creditLimit, never from sanctioned (baseline bug).
"""
import glob
import json
import os
import re
import time
from datetime import datetime

from smart_human.pipeline.context import NodeContext


def body(dump, name):
    p = os.path.join(dump, name + ".json")
    if not os.path.exists(p):
        return {}
    x = json.load(open(p))
    return x.get("body", x) if isinstance(x, dict) else {}


def iso(d):
    if not d:
        return None
    m = re.fullmatch(r"(\d{2})-(\d{2})-(\d{4})", str(d))
    return f"{m[3]}-{m[2]}-{m[1]}" if m else str(d)[:10]


def _accounts(cr, dump):
    """Every tradeline as reported, plus counts from its payment history."""
    accounts = []
    for bucket, accts in (cr.get("account") or {}).items():
        for a in accts or []:
            hist = []
            for part in (a.get("paymentHistory") or "").split("|"):
                m = re.fullmatch(r"([A-Za-z]{3}):(\d{4}),(\w+)/(\w+)", part.strip())
                if m:
                    hist.append(dict(month=datetime.strptime(m[1] + m[2], "%b%Y").strftime("%Y-%m"), dpd=m[3], asset=m[4]))
            dpds = [int(h["dpd"]) for h in hist if h["dpd"].isdigit()]
            nd = lambda v: "no data" if v in (None, "") else v
            accounts.append(dict(
                lender=a.get("accountName"), type=a.get("accountType"), last4=(a.get("accountNumber") or "")[-4:],
                status=nd(a.get("accountStatus")), ownership=nd(a.get("ownership")), opened=nd(iso(a.get("openDate"))),
                closed=nd(iso(a.get("closedDate"))), sanctioned=nd(a.get("sanctionedAmount")), credit_limit=nd(a.get("creditLimit")),
                outstanding=nd(a.get("currentBalance")), overdue=nd(a.get("overdueAmount")), emi=nd(a.get("installmentAmount")),
                interest_rate=nd(a.get("interestRate")), tenure=nd(a.get("repaymentTenure")),
                last_payment=nd(iso(a.get("lastPaymentDate"))), date_reported=nd(iso(a.get("dateReported"))),
                months_reported=len(hist), months_dpd_gt0=sum(1 for d in dpds if d > 0), max_dpd=max(dpds) if dpds else "no data",
                payment_history_rows=len(hist), dpd_history=hist, source=os.path.basename(dump), bucket=bucket))
    return accounts


def _app_data(user_dir):
    """App data (GoodScore's own tables): bill fetches and the subscription. Read as reported; latest successful bill per
    account, failures counted per account; subscription plan, amount and successful payments."""
    app = dict(bills=[], fetch_failures={}, subscription=None)
    tabs = sorted(glob.glob(os.path.join(user_dir, "bq_tabs_*")))
    if tabs:
        T = lambda n: (json.load(open(os.path.join(tabs[-1], n + ".json"))).get("rows") if os.path.exists(os.path.join(tabs[-1], n + ".json")) else [])
        bf = T("Bills_Fetched")
        ok_ = {}
        for r in bf:
            k = (r.get("Lender"), r.get("Account type"), r.get("Account (last 4)"))
            if str(r.get("Bill status")).upper() == "SUCCESS" and r.get("Bill amount (INR)") not in ("", None):
                if k not in ok_ or str(r.get("Fetched at (IST)")) > str(ok_[k].get("Fetched at (IST)")):
                    ok_[k] = r
            elif str(r.get("Bill status")).upper() == "FAILURE":
                app["fetch_failures"][" ".join(map(str, k))] = app["fetch_failures"].get(" ".join(map(str, k)), 0) + 1
        nd = lambda v: None if str(v)[:4] in ("9999", "0001", "") else v  # placeholder dates in the table mean "no date"
        app["bills"] = [dict(lender=k[0], type=k[1], account=k[2], amount=r.get("Bill amount (INR)"), due=nd(r.get("Due date")), bill_date=nd(r.get("Bill date")),
                             fetched=r.get("Fetched at (IST)")) for k, r in ok_.items()]
        sub = {r.get("Field"): r.get("Value") for r in T("Subscription")}
        pays = [r for r in T("Subscription_Payments") if str(r.get("Payment status")).upper() == "PAYMENT_SUCCESS"]
        if sub:
            amts = sorted({r.get("Amount (INR)") for r in pays if r.get("Amount (INR)") not in ("", None)})
            app["subscription"] = dict(product=sub.get("Product"), plan=sub.get("Plan"), status=sub.get("Status"),
                                       amount=amts[0] if len(amts) == 1 else amts, successful_payments=len(pays))
    return app


def run(ctx: NodeContext) -> None:
    """Entry point. ctx.user_dir / ctx.run_dir are relative to the working directory (the runner chdirs there)."""
    U, R = ctx.user_dir, ctx.run_dir
    O = os.path.join(R, "n8")
    os.makedirs(O, exist_ok=True)
    t0 = time.time()
    dump = sorted(glob.glob(os.path.join(U, "chat_api_*")))[-1]

    cr = body(dump, "credit_report").get("data") or {}
    summ = cr.get("summary") or {}
    asof = None
    if isinstance(cr.get("lastUpdatedAt"), dict):
        asof = datetime.fromtimestamp(cr["lastUpdatedAt"]["_seconds"]).astimezone().strftime("%Y-%m-%d %H:%M")
    accounts = _accounts(cr, dump)
    act = [a for a in accounts if str(a["status"]).lower() == "active"]
    num = lambda v: v if isinstance(v, (int, float)) else 0.0
    cards = [a for a in act if "card" in str(a["type"]).lower()]
    lim = sum(num(a["credit_limit"]) for a in cards)
    bal = sum(num(a["outstanding"]) for a in cards)
    opened = sorted(a["opened"] for a in accounts if a["opened"] != "no data")
    recomputed = dict(
        total_outstanding=dict(value=round(sum(num(a["outstanding"]) for a in act), 2), formula=" + ".join(str(num(a["outstanding"])) for a in act)),
        emi_total=dict(value=round(sum(num(a["emi"]) for a in act), 2), formula=" + ".join(str(num(a["emi"])) for a in act if num(a["emi"]))),
        card_utilisation=dict(value=round(100 * bal / lim, 1) if lim else None, formula=f"{bal} / {lim} x 100"),
        oldest_account_age_years=dict(value=round((datetime.strptime((asof or "")[:10] or datetime.now().strftime("%Y-%m-%d"), "%Y-%m-%d") - datetime.strptime(opened[0], "%Y-%m-%d")).days / 365.25, 1) if opened else None,
                                      formula=f"({(asof or '')[:10]} - {opened[0] if opened else None}) / 365.25"))
    reported = {k: v for k, v in summ.items()}
    disagree = []
    for k, rk in (("total_outstanding", "Total outstanding, active accounts (INR)"), ("emi_total", "Total monthly EMI, active loans (INR)"),
                  ("card_utilisation", "Credit card utilisation (%)")):
        try:
            rv = float(str(reported.get(rk)).replace(",", ""))
            if recomputed[k]["value"] is not None and abs(rv - recomputed[k]["value"]) > max(1, 0.01 * abs(rv)):
                disagree.append(dict(field=rk, reported=rv, recomputed=recomputed[k]["value"]))
        except (TypeError, ValueError):
            pass
    st = body(dump, "score_trend").get("data") or {}
    history = []
    for bureau, v in st.items():
        if isinstance(v, dict):
            for pt in v.get("score_history") or []:
                for d, sc in pt.items():
                    history.append(dict(bureau=bureau, at=d, score=sc))
    out = dict(node="N8", part="bureau", source=os.path.basename(dump), report=dict(bureau=cr.get("creditBureau"), as_of=asof,
               score=cr.get("score"), summary_as_reported=reported), accounts=accounts, active=len(act), recomputed=recomputed,
               disagreements=disagree, score_history=sorted(history, key=lambda h: h["at"]),
               enquiries=cr.get("enquiryAccounts") or [])
    app = _app_data(U)
    json.dump(app, open(os.path.join(O, "app_data.json"), "w"), indent=1, ensure_ascii=False)
    json.dump(out, open(os.path.join(O, "bureau.json"), "w"), indent=1, ensure_ascii=False)
    json.dump(dict(node="N8", part="bureau", secs=round(time.time() - t0, 2), accounts=len(accounts), active=len(act),
                   disagreements=len(disagree), score_points=len(history)), open(os.path.join(O, "n8_log.json"), "w"), indent=1)
    print(json.dumps(dict(accounts=len(accounts), active=len(act), recomputed={k: v["value"] for k, v in recomputed.items()},
                          disagreements=disagree, score_points=len(history))))
