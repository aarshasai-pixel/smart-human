"""N9 Build profile: one dated profile (contract v1.1) from the node outputs, every figure in the fact envelope.

Usage: python3 -I n9_build_profile.py <user_dir> <run_dir> [--as-of YYYY-MM-DD]
Reads only node outputs: n1 import report (via user_dir), n3 identity summary, n4 labels/coverage, n5 ledger/accounts/unexplained,
n6 documents/doc_facts, n7 categorised ledger, n8 bureau/loans.
Writes <run_dir>/n9/profile_v1.1.json, n9/audit.json, n9/n9_log.json

Envelope per figure: {value, unit, as_of, period, source, evidence, trust, how, note}. Trust is the weakest input's grade.
Decisions (part 1, N9, 24 Nov): one builder; cash flow per month shows read in, read out and unexplained separately (never
split across months by guess: an unexplained interval is dated by its closing balance and marked as spanning when it does);
income by source type, and when no salary is found an estimated range graded unconfirmed with a question; ratios come
from calculators with their formula; the user's own answers would come from memory (none yet); the audit's five checks.
Holder cash flow = accounts N3 assigned to SELF; other people's accounts (H1..) are kept out and reported apart.
"""
import collections, json, os, re, statistics, sys
from datetime import datetime

U, R = sys.argv[1], sys.argv[2]
ASOF = sys.argv[sys.argv.index("--as-of") + 1] if "--as-of" in sys.argv else datetime.now().strftime("%Y-%m-%d")
O = os.path.join(R, "n9")
os.makedirs(O, exist_ok=True)
J = lambda *p: json.load(open(os.path.join(*p))) if os.path.exists(os.path.join(*p)) else {}
JL = lambda *p: [json.loads(l) for l in open(os.path.join(*p))] if os.path.exists(os.path.join(*p)) else []
idn = J(R, "n3", "identity_summary.json")
cat = JL(R, "n7", "ledger_categorised.jsonl")
led = JL(R, "n5", "ledger.jsonl")
accts = J(R, "n5", "accounts.json")
lab = JL(R, "n4", "labelled_messages.jsonl")
TXT = {m["msg_id"]: m.get("text") or "" for m in JL(R, "n3", "messages.jsonl")}
bureau = J(R, "n8", "bureau.json")
loans = J(R, "n8", "loans.json")
docs = J(R, "n6", "doc_facts.json")
stmt = JL(R, "n6", "statement_txns.jsonl")
n4cov = J(R, "n4", "coverage.json")
n7cov = J(R, "n7", "coverage.json")
events = JL(R, "n5", "events.jsonl")
TRUST = ["proven", "balance-verified", "statement", "corroborated", "single", "inferred", "unreviewed", "unconfirmed", "conflict"]


def env(value, unit=None, period=None, source=None, evidence=None, trust="single", how=None, note=None, as_of=ASOF):
    return dict(value=value, unit=unit, as_of=as_of, period=period, source=source, evidence=evidence, trust=trust, how=how, note=note)


def weakest(grades):
    g = [x for x in grades if x]
    return max(g, key=lambda x: TRUST.index(x) if x in TRUST else 99) if g else "single"


own = {k.split("|")[1] for k, v in accts.items() if v.get("owner") == "SELF" and "bank_account" in v.get("types", {})}
rows = [r for r in cat if r.get("account") in own]
own_cards = {c for l in loans.get("loans", []) if l.get("card_number_last4") for c in [l["card_number_last4"]] + (l.get("card_numbers_before") or [])}
card_rows = [r for r in cat if r.get("role") != "self" and r.get("account") in own_cards and r["direction"] == "debit"]
# merchant receipts of the holder's payments whose bank SMS is missing (N5 receipt_only, no account placed): spending, not cash flow
_rcpt = {x["row_id"] for x in led if x.get("role") == "receipt_only" and not x.get("account")}
card_rows += [r for r in cat if r.get("row_id") in _rcpt]
unexpl = [u for u in led if u.get("kind") == "unexplained" and u.get("account") in own]
months = sorted({r["ts"][:7] for r in rows})


def bucket(r):
    c, n, d = r["category"], r["nature"], r["direction"]
    if d == "credit":
        if n == "income":
            return "in: income"
        if r["role"] in ("payer not stated",) or c == "unknown":
            return "in: unknown counterparty"
        if c in ("transfers from people (unknown purpose)",):
            return "in: unknown counterparty"
        return "in: transfer/cash"
    if r["group"] == "Debt" and c != "credit card bill payment":
        return "out: loan repayment"
    if c in ("transfers to people (unknown purpose)", "merchant payment (unknown what)"):
        return "out: people/unknown-merchant"
    if n == "transfer" or c == "credit card bill payment":
        return "out: transfer/cash"
    if n == "saving":
        return "out: saving"  # SIP, RD, FD, chit: money kept, not spent
    if c == "unknown":
        return "out: unknown counterparty"
    return "out: spending"


cash = {}
for m in months:
    rs = [r for r in rows if r["ts"][:7] == m and not (r["category"] == "own accounts" and r["role"] == "self" and r.get("grade") == "inferred")]
    rs = [r for r in rs if r["category"] != "own accounts"]  # transfers between own accounts net to zero
    us = [u for u in unexpl if u["to_ts"][:7] == m]
    # every bucket is stated each month, zero included: "no money of this kind" is a fact, not a gap
    b = collections.Counter({k: 0.0 for k in ("in: income", "in: transfer/cash", "in: unknown counterparty", "out: loan repayment",
                                              "out: people/unknown-merchant", "out: spending", "out: transfer/cash", "out: unknown counterparty")})
    for r in rs:
        b[bucket(r)] += r["amount"]
    span = sum(1 for u in us if u["from_ts"][:7] != m)
    cash[m] = dict(
        partial=env(m in (months[0], months[-1]), note="first or last month of data" if m in (months[0], months[-1]) else None),
        money_in_read=env(round(sum(r["amount"] for r in rs if r["direction"] == "credit"), 2), "INR", m, "N5 ledger + N7", trust=weakest(r.get("grade") for r in rs)),
        money_out_read=env(round(sum(r["amount"] for r in rs if r["direction"] == "debit"), 2), "INR", m, "N5 ledger + N7", trust=weakest(r.get("grade") for r in rs)),
        unexplained_in=env(round(sum(u["amount"] for u in us if u["amount"] > 0), 2), "INR", m, "N5 reconciliation", [u["row_id"] for u in us if u["amount"] > 0], "unreviewed",
                           how="dated by the closing balance of each interval", note=f"{span} interval(s) start in the previous month" if span else None),
        unexplained_out=env(round(sum(u["amount"] for u in us if u["amount"] < 0), 2), "INR", m, "N5 reconciliation", [u["row_id"] for u in us if u["amount"] < 0], "unreviewed"),
        buckets={k: env(round(v, 2), "INR", m, "N7 categories") for k, v in sorted(b.items())})

