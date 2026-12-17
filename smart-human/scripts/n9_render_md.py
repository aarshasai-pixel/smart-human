"""N9 render: the profile (profile_v1.1.json) as a readable markdown page, for review by a person.

Usage: python3 smart-human/scripts/n9_render_md.py <run_dir>   ->  <run_dir>/n9/profile_v1.1.md
Masked as the profile is: no names (holder = SELF, others = H-codes, people = P-codes), account numbers last 4 only.
Every figure keeps its trust grade or its source; nothing is computed here that the profile does not hold.
"""
import json, os, sys

R = sys.argv[1]
p = json.load(open(os.path.join(R, "n9", "profile_v1.1.json")))
L = []
w = L.append
V = lambda e: (e or {}).get("value") if isinstance(e, dict) else e


def money(v):
    try:
        return f"{float(v):,.2f}"
    except (TypeError, ValueError):
        return "" if v is None else str(v)


def table(head, rows):
    w("| " + " | ".join(head) + " |")
    w("|" + "---|" * len(head))
    for r in rows:
        w("| " + " | ".join("" if c is None else str(c).replace("|", "/") for c in r) + " |")
    w("")


win = p.get("window") or {}
w(f"# Money profile (built by code, contract {p.get('contract')})")
w("")
w(f"User `{p['user']}` · built {p.get('built_at')} · SMS window {win.get('first')} to {win.get('last')} · trust grades: "
  "proven (statement or document line) > balance-verified (balance interval closes) > corroborated > single; inferred / unconfirmed as marked.")
w("")
lim = os.path.join(R, "n9", "known_limits.md")  # a reviewer's notes for this run, if any, shown first
if os.path.exists(lim):
    w("## Known limits of this run (review)")
    w("")
    L.extend(open(lim).read().strip().splitlines())
    w("")
au = p.get("audit") or {}
cov = au.get("coverage") or {}
w("## 1 Coverage")
w("")
table(["check", "value"], [["money SMS read", cov.get("money_sms_read")], ["active credit accounts linked to messages/documents", cov.get("active_loans_linked")],
                           ["₹ with known counterparty and category (%)", cov.get("rupees_known_counterparty_and_category")],
                           ["unreadable PDFs", cov.get("documents_unreadable")],
                           ["SMS raw / copies removed / clean / repeats kept", " / ".join(str((au.get("dedupe") or {}).get(k)) for k in ("raw", "copies_removed", "clean", "repeats_kept"))],
                           ["ledger intake (rows from money messages)", f"{(au.get('ledger_intake') or {}).get('rows')} rows from {(au.get('ledger_intake') or {}).get('money_messages')} messages"],
                           ["facts without a source", (au.get("traceability") or {}).get("facts_without_evidence")]])
w("## 2 Identity and household")
w("")
sa = (p.get("identity") or {}).get("self_anchor") or {}
w(f"Holder anchored at step {sa.get('step')} ({sa.get('grade')}); checks: {'; '.join(sa.get('checks') or [])}.")
w("")
hd = p.get("holder_details") or {}
table(["person", "relation", "accounts", "messages"], [[h["code"], h["relation"], ", ".join(h.get("accounts") or []) or "-", h.get("messages")] for h in (p.get("identity") or {}).get("household", [])])
if any(V(hd.get(k)) for k in ("employer", "vehicle")):
    table(["holder detail", "value", "source"], [[k, V(hd[k]), hd[k].get("source")] for k in ("employer", "vehicle") if V(hd.get(k))])
w("## 3 Accounts and balances")
w("")
table(["account", "owner", "first stated balance", "last stated balance", "balance movement explained (%)"],
      [[k.replace("|", " ..") if "|" in k else k, a.get("owner"), f"{money(a.get('first_balance'))} ({(a.get('first_balance_at') or '')[:10]})",
        f"{money(a.get('last_balance'))} ({(a.get('last_balance_at') or '')[:10]})", a.get("share_of_movement_explained")]
       for k, a in (p.get("accounts") or {}).items() if a.get("first_balance") is not None])
