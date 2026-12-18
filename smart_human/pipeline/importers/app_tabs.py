"""Importer: BigQuery tabs (from the user's sheet, imported by importers/sheet.py) -> a chat-API-shaped dump
folder that later nodes pick up like any chat_api_* folder.

convert_tabs(<bq_tabs_dir>, <out_dir>)      (out_dir should be named chat_api_bq_<as-of date>); called by N1.

DERIVED, NOT FETCHED. Every file carries "_derived_from": "bq_tabs". Only fields that map one-to-one from a tab column
are filled; anything the tabs do not have is left out (never invented). Gaps are listed in _adapter_report.json.
Mapping:
  Credit_Accounts + Credit_Payment_History -> credit_report.data.account.bq[]   (accountNumber = masked last 4 as given)
  Credit_Summary                            -> credit_report.data.score / creditBureau / summary
  Credit_Enquiries                          -> credit_report.data.enquiryAccounts (placeholder row = none)
  Score_History                             -> score_trend.data[<bureau>].score_history
  Bills_Fetched                             -> bills.data[]
  Bill_Payments                             -> transactions.data[]
  Subscription (+ Subscription_Payments)    -> subscription.data
"""
import json, os
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
s = lambda v: ("" if v is None else str(v)).strip()


def num(v):
    try:
        return float(s(v).replace(",", ""))
    except ValueError:
        return None


def d10(v):  # 'yyyy-mm-dd...' or 'dd-mm-yyyy' -> dd-mm-yyyy (the shape the chat API uses); else None
    v = s(v)
    if len(v) >= 10 and v[4] == "-" and v[7] == "-":
        return f"{v[8:10]}-{v[5:7]}-{v[0:4]}"
    if len(v) == 10 and v[2] == "-" and v[5] == "-":
        return v
    return None