# own-account transfers left out of the combined cash flow (both legs on holder accounts; one may be inferred)
own_transfers = [dict(row=r["row_id"], ts=r["ts"][:10], amount=r["amount"], account=r["account"], direction=r["direction"], grade=r.get("grade"))
                 for r in rows if r["category"] == "own accounts" and r["direction"] == "debit"]
tin = sum(r["amount"] for r in rows if r["direction"] == "credit" and r["category"] != "own accounts")
tout = sum(r["amount"] for r in rows if r["direction"] == "debit" and r["category"] != "own accounts")
shares = dict(
    unknown_in=env(round(100 * sum(r["amount"] for r in rows if r["direction"] == "credit" and r["category"] != "own accounts" and bucket(r) == "in: unknown counterparty") / tin, 1) if tin else None,
                   "%", how="unknown-counterparty money in / all money in x 100"),
    unknown_or_person_out=env(round(100 * sum(r["amount"] for r in rows if r["direction"] == "debit" and r["category"] != "own accounts"
                                              and bucket(r) in ("out: unknown counterparty", "out: people/unknown-merchant")) / tout, 1) if tout else None,
                              "%", how="(unknown + people + unknown-merchant) out / all out x 100"))
# statements: closing balance per account at the statement's end; money in/out for accounts that are not the holder's
stmt_bal, stmt_other = [], []
_docs = {d["doc_id"]: d for d in (J(R, "n6", "documents.json") or [])}
_g = collections.defaultdict(list)
for t in stmt:
    _g[(t["doc_id"], t.get("account_last4"))].append(t)