sb = p.get("statement_balances") or []
if sb:
    w("Statement closing balances (proven):")
    w("")
    table(["account", "statement end", "closing balance", "document"], [[f"..{b['account']}", b["date"], money(b["balance"]), b["doc"]] for b in sorted(sb, key=lambda b: str(b["date"]))])
w("## 5 Loans and cards")
w("")
lo = p.get("loans") or {}
rows = []
for l in lo.get("loans", []):
    if str(l.get("status")).lower() != "active":
        continue
    dv = l.get("dossier") or {}
    rows.append([f"{l['lender']} {l['type']} XX{l['last4']}", l.get("opened"), money(l.get("outstanding")),
                 f"{(dv.get('emi') or {}).get('value')} ({(dv.get('emi') or {}).get('source')})" if dv.get("emi") else l.get("emi_bureau"),
                 dv.get("repayments_seen"), len(l.get("messages") or []), len(l.get("documents") or []), l.get("status_line")])
table(["active account (bureau)", "opened", "outstanding (own report date)", "EMI (source)", "repayments seen", "lender messages", "documents", "status"], rows)
closed = [l for l in lo.get("loans", []) if str(l.get("status")).lower() != "active"]
w(f"Closed accounts on the report: {len(closed)}.")
w("")
if lo.get("application_outcomes"):
    w("Applications and outcomes:")
    w("")
    table(["month", "lender", "steps", "result"], [[o["month"], o["lender"], o["steps"], o["result"]] for o in lo["application_outcomes"]])
if lo.get("off_bureau"):
    w("Off-bureau loans: " + "; ".join(f"{o['lender']}: {', '.join(o.get('running_heads') or [])}" for o in lo["off_bureau"]))
    w("")
if lo.get("lender_repayments_by_amount"):
    w("Repayments to lenders by amount (from bank rows):")
    w("")
    table(["lender (as named in the bank row)", "amounts seen (debits)", "other debits"],
          [[g["lender"], "; ".join(f"{e['amount']:,.0f} x {e['debits']}" for e in g["emis"]) or "-", "; ".join(f"{x['amount']:,.0f}" for x in g["other_debits"][:6])]
           for g in lo["lender_repayments_by_amount"]])
if p.get("cards"):
    w("Cards:")
    w("")
    table(["card (bureau)", "status", "card no. in statements", "limit", "outstanding (report date)", "utilisation %", "latest statement: date / total due / min due / due date", "statements", "link"],
          [[c["card"], c["status"], f"..{c['card_number_last4']}" if c.get("card_number_last4") else "-", money(V(c["credit_limit"])),
            f"{money(V(c['outstanding']))} ({(c['outstanding'] or {}).get('as_of') or ''})", V(c["utilisation"]),
            " / ".join(str(x) for x in ((c.get("latest_statement") or {}).get(k) for k in ("date", "total_due", "minimum_due", "due_date"))) if c.get("latest_statement") else "-",
            c.get("statements"), c.get("link") or "-"] for c in p["cards"]])
w("## 6 Credit report")
w("")
rep = (p.get("credit") or {}).get("report") or {}
table(["field (as reported)", "value"], [[k, v] for k, v in (rep.get("summary_as_reported") or {}).items()])
w("## 8 Obligations and commitments")
w("")
ob = p.get("obligations") or {}
w(f"Loan EMIs (bureau, active loans): {money(V(ob.get('loan_emis_total')))} a month ({V((ob.get('loan_emis_total') or {}).get('how')) if False else (ob.get('loan_emis_total') or {}).get('how')}).")
w("")
table(["commitment", "kind", "amount", "note"], [[c["item"], c["kind"], V(c["amount"]), (c["amount"] or {}).get("note") or (c["amount"] or {}).get("how")] for c in p.get("commitments", [])])
w("## 9 Income")
w("")
inc = p.get("income") or {}
table(["item", "value", "trust / how"], [
    ["salary credits found", len(inc.get("salary_credits") or []), ""],
    ["salary median", money(V(inc.get("salary_median"))), (inc.get("salary_median") or {}).get("trust")],
    ["income estimate", V(inc.get("estimate")), (inc.get("estimate") or {}).get("note")],
    ["credits with no payer named, or a person (window)", money(V(inc.get("unknown_payer_credits"))), (inc.get("unknown_payer_credits") or {}).get("how")],
    ["loan disbursals / PF advances (not income)", "; ".join(f"{x['ts']} {x['amount']:,.0f}" for x in inc.get("pf_advances") or []) or "-", ""]])