def ist_dt(v):
    try:
        return datetime.strptime(s(v)[:16], "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    except ValueError:
        return None


class _Dump:
    """The source tabs folder and the output folder of one conversion."""

    def __init__(self, src, out):
        self.src, self.out = src, out

    def tab(self, n):
        src = self.src
        return (json.load(open(os.path.join(src, n + ".json"))) if os.path.exists(os.path.join(src, n + ".json")) else {"rows": []})["rows"]

    def put(self, name, body, as_of=None):
        src, out = self.src, self.out
        body["_derived_from"] = "bq_tabs"
        json.dump(dict(ok=True, http=200, derived_from="bq_tabs", source_dir=os.path.basename(os.path.normpath(src)),
                       as_of=as_of.isoformat() if as_of else None, body=body),
                  open(os.path.join(out, name + ".json"), "w"), ensure_ascii=False, indent=1)


def convert_tabs(src, out):
    """Writes the chat-API-shaped files and _adapter_report.json into out. Returns the one-line summary (JSON)."""
    os.makedirs(out, exist_ok=True)
    dump = _Dump(src, out)
    tab, put = dump.tab, dump.put
    gaps = []

    # ---- credit report
    summ = {r.get("Field"): r.get("Value") for r in tab("Credit_Summary")}
    ph = {}
    for r in tab("Credit_Payment_History"):
        m = s(r.get("Month"))
        if len(m) != 7:
            continue
        dpd = num(r.get("DPD"))
        code = f"{int(dpd):03d}" if dpd is not None else (s(r.get("DPD")) or "XXX")
        ph.setdefault(s(r.get("Account (last 4)")), []).append((m, code, s(r.get("Asset class")) or "XXX"))
    acc_rows = tab("Credit_Accounts")
    dup_last4 = {k for k in ph if sum(1 for a in acc_rows if s(a.get("Account (last 4)")) == k) > 1}
    if dup_last4:
        gaps.append(f"payment history keyed by last 4 is ambiguous for {len(dup_last4)} account(s); history attached to each")
    accts = []
    for a in acc_rows:
        l4 = s(a.get("Account (last 4)"))
        hist = sorted(ph.get(l4, []), reverse=True)
        accts.append({k: v for k, v in dict(
            accountNumber=l4, accountName=s(a.get("Lender")), accountType=s(a.get("Account type")),
            accountStatus=s(a.get("Status")), ownership=s(a.get("Ownership")),
            sanctionedAmount=num(a.get("Sanctioned / disbursed (INR)")), creditLimit=num(a.get("Credit limit (INR)")),
            currentBalance=num(a.get("Current balance (INR)")), overdueAmount=num(a.get("Overdue (INR)")),
            installmentAmount=num(a.get("EMI (INR)")), repaymentTenure=num(a.get("Tenure (months)")),
            interestRate=num(a.get("Interest rate (%)")), writtenOffAmount=num(a.get("Written off (INR)")),
            openDate=d10(a.get("Opened on")), closedDate=d10(a.get("Closed on")),
            lastPaymentDate=d10(a.get("Last payment date")), dateReported=d10(a.get("Date reported")),
            paymentHistory="|".join(f"{datetime.strptime(m, '%Y-%m').strftime('%b')}:{m[:4]},{c}/{ac}" for m, c, ac in hist),
        ).items() if v not in (None, "")})
    gaps.append("not in tabs: disbursedDate, visibleName, appName, phoneNumbers, disputeData")
    enq = [r for r in tab("Credit_Enquiries") if d10(r.get("Enquiry date"))]
    fetched = ist_dt(summ.get("Report fetched at (IST)"))
    put("credit_report", dict(data=dict(
        lastUpdatedAt=dict(_seconds=int(fetched.timestamp())) if fetched else None,
        score=num(summ.get("Credit score")), creditBureau=s(summ.get("Credit bureau")),
        summary={k: v for k, v in summ.items() if k not in ("User ID",)},
        account=dict(bq=accts),
        enquiryAccounts=[dict(enquiryDate=d10(r.get("Enquiry date")), accountName=s(r.get("Lender / member")),
                              enquiryPurpose=s(r.get("Purpose")), amount=num(r.get("Amount (INR)"))) for r in enq])), fetched)

    # ---- score trend
    bureau = s(summ.get("Credit bureau")) or "unknown"
    pts = [{s(r.get("Report fetched at (IST)"))[:16]: num(r.get("Credit score"))} for r in tab("Score_History")
           if num(r.get("Credit score")) is not None]
    sh = [ist_dt(r.get("Report fetched at (IST)")) for r in tab("Score_History")]
    put("score_trend", dict(data={bureau: dict(score_history=pts)}), max((x for x in sh if x), default=None))

    # ---- bills (prefetch)
    bills = []
    for b in tab("Bills_Fetched"):
        bills.append({k: v for k, v in dict(
            requestTimeStamp=d10(b.get("Fetched at (IST)")), accountNumberToShow=s(b.get("Account (last 4)")),
            simplifiedAccountType=s(b.get("Account type")), lender=s(b.get("Lender")), billerName=s(b.get("Biller partner")),
            billStatus=s(b.get("Bill status")), amount=num(b.get("Bill amount (INR)")), billDate=d10(b.get("Bill date")),
            dueDate=d10(b.get("Due date")), sanctionedAmount=num(b.get("Sanctioned (INR)")),
            emiOverdueAmount=num(b.get("EMI overdue amount (INR)")), errorCode=s(b.get("Error code")),
            errorReason=s(b.get("Error reason"))).items() if v not in (None, "")})
    gaps.append("bills: no billerId, accountHolderName, customerPhoneNumber, additionalParams, autopay flags")
    put("bills", dict(data=bills), max((x for x in (ist_dt(b.get("Fetched at (IST)")) for b in tab("Bills_Fetched")) if x), default=None))

    # ---- app bill payments
    tx = []
    for t in tab("Bill_Payments"):
        dt = ist_dt(t.get("Paid at (IST)"))
        tx.append({k: v for k, v in dict(
            transactionDatetime=dict(_seconds=int(dt.timestamp())) if dt else None,
            amount=num(t.get("Paid amount (INR)")) if num(t.get("Paid amount (INR)")) is not None else num(t.get("Bill amount (INR)")),
            billAmount=num(t.get("Bill amount (INR)")), discountAmount=num(t.get("Discount (INR)")),
            transactionStatus=s(t.get("Payment status")), billerId=s(t.get("Biller ID")), account=s(t.get("Account (last 4)")),
            gateway=s(t.get("Gateway")), method=s(t.get("Method")), errorReason=s(t.get("Error reason"))).items()
            if v not in (None, "")})
    gaps.append("transactions: no billerName or category")
    put("transactions", dict(data=tx), max((x for x in (ist_dt(t.get("Paid at (IST)")) for t in tab("Bill_Payments")) if x), default=None))

    # ---- subscription
    sub = {r.get("Field"): r.get("Value") for r in tab("Subscription")}
    if sub:
        st = ist_dt(sub.get("Subscribed on (IST)"))
        put("subscription", dict(data=dict(
            {k: v for k, v in sub.items()}, subscriptionStartDate=st.isoformat() if st else None,
            subscriptionStatus=s(sub.get("Status")) or None,
            payments=[{k: v for k, v in p.items() if k != "sheet_row" and s(v)} for p in tab("Subscription_Payments")])), ist_dt(sub.get("Last debit (IST)")))

    json.dump(dict(derived_from="bq_tabs", source=src, files=sorted(f for f in os.listdir(out) if f.endswith(".json")),
                   accounts=len(accts), history_rows=sum(len(v) for v in ph.values()), score_points=len(pts),
                   bills=len(bills), transactions=len(tx), enquiries=len(enq), gaps=gaps),
              open(os.path.join(out, "_adapter_report.json"), "w"), indent=1)
    return json.dumps(dict(accounts=len(accts), score_points=len(pts), bills=len(bills), transactions=len(tx), gaps=len(gaps)))