for (did, a4), ts in _g.items():
    per = (_docs.get(did) or {}).get("period")
    end = None
    if per:
        for f_ in ("%d %b %Y", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                end = datetime.strptime(per[1].title(), f_).strftime("%Y-%m-%d")
                break
            except ValueError:
                pass
    end = end or ts[-1].get("date_iso")
    owner = next((v.get("owner") for k, v in accts.items() if k.endswith("|" + str(a4))), "unknown")
    stmt_bal.append(dict(doc=did, account=a4, owner=owner, date=end, balance=ts[-1]["balance"]))
    if owner != "SELF":
        stmt_other.append(dict(doc=did, account=a4, owner=owner, money_in=round(sum(x["amount"] for x in ts if x["direction"] == "credit"), 2),
                               money_out=round(sum(x["amount"] for x in ts if x["direction"] == "debit"), 2), first=ts[0].get("date_iso"), last=ts[-1].get("date_iso")))

# ---------- income
sal = [r for r in rows if r["category"] == "salary" and r["direction"] == "credit"]
sal_stmt = []
for t in stmt:
    if t.get("account_last4") in own and t.get("direction") == "credit" and re.search(r"salary", t["narration"], re.I):
        sal_stmt.append(t)
def salary_month(label, credited_ym):
    """The month a salary is FOR: the month named in the narration ('Salary of Mar' credited 1 Apr is March's salary);
    without a month name, the month it was credited. A named month later than the credit month is last year's."""
    m_ = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b(?:\s*'?(\d{2,4}))?", str(label or ""), re.I)
    if not m_:
        return credited_ym
    mo = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(m_.group(1).lower()) + 1
    y = int(credited_ym[:4]) if not m_.group(2) else int(("20" + m_.group(2))[-4:])
    if not m_.group(2) and mo > int(credited_ym[5:7]):
        y -= 1
    return f"{y}-{mo:02d}"


salaries = [dict(month=salary_month(r.get("counterparty"), r["ts"][:7]), credited=r["ts"][:10], amount=r["amount"], source="SMS", evidence=r["row_id"],
                 label=r.get("counterparty")) for r in sal]
seen_amt = {(s["month"], s["amount"]) for s in salaries}  # same month and amount: the SMS and the statement line are one salary
def ym(d):
    for fmt in ("%d-%m-%Y", "%d-%b-%Y", "%d-%m-%y", "%d/%m/%Y"):
        try:
            return datetime.strptime(d, fmt).strftime("%Y-%m")
        except ValueError:
            pass
    return d


seen_st = set()
# the SMS salary and its statement line are one credit when the amount matches and the credit dates are within a day (the salary
# month of the SMS is the month it is FOR, the statement key below is the month credited: comparing those two would miss)
sms_cred = [(datetime.strptime(s_["credited"], "%Y-%m-%d"), s_["amount"]) for s_ in salaries if s_.get("credited")]
for t in sal_stmt:  # the same salary can appear in two overlapping statements: once per (month, amount)
    k = (t["date_iso"][:7] if t.get("date_iso") else ym(t["date"]), t["amount"])
    td_ = datetime.strptime(t["date_iso"], "%Y-%m-%d") if t.get("date_iso") else None
    if k in seen_amt or k in seen_st or (td_ and any(abs((td_ - d_).days) <= 1 and abs(a_ - t["amount"]) < 1 for d_, a_ in sms_cred)):
        continue
    seen_st.add(k)
    salaries.append(dict(month=salary_month(re.search(r"salary[^/]*", t["narration"], re.I).group(0), k[0]), credited=t.get("date_iso"),
                         amount=t["amount"], source="statement", evidence=f"{t['doc_id']} line {t['line']}",
                         label=re.search(r"salary[^/]*", t["narration"], re.I).group(0)))
salaries.sort(key=lambda s: s["month"])
amts = [s["amount"] for s in salaries]
unknown_in = round(sum(r["amount"] for r in rows if r["direction"] == "credit" and bucket(r) == "in: unknown counterparty"), 2)
rec = collections.defaultdict(list)  # recurring same-amount credits from unnamed payers
for r in rows:
    if r["direction"] == "credit" and bucket(r) == "in: unknown counterparty" and r["amount"] >= 1000:
        rec[r["amount"]].append(r["ts"][:10])
recurring = {a: d for a, d in rec.items() if len({x[:7] for x in d}) >= 3}
# salary signals that carry no amount: a third party saying the salary was paid ('... salary paid in APR 26'); the month is
# then "paid (amount unknown)", never estimated from a balance gap
MON3 = {m_: i for i, m_ in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
paid_signal = {}
for m_ in lab:
    if m_.get("kind") == "sms":
        for g_ in re.finditer(r"salary\s+(?:paid|credited|disbursed)\s+(?:in|for)\s+([A-Za-z]{3})[a-z]*[\s'-]*(\d{2,4})", TXT.get(m_["msg_id"], ""), re.I):
            mo = MON3.get(g_.group(1).upper())
            if mo:
                paid_signal.setdefault(f"20{g_.group(2)[-2:]}-{mo:02d}", m_["msg_id"])
last_ts = max((r["ts"] for r in rows), default=None)
salary_months = {}
for m in months:
    if any(s_["month"] == m for s_ in salaries):
        continue
    salary_months[m] = env("paid (amount unknown)", source="third-party message", evidence=paid_signal[m], trust="single",
                           how="a message from another party says the salary was paid this month") if m in paid_signal else \
        env(f"no data by {last_ts[:16].replace('T', ' ')}" if last_ts else "no data", how="no salary credit, payslip or salary-paid message for this month")
# counter-evidence: unexplained inflows at least as large as the smallest salary seen (a gap that size is not proof of a salary)
big_gaps = [dict(account=u["account"], to=u["to_ts"][:10], amount=u["amount"], evidence=u.get("evidence")) for u in unexpl
            if amts and u["amount"] >= min(amts)]
other_acct_credits = collections.defaultdict(lambda: collections.defaultdict(float))
for r in cat:
    if r["direction"] == "credit" and r.get("account") not in own and r.get("owner") not in ("SELF",) and r["category"] in ("pension", "government benefits (DBT, PM-Kisan, LPG subsidy, scholarships)"):
        other_acct_credits[r.get("account")][r["category"]] += r["amount"]
income = dict(
    salary_months_without_credit=salary_months,
    unexplained_inflows_salary_size=big_gaps,
    credits_to_other_accounts={a_: {k: round(v, 2) for k, v in d_.items()} for a_, d_ in other_acct_credits.items()},
    pf_advances=[dict(row=r["row_id"], ts=r["ts"][:10], amount=r["amount"]) for r in rows if r["category"] == "PF advance or withdrawal received"],
    reference_only_postings=round(sum(r["amount"] for r in rows if r["direction"] == "credit" and r.get("role") == "bank posting"), 2),
    salary_credits=salaries,
    salary_found=env(bool(salaries), source="N7 (narration) + N6 (statement)", trust="balance-verified" if salaries else "single"),
    salary_range=env([min(amts), max(amts)] if amts else None, "INR", how="min and max of salary credits"),
    salary_median=env(statistics.median(amts) if amts else None, "INR", how="median of salary credits", trust="balance-verified" if amts else "unconfirmed"),
    months_without_salary=env([m for m in months if not any(s["month"] == m for s in salaries) and m not in (months[0],)], how="months in the SMS window with no salary credit"),
    pension_other_accounts=env(round(sum(r["amount"] for r in cat if r["category"] == "pension" and r.get("account") not in own), 2), "INR",
                               note="credited to an account that is not the holder's (N3): not holder income"),
    unknown_payer_credits=env(unknown_in, "INR", how="credits whose message names no payer or only a person", trust="single"),
    recurring_unnamed_credits=env({str(a): d for a, d in recurring.items()}, how="same amount from an unnamed payer in 3+ months"),
    estimate=env(f"{min(amts):.0f} to {max(amts):.0f} salary (net) only" if amts else "unknown", "INR/month", trust="unconfirmed",
                 note="other credits excluded until the user explains them"))

# ---------- obligations
# the EMI N8 chose for each loan: bureau, else the lender's letter, else a repayment amount seen 2+ times (bureau 'no data')
_emi = lambda l: ((l.get("dossier") or {}).get("emi") or {}).get("value") or (l["emi_bureau"] if isinstance(l.get("emi_bureau"), (int, float)) else None)
_emi_src = lambda l: ((l.get("dossier") or {}).get("emi") or {}).get("source") or "bureau"
emi_loans = [l for l in loans.get("loans", []) if str(l["status"]).lower() == "active" and "card" not in str(l["type"]).lower()
             and isinstance(_emi(l), (int, float)) and _emi(l) > 0]
# loans known from their own documents but absent from the bureau (taken after the report date, or not reported) still cost an EMI
# (a loan whose repayment schedule ended before the as-of month no longer costs an EMI)
nb_loans = [l for l in loans.get("loans_not_in_bureau", []) if isinstance(l.get("emi"), (int, float)) and l["emi"] > 0
            and not (l.get("schedule_end") and l["schedule_end"] < str(ASOF)[:7])]
emi_total = round(sum(_emi(l) for l in emi_loans) + sum(l["emi"] for l in nb_loans), 2)
subs = collections.defaultdict(list)
for r in rows:
    if r["direction"] == "debit" and r["group"] in ("Phone and digital",) and r["category"] in ("OTT and streaming", "apps and software subscriptions"):
        subs[(r.get("counterparty") or "?", r["amount"])].append(r["ts"][:10])
obligations = dict(
    loan_emis=[env(_emi(l), "INR/month", source=f"N8 {_emi_src(l)}", evidence=[x["row"] for x in l["repayments"]],
                   trust=("balance-verified" if l["repayments"] else "single") if _emi_src(l) == "bureau" else "inferred",
                   note=f"{l['lender']} {l['type']} XX{l['last4']}: {l['status_line']}") for l in emi_loans],
    loan_emis_not_in_bureau=[env(l["emi"], "INR/month", source="N6 loan document", evidence=l["documents"], trust="single",
                                 note=f"{l['lender']} ..{l['last4']}: no bureau account") for l in nb_loans],
    loan_emis_total=env(emi_total, "INR/month", how=" + ".join([str(_emi(l)) + ("" if _emi_src(l) == "bureau" else f" ({_emi_src(l)})") for l in emi_loans] + [f"{l['emi']} (document)" for l in nb_loans])),
    loan_conflicts={f"{l['lender']} XX{l['last4']}": l["dossier"].get("conflicts") or l["dossier"].get("checks_failed")
                    for l in loans.get("loans", []) if (l.get("dossier") or {}).get("conflicts") or (l.get("dossier") or {}).get("checks_failed")},
    off_bureau=loans.get("off_bureau", []),
    subscriptions=[env(a, "INR", note=f"{cp}: {len(d)} debits", evidence=d) for (cp, a), d in subs.items() if len(d) >= 2],
    upcoming_debits=len([e for e in events if e.get("kind") == "upcoming_debit"]),
    mandates=len([e for e in events if e.get("kind") == "mandate_update"]))

# ---------- debt position (9b): every figure at its own as-of date; a cross-date sum is labelled as such, never a total
soc = loans.get("off_bureau", [])
soc_red = round(sum(o["monthly_reduction_total"] for o in soc), 2)
thrift = {f"{o['lender']}|{h}": v for o in soc for h, v in (o.get("asset_monthly_change") or {}).items() if v}
act = [l for l in loans.get("loans", []) if str(l["status"]).lower() == "active"]
bureau_out = round(sum(l["outstanding"] for l in act if isinstance(l["outstanding"], (int, float))), 2)
soc_out = round(sum(o["latest"]["total"] for o in soc), 2)
rep_at = {a["last4"]: a.get("reported") or a.get("date_reported") for a in bureau.get("accounts", [])}
debt_position = dict(
    society_recoveries=env(soc_red or None, "INR/month", source="N8 off-bureau positions", how=" + ".join(o["reduction_how"] for o in soc), trust="inferred",
                           note="principal reduction implied by successive position messages; the society takes it from salary"),
    society_asset_changes={k: env(v, "INR/month", trust="inferred", how="(last - first position) / months") for k, v in thrift.items()},
    all_known_loan_service=env(round(emi_total + soc_red, 2), "INR/month", how=f"{emi_total} + {soc_red}", trust="inferred"),
    gross_salary_lower_bound=env(round(med_ + soc_red + sum(thrift.values()), 2) if (med_ := (statistics.median(amts) if amts else None)) else None, "INR/month",
                                 how=f"median net {med_} + society principal {soc_red} + society deposits {sum(thrift.values())}", trust="inferred",
                                 note="inference: deductions the society takes before the salary reaches the bank"),
    outstanding_by_component=dict(**{f"bureau {l['lender']} {l['type']} XX{l['last4']}": env(l["outstanding"], "INR", source="N8 bureau",
                                                                                               as_of=rep_at.get(l["last4"]) or ASOF) for l in act},
                                  **{f"society {o['lender']}": env(o["latest"]["total"], "INR", source="N8 off-bureau", evidence=o["latest"]["msg"],
                                                                   as_of=o["latest"]["ts"]) for o in soc}),
    letter_vs_bureau={f"XX{l['last4']}": env(round(l["dossier"]["letter"]["principal_outstanding"] - l["outstanding"], 2), "INR",
                                             how=f"letter {l['dossier']['letter']['principal_outstanding']} on {l['dossier']['letter']['as_on']} - bureau {l['outstanding']}")
                      for l in act if (l.get("dossier") or {}).get("letter") and isinstance(l["outstanding"], (int, float))},
    bureau_outstanding=env(bureau_out, "INR", source="N8 bureau", how="sum of current balance, active accounts"),
    society_outstanding=env(soc_out or None, "INR", source="N8 off-bureau", how="latest position total"),
    cross_date_sum=env(round(bureau_out + soc_out, 2), "INR", how=f"{bureau_out} (bureau) + {soc_out} (society)", note="cross-date sum, NOT a point-in-time total"))

# ---------- recurring commitments (8): loan EMIs, recurring payees, society recoveries
commitments = []
for l in loans.get("loans", []):
    if "card" in str(l["type"]).lower():
        continue
    amts_ = sorted({x["amount"] for x in l["repayments"]})
    if str(l["status"]).lower() == "active" or l["repayments"]:
        v = _emi(l) or (amts_[0] if len(amts_) == 1 else None)
        if v:
            commitments.append(dict(item=f"{l['lender']} {l['type']} ..{l['last4']}" + ("" if str(l["status"]).lower() == "active" else f" (closed {l['closed']})"),
                                    kind="loan EMI", amount=env(v, "INR/month", source="N8 bureau EMI + repayments", evidence=[x["row"] for x in l["repayments"]])))
payee = collections.defaultdict(list)
for r in rows:
    if (r["direction"] == "debit" and r["group"] not in ("Debt", "Unknown") and r.get("counterparty") and r["role"] not in ("person", "self")
            and r["category"] not in ("own accounts", "transfers to people (unknown purpose)")):
        payee[r["counterparty"]].append(r)
def _mask_vpa(cp):
    """A UPI ID often carries a person's name ('firstname1234@bank'): shown as a stable short code and its handle only."""
    m_ = re.fullmatch(r"([\w.\-]+)@([A-Za-z]+)", str(cp or ""))
    if not m_:
        return cp
    import hashlib
    return f"UPI ID #{hashlib.sha1(cp.lower().encode()).hexdigest()[:6]} @{m_[2]}"


for cp, rs in payee.items():
    if len({r["ts"][:7] for r in rs}) >= 3:  # a payee seen in 3+ months is a recurring commitment
        a_ = {r["amount"] for r in rs}
        commitments.append(dict(item=_mask_vpa(cp), kind=rs[0]["category"], amount=env(a_.pop() if len(a_) == 1 else "varies", "INR", source="N7 recurring payee",
                                                                             evidence=[r["row_id"] for r in rs], how=f"{len(rs)} debits in {len({r['ts'][:7] for r in rs})} months")))
for o in soc:
    commitments.append(dict(item=f"{o['lender']} recoveries", kind="society recovery (implied)", amount=debt_position["society_recoveries"]))

# app data (N8): bills fetched, subscription; mandates from messages (N5 events) - each a standing commitment
app = J(R, "n8", "app_data.json") or {}
mandates = {}
# people named as payees are shown by their code (N7 keeps the name -> code map in _private)
_pc = J(R, "_private", "party_codes.json") if os.path.exists(os.path.join(R, "_private", "party_codes.json")) else {}
for e in events:
    if e.get("party") in _pc:
        e["party"] = _pc[e["party"]]
for e in events:
    if e.get("kind") == "mandate_update" and e.get("party"):
        a_ = next(iter((e.get("amounts") or {}).values()), None)
        nm = re.sub(r"\b(pvt|private|ltd|limited|llp|india)\b|[^a-z ]", "", str(e["party"]).lower()).split()
        # the same mandate told by the bank and the merchant, or truncated ('story' / 'story tv'): one mandate
        same = next((k for k in mandates if k[1] == a_ and (" ".join(nm).startswith(k[2]) or k[2].startswith(" ".join(nm)))), None)
        if same:
            continue
        mandates[(e["party"], a_, " ".join(nm))] = dict(party=e["party"], amount=a_, since=e["ts"][:10], evidence=e["msg_id"])
for (pty, a_, _n), m_ in mandates.items():
    _w = (_n.split() or [""])[0]  # a mandate's debits carry the payee's name in its own spelling: match on its first word
    debits = [r for r in rows if r["direction"] == "debit" and _w and _w in re.sub(r"[^a-z ]", " ", str(r.get("counterparty") or "").lower()).split()]
    m_["debits_seen"] = len(debits)
    _key = lambda s_: re.sub(r"\b(pvt|private|ltd|limited|llp|india|mandate)\b|[^a-z]", "", str(s_).lower())
    if not any(_key(c["item"]).startswith(_key(pty)[:8]) or _key(pty).startswith(_key(c["item"])[:8]) for c in commitments if _key(pty)[:8]):
        # the same commitment already listed as a loan EMI or a recurring payee ('BAJAJ FINANCE LTD' / 'BAJAJ FINANCE LIMITED ...')
        commitments.append(dict(item=f"{pty} (mandate)", kind="mandate", amount=env(a_, "INR", source="N5 mandate message", evidence=m_["evidence"],
                                                                                    note=f"{len(debits)} debits seen since {m_['since']}")))
if app.get("subscription") and (app["subscription"].get("product") or app["subscription"].get("amount")):
    sb = app["subscription"]  # an empty record (no product, no amount) says nothing to list
    commitments.append(dict(item=" ".join(str(x) for x in (sb.get("product"), sb.get("plan")) if x) + " monthly", kind="subscription (app data)",
                            amount=env(sb["amount"], "INR/month", source="app data: Subscription", how=f"{sb['successful_payments']} successful payments")))

# ---------- holdings and protection (12): stated balances, and absence checked by a keyword scan of fact messages
HOLD = {"RD / FD": r"\b(fixed deposit|recurring deposit|FD|RD)\b", "SIP / mutual funds": r"\b(SIP|mutual fund|NAV|folio)\b",
        "gold (bullion, digital, jewellery, gold loan)": r"\bgold\b", "chit funds": r"\bchit", "stocks / crypto": r"\b(demat|NSE|BSE|shares? allotted|crypto)\b",
        "life / health insurance": r"\b(life insurance|health insurance|mediclaim|LIC policy|premium)\b"}
holdings = {}
for k, rx in HOLD.items():
    # SMS facts only (emails here carry offers dressed as statements); a listed head with a zero amount ('Gold LN 0.00/-') is not a holding
    hits = [m["msg_id"] for m in lab if m.get("kind") == "sms" and m.get("message_class") == "fact"
            and re.search(rx, re.sub(r"[A-Za-z][A-Za-z ]*\s0(?:\.0+)?/-", " ", TXT.get(m["msg_id"], "")), re.I)]
    holdings[k] = env("no data" if not hits else f"{len(hits)} fact messages", source="N4 fact messages, keyword scan", evidence=hits[:10], trust="single",
                      how="no fact message (statement, alert, receipt) matches; offers and marketing not counted")
policies = []
for d_ in docs.values():
    f_ = d_.get("fields") or {}
    if d_.get("kind") == "insurance_policy":
        pl4 = f_.get("policy_last4")
        if not pl4:  # the LLM sees numbers masked to their last 4; read the policy number from the document text itself
            tp = os.path.join(R, "n6", "text", d_["doc_id"] + ".txt")
            mp = re.search(r"policy\s*(?:no\.?|number)\s*:?\s*([0-9A-Z/-]{6,})", open(tp).read(), re.I) if os.path.exists(tp) else None
            pl4 = re.sub(r"\D", "", mp.group(1))[-4:] if mp else None
        policies.append(dict(doc=d_["doc_id"], insurer=f_.get("insurer"), product=f_.get("product"), policy_last4=pl4,
                             premium=f_.get("premium_total"), vehicle=f_.get("vehicle_registration"), period=[f_.get("period_start"), f_.get("period_end")]))
# one entry per policy: documents of the same insurer and product (schedule + key-information sheet) merge, the fuller one first
_pol = {}


def _same_policy(a_, b_):
    """Same insurer and product, and nothing that tells them apart: policy numbers, period starts or vehicles that both state
    and differ mean a renewal or a second policy (a schedule and its key-information sheet state some of these, not all)."""
    if (str(a_["insurer"] or "").split()[:1] != str(b_["insurer"] or "").split()[:1]
            or re.sub(r"\W", "", str(a_["product"] or "").lower()) != re.sub(r"\W", "", str(b_["product"] or "").lower())):
        return False
    for f_ in ("policy_last4", "vehicle"):
        if a_.get(f_) and b_.get(f_) and str(a_[f_]) != str(b_[f_]):
            return False
    pa, pb = (a_.get("period") or [None])[0], (b_.get("period") or [None])[0]
    return not (pa and pb and str(pa) != str(pb))


for po in sorted(policies, key=lambda x: -sum(1 for v in x.values() if v not in (None, [None, None]))):
    k_ = next((k for k, v in _pol.items() if _same_policy(v, po)), None)
    if k_ is not None:
        for kk, vv in po.items():
            if _pol[k_].get(kk) in (None, [None, None]):
                _pol[k_][kk] = vv
        _pol[k_].setdefault("docs", [_pol[k_]["doc"]]).append(po["doc"])
    else:
        _pol[len(_pol)] = dict(po)
policies = list(_pol.values())
cover_msgs = [e for e in events if (e.get("amounts") or {}).get("amt_cover_amount") is not None]
society_deposits = {f"{o['lender']}|{h}": env(v, "INR", as_of=o["latest"]["ts"], evidence=o["latest"]["msg"], source="N8 off-bureau position")
                    for o in soc for h, v in o["latest"].get("assets", {}).items() if v}

# ---------- spending by category (holder, bank rows)
spend = collections.Counter()
for r in rows + card_rows:  # spending counts the holder's card purchases too
    if r["direction"] == "debit" and bucket(r) == "out: spending":
        spend[f"{r['group']} / {r['category']}"] += r["amount"]
spending = {k: env(round(v, 2), "INR", f"{months[0]}..{months[-1]}", "N7") for k, v in sorted(spend.items())}
top = collections.defaultdict(list)
for r in rows + card_rows:  # spending counts the holder's card purchases too
    if r["direction"] == "debit" and bucket(r) == "out: spending" and r.get("counterparty"):
        top[_mask_vpa(re.sub(r"\s+", " ", r["counterparty"].strip().lower()))].append(r["amount"])  # one merchant whatever the case or spacing
top_by_amount = [dict(name=k, total=round(sum(v), 2), rows=len(v)) for k, v in sorted(top.items(), key=lambda t: -sum(t[1]))[:10]]
top_by_count = [dict(name=k, total=round(sum(v), 2), rows=len(v)) for k, v in sorted(top.items(), key=lambda t: (-len(t[1]), -sum(t[1])))[:10]]
spending_total = env(round(sum(spend.values()), 2), "INR", how="essential + discretionary + non-debt obligations; excludes transfers, debt, unknown")

# ---------- ratios (calculators: formula + inputs)
med = statistics.median(amts) if amts else None
ratios = dict(
    emi_to_median_salary=env(round(100 * emi_total / med, 1) if med else None, "%", how=f"{emi_total} / {med} x 100", trust="unconfirmed" if not med else "single"),
    months_emis_exceed_salary=env(f"{sum(1 for a in amts if a < emi_total)} of {len(amts)}" if amts else None, how=f"salary credits below {emi_total}"))

# ---------- open questions (only the user can answer; each says what it would change)
qs = []
if unknown_in:
    qs.append(dict(q=f"Who sends the UPI credits with no payer named ({unknown_in:,.0f} in the window)?", would_change="income, transfers"))
for a, d in recurring.items():
    qs.append(dict(q=f"What is the {a:,.0f} received around the same day each month ({len(d)} times)?", would_change="income"))

_unrel = [p["code"] for p in idn.get("people", []) if p["code"] != "SELF" and p.get("relation") == "not stated" and (p.get("accounts") or p.get("messages", 0) > 5)]
if _unrel:  # one question for the household, not one per person
    qs.append(dict(q=f"What is your relation to {', '.join(_unrel)}?", would_change="household, transfers to family vs people"))
for o in loans.get("off_bureau", []):
    qs.append(dict(q=f"How much does {o['lender']} recover from your salary each month?", would_change="obligations, gross income"))
# more questions only the user can answer (each from a rule over the data, never from one user's specifics)
for r in rows:
    if r["direction"] == "debit" and r["category"] == "ATM withdrawal (cash)" and r["amount"] >= 50000:
        qs.append(dict(q=f"What was the {r['amount']:,.0f} cash withdrawal ({r['ts'][:10]}) for?", would_change="spending, transfers"))
_idle = [m_ for m_ in mandates.values() if m_["debits_seen"] == 0]
if _idle:  # one question for all mandates with no debit seen, not one each
    qs.append(dict(q="Which of these mandates are still active (no debit seen since they were set up)? " +
                   "; ".join(f"{m_['party']} {m_['amount']:,.0f} (since {m_['since']})" for m_ in _idle[:12]), would_change="obligations"))
_m_nosal = list(income.get("salary_months_without_credit", {}))
if not salaries:  # no salary at all: ask about income, not month by month
    qs.append(dict(q="What is your main source of income? No salary credit was seen; most money in is UPI credits from people or with no payer named.",
                   would_change="income"))
elif _m_nosal:
    qs.append(dict(q=f"Were the {', '.join(datetime.strptime(m, '%Y-%m').strftime('%b %Y') for m in _m_nosal)} salaries credited (no salary message seen)?", would_change="income"))
bureau_cards = {str(a["last4"]) for a in bureau.get("accounts", [])}
stmt_cards = {l.get("card_number_last4") for l in loans.get("loans", []) if l.get("card_number_last4")}
for b_ in app.get("bills", []):
    a4 = str(b_["account"])[-4:]
    if "card" in str(b_["type"]).lower() and a4 not in bureau_cards and a4 not in stmt_cards:
        qs.append(dict(q=f"Is the card ..{a4} in the bill fetches a replacement of a card you already hold?", would_change="loans and cards"))
for l in loans.get("loans", []):
    if l.get("card_number_last4") and str(l["status"]).lower() == "active":
        ds = [docs[x["doc"]]["fields"].get("statement_date") for x in l["documents"] if x["doc"] in docs]
        last = max((datetime.strptime(d_, "%B %d, %Y") for d_ in ds if d_ and re.match(r"[A-Z][a-z]+ \d{1,2}, \d{4}", d_)), default=None)
        if last and (datetime.strptime(ASOF, "%Y-%m-%d") - last).days > 75:
            qs.append(dict(q=f"Is {l['lender'].split()[0].title()} card ..{l['card_number_last4']} still in use (no statement after {last:%b %Y})?", would_change="loans and cards"))
open_questions = [dict(q, status="open", trust="unconfirmed") for q in qs]

# ---------- identity details from money data (section 2): employer = who runs the holder's provident fund or pays the salary;
# vehicle = the insured vehicle on a policy found among the documents
_pf = collections.Counter(m_.get("institution") for m_ in lab if m_.get("credit_step") == "own_fund_withdrawal" and m_.get("institution"))
_sp = collections.Counter(r.get("counterparty") for r in sal if r.get("counterparty") and not re.match(r"(?i)^salary\b", str(r.get("counterparty"))))
employer = env(_pf.most_common(1)[0][0] if _pf else (_sp.most_common(1)[0][0] if _sp else None), source="N4 PF/HRMS messages" if _pf else "salary narration",
               trust="single", how="the institution that runs the holder's provident fund, else the salary payer")
vehicle = env(next((po["vehicle"] for po in policies if po.get("vehicle")), None), source="N6 insurance policy", trust="single")

# ---------- changes over time (13): dated events in the window, each from a rule
w0 = months[0] if months else None
changes = []
for acc_ in bureau.get("accounts", []):
    if w0 and str(acc_.get("opened"))[:7] >= w0:
        changes.append(dict(what="new loan", text=f"{acc_['lender']} {str(acc_['type']).lower()} {acc_.get('sanctioned')} opened {acc_['opened']}", date=acc_["opened"]))
for e in events:
    if (e.get("amounts") or {}).get("amt_credit_limit") is not None:
        changes.append(dict(what="card limit", text=f"{e.get('institution') or e.get('sender')} card ..{e.get('account')} limit {e['amounts']['amt_credit_limit']:,.0f} on {e['ts'][:10]}", date=e["ts"][:10]))
def _num(x):
    try:
        return float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None
sh_ = [(h, _num(h.get("score"))) for h in bureau.get("score_history", [])]
sh_ = [(h, sc) for h, sc in sh_ if sc is not None]
for (a_, sa), (b_, sb) in zip(sh_, sh_[1:]):
    if sa != sb and w0 and str(b_.get("at") or "")[:7] >= w0:  # score moves inside the data window and after it
        changes.append(dict(what="score", text=f"{sa:.0f} -> {sb:.0f} between {a_['at'][:10]} and {b_['at'][:10]}", value=sb - sa, date=b_["at"][:10]))
big = sorted([r for r in rows if r["direction"] == "credit" and r["amount"] >= 50000 and bucket(r) == "in: unknown counterparty"], key=lambda r: r["ts"])
i = 0
while i < len(big):  # clusters of large unattributed credits within 10 days
    j = i
    while j + 1 < len(big) and (datetime.fromisoformat(big[j + 1]["ts"]) - datetime.fromisoformat(big[i]["ts"])).days <= 10:
        j += 1
    grp = big[i:j + 1]
    if len(grp) >= 2:
        changes.append(dict(what="large inflows", text="UPI credits " + " + ".join(format(r["amount"], ",.0f") for r in grp) + f" ({grp[0]['ts'][:10]} to {grp[-1]['ts'][:10]})",
                            value=round(sum(r["amount"] for r in grp), 2), date=grp[0]["ts"][:10]))
    i = j + 1
for o in loans.get("off_bureau", []):
    ms_ = sorted(o["positions"])
    falling = all(o["positions"][b]["heads"].get(h, 0) <= o["positions"][a]["heads"].get(h, 0) for a, b in zip(ms_, ms_[1:]) for h in o["running_heads"])
    changes.append(dict(what="society loans", text=f"{o['lender']}: all {len(o['running_heads'])} loan dues {'falling every month' if falling else 'not all falling'}", value=falling))
for x in income.get("pf_advances", []):
    changes.append(dict(what="PF advance", text=f"PF advance {x['amount']:,.0f} received {x['ts']}", date=x["ts"], value=True))
changes.append(dict(what="artefact check", text=f"{months[0]} and {months[-1]} are the first and last months of data (partial)", value=True) if months else {})

# ---------- audit (five checks)
sms_money = n4cov.get("money_sms") or 0
read = n4cov.get("money_sms_read_by_template") or 0
own_acc = [v for v in accts.values() if v.get("owner") == "SELF" and v.get("intervals")]
audit = dict(
    coverage=dict(money_sms_read=f"{read} of {sms_money}", unknown_senders=n4cov.get("sms_senders_unknown_money"),
                  rupees_known_counterparty_and_category=n7cov.get("rupees_known_counterparty_and_category"),
                  active_loans_linked=f"{sum(1 for l in loans.get('loans', []) if str(l['status']).lower() == 'active' and (l['repayments'] or l['documents'] or l['messages'] or l.get('card_number_last4')))} of {sum(1 for l in loans.get('loans', []) if str(l['status']).lower() == 'active')}",
                  documents_unreadable=sum(1 for d in J(R, "n6", "documents.json") or [] if d.get("grade") == "unreadable")),
    interpretation=dict(learned_templates_unreviewed=True, documents_partial=sum(1 for d in docs.values() if d.get("grade") == "partial"),
                        card_statement_arithmetic_pass=sum(1 for d in docs.values() if d.get("arithmetic") == "pass")),
    dedupe=J(R, "n3", "dedupe_report.json").get("sms"),
    traceability=dict(facts_without_evidence=None, note="every row carries msg/doc ids; profile figures carry evidence where built"),
    ledger_intake=dict(money_messages=J(R, "n5", "summary.json").get("money_fact_messages"), rows=J(R, "n5", "summary.json").get("rows_parsed"),
                       merges=J(R, "n5", "summary.json").get("merged_into_another")),
    off_bureau_not_linked=[o["lender"] for o in loans.get("off_bureau", [])],
    credit_report_age_days=(datetime.strptime(ASOF, "%Y-%m-%d") - datetime.strptime(str((bureau.get("report") or {}).get("as_of"))[:10], "%Y-%m-%d")).days
                           if (bureau.get("report") or {}).get("as_of") else None,
    balances={k: dict(share_explained=v.get("share_of_movement_explained"), intervals=f"{v.get('intervals_exact')} of {v.get('intervals')}") for k, v in accts.items() if v.get("intervals")})

# ---------- cards: each bureau card with its statement card number, limit, balance and latest statement
cards = []
for l in loans.get("loans", []):
    if "card" not in str(l["type"]).lower():
        continue
    ba = next((a for a in bureau.get("accounts", []) if str(a["last4"]) == str(l["last4"]) and a["lender"] == l["lender"]), {})
    lim_ = ba.get("credit_limit") if isinstance(ba.get("credit_limit"), (int, float)) else None
    ls_ = l.get("card_latest_statement") or {}
    sf_ = (docs.get(ls_.get("doc")) or {}).get("fields") or {}
    cards.append(dict(card=f"{l['lender']} {l['type']} XX{l['last4']}", status=l["status"], card_number_last4=l.get("card_number_last4"),
                      link=next((x["reason"] for x in l["links"] if str(x.get("to", "")).startswith("card")), None),
                      credit_limit=env(lim_, "INR", source="N8 bureau"),
                      outstanding=env(l["outstanding"], "INR", source="N8 bureau", as_of=ba.get("date_reported")),
                      utilisation=env(round(100 * l["outstanding"] / lim_, 1) if lim_ and isinstance(l["outstanding"], (int, float)) else None, "%",
                                      how=f"{l['outstanding']} / {lim_} x 100"),
                      latest_statement=dict(doc=ls_.get("doc"), date=sf_.get("statement_date"), total_due=sf_.get("total_amount_due"),
                                            minimum_due=sf_.get("minimum_amount_due"), due_date=sf_.get("payment_due_date"),
                                            statement_limit=sf_.get("credit_limit")) if ls_ else None,
                      statements=sum(1 for x in l["documents"] if x.get("kind") == "card_statement"),
                      max_dpd=ba.get("max_dpd")))

profile = dict(contract="v1.1", user=os.path.basename(os.path.normpath(U)), built_at=ASOF,
               window=dict(first=months[0] if months else None, last=months[-1] if months else None),
               identity=dict(self_anchor=idn.get("self_anchor"), household=[{k: p[k] for k in ("code", "relation", "accounts", "messages")} for p in idn.get("people", [])]),
               accounts={k: {x: v.get(x) for x in ("institution", "last4", "owner", "types", "first_balance", "first_balance_at", "last_balance", "last_balance_at", "share_of_movement_explained")} for k, v in accts.items()},
               credit=dict(report=bureau.get("report"), recomputed=bureau.get("recomputed")),
               loans=loans, cards=cards, cashflow=cash, income=income, obligations=obligations, debt_position=debt_position, spending=dict(by_category=spending, total=spending_total, top_by_amount=top_by_amount, top_by_count=top_by_count),
               commitments=commitments, policies=policies, cover_messages=[dict(ts=e["ts"][:10], institution=e.get("institution") or e.get("sender"), amounts=e.get("amounts"), msg=e["msg_id"]) for e in cover_msgs],
               app_data=app, changes=changes, holder_details=dict(employer=employer, vehicle=vehicle), own_transfers=own_transfers, shares=shares, statement_balances=stmt_bal, statements_other_accounts=stmt_other, holdings=holdings, society_deposits=society_deposits,
               unknowns=dict(person_rows=sum(1 for r in rows if r["role"] == "person"), unknown_counterparty_rows=sum(1 for r in rows if r["category"] == "unknown"),
                             unreadable_pdfs=sum(1 for d in J(R, "n6", "documents.json") or [] if d.get("kind") == "image_only")),
               ratios=ratios, open_questions=open_questions, audit=audit)
def _no_source(o):  # traceability: an envelope with a value must name its source or its formula
    if isinstance(o, dict):
        if "value" in o and "source" in o and "how" in o:
            return int(o["value"] not in (None, False, "") and not (o.get("source") or o.get("how") or o.get("evidence")))
        return sum(_no_source(v) for v in o.values())
    if isinstance(o, list):
        return sum(_no_source(v) for v in o)
    return 0
audit["traceability"]["facts_without_evidence"] = _no_source({k: v for k, v in profile.items() if k != "audit"})
json.dump(profile, open(os.path.join(O, "profile_v1.1.json"), "w"), indent=1, default=str, ensure_ascii=False)
json.dump(audit, open(os.path.join(O, "audit.json"), "w"), indent=1, default=str)
summary = dict(months=months, cash={m: (v["money_in_read"]["value"], v["money_out_read"]["value"], v["unexplained_in"]["value"], v["unexplained_out"]["value"]) for m, v in cash.items()},
               salaries=[(s["month"], s["amount"], s["source"]) for s in salaries], emi_total=emi_total, spending_total=spending_total["value"],
               questions=len(open_questions))
json.dump(dict(node="N9", **summary), open(os.path.join(O, "n9_log.json"), "w"), indent=1, default=str)
print(json.dumps(summary, indent=1, default=str))