rec = V(inc.get("recurring_unnamed_credits")) or {}
if rec:
    w("Recurring same-amount credits from unnamed payers: " + "; ".join(f"{float(a):,.0f} x {len(d)}" for a, d in rec.items()))
    w("")
w("## 9b Debt position (each figure at its own date)")
w("")
dp = p.get("debt_position") or {}
table(["item", "value", "how"], [["all known loan service (monthly)", money(V(dp.get("all_known_loan_service"))), (dp.get("all_known_loan_service") or {}).get("how")],
                                 ["bureau outstanding, active accounts", money(V(dp.get("bureau_outstanding"))), "cross-date sum of each account's own report date"],
                                 ["cross-date sum (NOT a point-in-time total)", money(V(dp.get("cross_date_sum"))), (dp.get("cross_date_sum") or {}).get("how")]])
w("## 10 Cash flow by month (holder accounts, own transfers excluded)")
w("")
cf = p.get("cashflow") or {}
bk = ["in: income", "in: transfer/cash", "in: unknown counterparty", "out: loan repayment", "out: people/unknown-merchant", "out: spending", "out: transfer/cash", "out: unknown counterparty"]
table(["month", "money in (read)", "money out (read)", "unexplained in", "unexplained out"] + bk,
      [[m + (" (partial)" if V(v.get("partial")) else ""), money(V(v["money_in_read"])), money(V(v["money_out_read"])), money(V(v["unexplained_in"])), money(V(v["unexplained_out"]))]
       + [money(V(v["buckets"].get(b))) for b in bk] for m, v in cf.items()])
sh = p.get("shares") or {}
if sh:
    w(f"Share of money in with unknown counterparty: {V(sh.get('unknown_in'))}%; share of money out to unknown counterparties or people: {V(sh.get('unknown_or_person_out'))}%.")
    w("")
w("## 11 Spending")
w("")
sp = p.get("spending") or {}
table(["category", "total (window)"], [[k, money(V(e))] for k, e in sorted((sp.get("by_category") or {}).items(), key=lambda kv: -float(V(kv[1]) or 0))])
w(f"Total categorised spending: {money(V(sp.get('total')))} ({(sp.get('total') or {}).get('how')}).")
w("")
if sp.get("top_by_amount"):
    table(["top merchants by amount", "total", "rows"], [[t["name"], money(t["total"]), t["rows"]] for t in sp["top_by_amount"]])
w("## 12 Protection, savings and investments")
w("")
table(["item", "value"], [[k, V(e)] for k, e in (p.get("holdings") or {}).items()] + [[f"policy: {po.get('insurer')} {po.get('product')} ..{po.get('policy_last4')}", f"premium {po.get('premium')}"] for po in p.get("policies", [])])
w("## 13 Changes in the window")
w("")
table(["what", "event", "value"], [[c["what"], c["text"], c.get("value", "")] for c in p.get("changes", []) if c])
w("## 14 Open questions (only the user can answer)")
w("")
for q in p.get("open_questions", []):
    w(f"- {q['q']} *(would change: {q.get('would_change')})*")
w("")
un = p.get("unknowns") or {}
w(f"Unknowns: rows to people with no relation stated {un.get('person_rows')}; rows with unknown counterparty {un.get('unknown_counterparty_rows')}; unreadable PDFs {un.get('unreadable_pdfs')}.")
w("")
open(os.path.join(R, "n9", "profile_v1.1.md"), "w").write("\n".join(L) + "\n")
print(os.path.join(R, "n9", "profile_v1.1.md"), len(L), "lines")
