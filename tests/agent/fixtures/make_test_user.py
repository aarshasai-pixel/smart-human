"""Made-up user TEST01, written in this repo's pipeline layout (n3..n9, _private), with the spec test cases planted.

    python -m tests.agent.fixtures.make_test_user <folder>      # or make(folder) from a test

Everything is invented: names, numbers, senders. The answers the tests expect are in EXPECTED (also written to
_fixture.json, whose presence marks the folder as a made-up user for the privacy guard).

Planted cases (spec test they stand in for):
  house tax      12 bills from a government sender, two amounts (T1 tests 10, 4-step example)
  Jar            20 bank mandate notices whose payee is Jar (T1 test 11, counterparty)
  ESIC           9 messages in 7 distinct months (T1 test 1)
  hospital       Rs 1,285 and Rs 400 on 9 Sep, one copy removed by N3 (T1 test 2, T6 test 8)
  Wi-Fi          barred in 10 of 13 months (T1 test 4)
  challans       3 e-challans on 3 vehicles + 1 police SMS (T1 test 3)
  loans          26 lender repayments in Sep 2026, 4 payouts; an EMI on the 4th-5th for 4 months (T3 tests 11, 12, 15)
  shortfall      balance Rs 2,104.83 against an EMI of Rs 4,597 (T3 test 8)
  short loan     Rs 25,500 received, Rs 36,300 to repay in 21 days (T3 test 7)
  salary         monthly to Aug 2026, then stops (CurrentState life change)
  no-dues        Finagle loan closed 2 Oct 2026 with a no-dues email and PDF (W2-01 test 3)
  locked PDF     one (W2-01 test 5)
  masking        phones, 12-digit numbers, two personal names (T1 test 6, T2 test 12)
  clock          SMS end 2026-10-10, emails and bureau to 2026-11-04 (W2-01 test 2: cut-off 4 Nov, SMS stale)
"""
import json
import os
import sys

USER = "TEST01"
SMS_END = "2026-10-10"
CUTOFF = "2026-11-04"

EXPECTED = dict(
    user=USER, cutoff=CUTOFF, sms_end=SMS_END,
    govt_tax_bills=12, govt_tax_amounts=[5008.0, 5354.0],
    jar_notices=20,
    esic_messages=9, esic_months=["2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-07", "2026-08"],
    hospital_amounts=[1285.0, 400.0],
    wifi_barred_months=10, wifi_months=13,
    challan_messages=4,
    sep_lender_repayments=26,
    sep_payouts=[15000.0, 20000.0, 25500.0, 10000.0],
    idfc_emi=2595.0, idfc_next="2026-10-04",
    balance=2104.83, emi_due=4597.0, shortfall=2492.0,
    short_loan=dict(received=25500.0, repay=36300.0, days=21, cost=10800.0, rate=736.0),
    names=["Ravi Kumar", "Sunita Devi"],
)


class Gen:
    def __init__(self):
        self.msgs, self.labels, self.events, self.ledger, self.cat = [], [], [], [], []
        self.n_sms = self.n_row = 0

    def sms(self, ts, sender, text, sender_type, institution, cls="fact", event_type=None, direction=None, facts=None,
            event=None, party=None, lang="en"):
        self.n_sms += 1
        mid = f"S{self.n_sms:05d}"
        self.msgs.append(dict(msg_id=mid, kind="sms", sender_id=f"VM-{sender}", sender_entity=sender, ts_iso=ts + "+05:30",
                              read_ts_iso=ts + "+05:30", channel="app", text=text, subject_only=False, copies=[], repeat_of=None, repeat_n=0))
        self._label(mid, "sms", ts, sender, sender_type, institution, cls, event_type, direction, facts, lang)
        if event:
            self.events.append(dict(msg_id=mid, ts=ts + "+05:30", sender=sender, institution=institution, sender_type=sender_type,
                                    kind=event, party=party, direction=direction, **({"amount": event_amount(facts)} if event in ("upcoming_debit", "failed_debit") else {"amounts": {k: money(v) for k, v in (facts or {}).items() if k.startswith("amt_")}})))
        return mid

    def email(self, ts, sender, subject, body, institution=None, cls="fact", event_type=None, facts=None, message_id=None):
        mid = "email:" + (message_id or f"m-{len(self.msgs):04d}@{sender}")
        self.msgs.append(dict(msg_id=mid, kind="email", sender_id=f"alerts@{sender}", sender_entity=sender, ts_iso=ts + "+05:30",
                              read_ts_iso=None, channel="gmail", subject=subject, text=body, subject_only=False, copies=[], repeat_of=None, repeat_n=0))
        self._label(mid, "email", ts, sender, "lender_nbfc" if institution else None, institution, cls, event_type, None, facts, "en")
        return mid

    def _label(self, mid, kind, ts, sender, st, inst, cls, et, d, facts, lang):
        self.labels.append(dict(msg_id=mid, kind=kind, ts_iso=ts + "+05:30", sender_entity=sender, institution=inst, sender_type=st,
                                sender_status="known", language=lang, money_like=bool(facts), message_class=cls,
                                template_labels=dict(event_type=et, direction=d) if et else None, facts=facts or {},
                                read_by="team" if facts else None))

    def txn(self, mid, ts, amount, direction, category, group, counterparty, account, institution, role="business", party=None):
        self.n_row += 1
        rid = f"L{self.n_row:05d}"
        self.ledger.append(dict(row_id=rid, kind="transaction", msg_id=mid, ts=ts + "+05:30", institution=institution, account=account,
                                direction=direction, amount=amount, party=party or counterparty, merged_from=[mid], grade="single"))
        self.cat.append(dict(row_id=rid, ts=ts + "+05:30", account=account, owner="SELF", direction=direction, amount=amount, role=role,
                             group=group, category=category, nature="", counterparty=counterparty, step="1 code", evidence=[], grade="single"))
        return rid


def money(v):
    return float(str(v).replace(",", ""))


def event_amount(facts):
    for k, v in (facts or {}).items():
        if k.startswith("amt_"):
            return money(v)
    return None


def months(start, n):
    y, m = map(int, start.split("-"))
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def make(folder):
    g = Gen()
    # ---- house tax: 12 bills, two amounts
    for i, mo in enumerate(months("2025-10", 12)):
        amt = "5,008" if i < 6 else "5,354"
        g.sms(f"{mo}-17T10:00:00", "LMCHTX", f"Your house bill for House ID 1234569157 is Rs.{amt}. Pay online at nagarnigam.example.in",
              "government", "Lucknow Nagar Nigam", event_type="bill", facts={"amt_bill": amt}, event="bill")
    # ---- Jar: 20 mandate notices from a bank, payee Jar
    for i in range(20):
        d = f"2026-{3 + i // 5:02d}-{2 + (i % 5) * 5:02d}"
        g.sms(f"{d}T08:00:00", "HDFCBK", "Rs.10 will be debited from your A/c XX3301 tomorrow towards Jar gold savings AutoPay. -HDFC Bank",
              "bank", "HDFC Bank", event_type="transaction", direction="debit", facts={"amt_transaction": "10"}, event="upcoming_debit", party="Jar")
    # ---- ESIC: 9 messages, 7 months
    for mo in ["2025-12", "2026-01", "2026-01", "2026-02", "2026-03", "2026-03", "2026-04", "2026-07", "2026-08"]:
        g.sms(f"{mo}-21T12:00:00", "ESICHQ", f"ESIC: Contribution of Rs.312 for wage month {mo} received for IP no. 3312345678.",
              "government", "ESIC", event_type="account_update", facts={"amt_contribution": "312"})
    # ---- hospital: two payments on 9 Sep (a third capture of the 1,285 was a copy removed by N3)
    for amt, t in (("1,285.00", "11:02:00"), ("400.00", "11:40:00")):
        mid = g.sms(f"2026-09-09T{t}", "SBIINB", f"Rs.{amt} debited from A/c XX2211 on 09-09-26 to CITY HOSPITAL UPI ref 612345678901. -SBI",
                    "bank", "SBI", event_type="transaction", direction="debit", facts={"amt_transaction": amt})
        g.txn(mid, f"2026-09-09T{t}", money(amt), "debit", "hospital", "Health", "City Hospital", "2211", "SBI")
    # ---- Wi-Fi: bill every month, barred in 10 of 13
    for mo in months("2025-10", 13):
        g.sms(f"{mo}-03T09:00:00", "AIRTEL", "Your Airtel Black bill of Rs.1,299 is generated. Due in 15 days.", "telecom", "Airtel",
              event_type="bill", facts={"amt_bill": "1,299"}, event="bill")
        if mo not in ("2026-01", "2026-04", "2026-07"):
            g.sms(f"{mo}-08T09:00:00", "AIRTEL", "Your Airtel Black Wi-Fi services are barred due to non-payment of Rs.1,299. Pay now to restore.",
                  "telecom", "Airtel", event_type="alert", facts={"amt_due": "1,299"}, event="alert")
    # ---- challans: 3 vehicles + a police SMS
    for d, v in (("2026-02-11", "UP32AB8511"), ("2026-05-06", "UP32CD1234"), ("2026-08-19", "UP14EF5678")):
        g.sms(f"{d}T15:00:00", "VAHANP", f"An e-challan of Rs.500 has been issued against vehicle {v}. Check echallan.parivahan.gov.in",
              "government", "Parivahan", event_type="alert", facts={"amt_fine": "500"})
    g.sms("2026-09-10T18:00:00", "UPPOLC", "Traffic Police: the challan for vehicle UP32CD1234 has been sent to the virtual court.",
          "government", "UP Traffic Police", event_type="alert")
    # ---- salary to Aug 2026
    for mo in months("2025-10", 11):
        mid = g.sms(f"{mo}-01T10:00:00", "SBIINB", "Rs.32,000.00 credited to A/c XX2211 by ACME PVT LTD salary. -SBI", "bank", "SBI",
                    event_type="transaction", direction="credit", facts={"amt_transaction": "32,000.00"})
        g.txn(mid, f"{mo}-01T10:00:00", 32000.0, "credit", "salary", "Income", "ACME PVT LTD", "2211", "SBI")
    # ---- loans: payouts and repayments (Aug and Sep), IDFC EMI on the 4th-5th for 4 months
    payouts = [("2026-08-05", 12000.0, "MoneyView"), ("2026-08-20", 8000.0, "Navi"),
               ("2026-09-02", 15000.0, "KreditBee"), ("2026-09-09", 20000.0, "MoneyView"), ("2026-09-16", 25500.0, "QuickCash"),
               ("2026-09-23", 10000.0, "Navi")]
    for d, amt, lender in payouts:
        mid = g.sms(f"{d}T13:00:00", "SBIINB", f"Rs.{amt:,.2f} credited to A/c XX2211 from {lender.upper()} loan disbursal. -SBI", "bank", "SBI",
                    event_type="transaction", direction="credit", facts={"amt_transaction": f"{amt:,.2f}"})
        g.txn(mid, f"{d}T13:00:00", amt, "credit", "loan disbursal received", "Debt", lender, "2211", "SBI", role="lender")
    for d in ("2026-06-04", "2026-07-05", "2026-08-04", "2026-09-05"):
        mid = g.sms(f"{d}T07:00:00", "SBIINB", "Rs.2,595.00 debited from A/c XX2211 for IDFC FIRST loan EMI. -SBI", "bank", "SBI",
                    event_type="transaction", direction="debit", facts={"amt_transaction": "2,595.00"})
        g.txn(mid, f"{d}T07:00:00", 2595.0, "debit", "consumer durable EMI", "Debt", "IDFC First", "2211", "SBI", role="lender")
    sep_rep = 1  # the IDFC EMI on 5 Sep is one of the 26
    lenders = ["KreditBee", "MoneyView", "Navi", "Ram Fincorp", "QuickCash"]
    day = 1
    while sep_rep < 26:
        lender = lenders[sep_rep % len(lenders)]
        amt = 1000.0 + 150.0 * sep_rep
        d = f"2026-09-{day:02d}"
        mid = g.sms(f"{d}T19:00:00", "SBIINB", f"Rs.{amt:,.2f} debited from A/c XX2211 to {lender.upper()} repayment. -SBI", "bank", "SBI",
                    event_type="transaction", direction="debit", facts={"amt_transaction": f"{amt:,.2f}"})
        g.txn(mid, f"{d}T19:00:00", amt, "debit", "short-term / app loan repayment", "Debt", lender, "2211", "SBI", role="lender")
        sep_rep += 1
        day = day % 28 + 1
    for i in range(10):
        d = f"2026-08-{3 + i * 2:02d}"
        mid = g.sms(f"{d}T19:00:00", "SBIINB", f"Rs.{1200 + 100 * i:,.2f} debited from A/c XX2211 to NAVI repayment. -SBI", "bank", "SBI",
                    event_type="transaction", direction="debit", facts={"amt_transaction": f"{1200 + 100 * i:,.2f}"})
        g.txn(mid, f"{d}T19:00:00", float(1200 + 100 * i), "debit", "short-term / app loan repayment", "Debt", "Navi", "2211", "SBI", role="lender")
    # ---- balance shortfall
    g.sms("2026-10-02T09:00:00", "SBIINB", "Avl bal in A/c XX2211 is Rs.2,104.83 on 02-10-2026. -SBI", "bank", "SBI",
          event_type="balance", facts={"avl_bal": "2,104.83"})
    g.sms("2026-10-03T09:00:00", "BAJAJF", "EMI of Rs.4,597 for loan ending 7781 is due on 05-10-2026. Keep balance in your account.",
          "lender_nbfc", "Bajaj Finance", event_type="transaction", direction="debit", facts={"amt_emi": "4,597"}, event="upcoming_debit")
    # ---- offers: unknown-sender promos and a lender gold-loan promo
    for i in range(5):
        g.sms(f"2026-0{4 + i}-12T11:00:00", "OFFERZ", "Get a gold loan at just 0.9% a month! Apply now.", None, None, cls="offer")
    for i in range(3):
        g.sms(f"2026-0{5 + i}-14T11:00:00", "MUTHFN", "Gold loan at 0.83% p.m. Visit your nearest branch.", "lender_nbfc", "Muthoot Finance",
              cls="offer", event_type="offer")
    # ---- masking: personal names, a phone, a 12-digit account number
    mid = g.sms("2026-07-14T20:00:00", "SBIINB", "Rs.2,000.00 received from Ravi Kumar (9876543210) to A/c 123456789012. -SBI", "bank", "SBI",
                event_type="transaction", direction="credit", facts={"amt_transaction": "2,000.00"})
    g.txn(mid, "2026-07-14T20:00:00", 2000.0, "credit", "transfers from people (unknown purpose)", "Transfers", "P1", "2211", "SBI", role="person",
          party="Ravi Kumar")
    # ---- the last SMS (clock)
    g.sms(f"{SMS_END}T21:00:00", "AIRTEL", "Recharge reminder: your Airtel plan expires in 3 days.", "telecom", "Airtel", event_type="alert")
    # ---- emails (to 4 Nov)
    g.email("2026-10-02T16:00:00", "finagle.example.in", "No Dues Certificate - loan ending 5521",
                 "Dear customer, your Finagle personal loan account ending 5521 is closed. This is your No Dues Certificate. "
                 "Call Sunita Devi on 9123456780 for queries.", institution="Finagle", message_id="nodues-5521")
    g.email("2026-10-20T10:00:00", "quickcash.example.in", "Loan credited",
            "Your loan of Rs.25,500 has been credited. Repay Rs.36,300 on 10-11-2026 (21 days). ", institution="QuickCash",
            facts={"amt_received": "25,500", "amt_repay": "36,300"}, message_id="qc-loan-1")
    g.email("2026-11-04T08:00:00", "news.example.com", "Your weekly digest", "Top stories this week.", cls="marketing", message_id="digest-44")
    g.email("2026-10-08T07:00:00", "hdfcbank.example.in", "Your account statement", "Statement attached (password protected).",
                   cls="none", message_id="stmt-0901")

    p = lambda *a: os.path.join(folder, *a)
    for d in ("n3", "n4", "n5", "n6/text", "n7", "n8", "n9", "_private"):
        os.makedirs(p(d), exist_ok=True)
    msgs = sorted(g.msgs, key=lambda m: m["ts_iso"])
    w = lambda path, rows: open(p(path), "w").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    w("n3/messages.jsonl", msgs)
    json.dump(dict(sms=dict(raw=g.n_sms + 1, copies_removed=1, clean=g.n_sms, repeats_kept=0, adds_up=True),
                   email=dict(raw=4, copies_same_message_id=0, clean=4)), open(p("n3/dedupe_report.json"), "w"))
    json.dump(dict(self_anchor="SELF", people=[dict(code="SELF", relation="self"), dict(code="H1", relation="family")]),
              open(p("n3/identity_summary.json"), "w"))
    w("n4/labelled_messages.jsonl", g.labels)
    w("n5/ledger.jsonl", g.ledger)
    w("n5/events.jsonl", g.events)
    json.dump({"SBI|2211": dict(institution="SBI", last4="2211", owner="SELF", types=["bank_account"]),
               "HDFC Bank|3301": dict(institution="HDFC Bank", last4="3301", owner="SELF", types=["bank_account"])},
              open(p("n5/accounts.json"), "w"))
    w("n7/ledger_categorised.jsonl", g.cat)
    # documents: the no-dues PDF (2 pages) and a locked statement
    json.dump([dict(doc_id="D001", email="nodues-5521", file="attachments/nodues_5521.pdf", sha1="a1b2c3d4e5f60718", pages=2,
                    locked=False, kind="loan_document", subtype="loan closure", issuer_hint="Finagle", grade="to_extract"),
               dict(doc_id="D002", email="stmt-0901", file="attachments/statement_sep.pdf", sha1="ffee00112233aabb", pages=None,
                    locked=True, kind="locked", grade="unreadable")], open(p("n6/documents.json"), "w"))
    open(p("n6/text/D001.txt"), "w").write(
        "FINAGLE FINANCE\nNO DUES CERTIFICATE\nLoan account ending 5521 has been closed on 02-10-2026.\n\f"
        "Total amount repaid Rs. 48,200. No amount is outstanding.\n")
    # bureau
    json.dump(dict(node="N8", part="bureau", report=dict(bureau="CIBIL", as_of="2026-11-02 10:00", score=661, summary_as_reported={}),
                   accounts=[
                       dict(lender="Ram Fincorp", type="Personal Loan", last4="4417", status="Active", opened="2026-06-14", closed="no data",
                            sanctioned=30000, credit_limit="no data", outstanding=22836, overdue=22836, emi=5709, max_dpd=60,
                            last_payment="2026-07-10", date_reported="2026-10-31"),
                       dict(lender="IDFC First", type="Consumer Loan", last4="2953", status="Active", opened="2025-12-04", closed="no data",
                            sanctioned=31140, credit_limit="no data", outstanding=5190, overdue=10399, emi=2595, max_dpd=30,
                            last_payment="2026-09-05", date_reported="2026-10-31"),
                       dict(lender="Finagle", type="Personal Loan", last4="5521", status="Closed", opened="2025-11-20", closed="2026-10-02",
                            sanctioned=40000, credit_limit="no data", outstanding=0, overdue=0, emi=4820, max_dpd=0,
                            last_payment="2026-10-01", date_reported="2026-10-31"),
                       dict(lender="HDFC Bank", type="Credit Card", last4="8812", status="Active", opened="2024-03-01", closed="no data",
                            sanctioned="no data", credit_limit=50000, outstanding=31000, overdue=0, emi="no data", max_dpd=0,
                            last_payment="2026-10-15", date_reported="2026-10-31")],
                   score_history=[dict(bureau="CIBIL", at="2026-08-01", score=708), dict(bureau="CIBIL", at="2026-11-02", score=661)]),
              open(p("n8/bureau.json"), "w"))
    json.dump(dict(bills=[dict(lender="UPPCL", type="electricity", account="7781200345", amount="1,840", due="2026-11-12",
                               bill_date="2026-10-28", fetched="2026-10-29 09:00")],
                   fetch_failures={}, subscription=dict(product="GoodScore", plan="monthly", status="active", amount=99, successful_payments=6)),
              open(p("n8/app_data.json"), "w"))
    json.dump(dict(loans=[]), open(p("n8/loans.json"), "w"))
    json.dump(profile(), open(p("n9/profile_v1.1.json"), "w"), indent=1)
    from smart_human.pipeline.nodes.n9_render import _Page
    page = _Page().render(profile(), folder)
    open(p("n9/profile_v1.1.md"), "w").write("\n".join(page) + "\n")
    json.dump({"Ravi Kumar": "P1"}, open(p("_private/party_codes.json"), "w"))
    json.dump(dict(people=[dict(names=["Sunita Devi"]), dict(names=["Ravi Kumar"])]), open(p("_private/identity.json"), "w"))
    json.dump(dict(made_up=True, **EXPECTED), open(p("_fixture.json"), "w"), indent=1)
    return folder


def env(value, as_of="2026-11-02", evidence=None, trust="single", how="", unit="INR"):
    return dict(value=value, unit=unit, as_of=as_of, period=None, source="n8", evidence=evidence or [], trust=trust, how=how, note=None)


def profile():
    note = ("Repayments seen by SMS are linked by last 4 digits and EMI; the bureau line and the lender's own messages agree on "
            "the EMI. Months with no repayment message are listed under gaps. ") * 8
    loans = [dict(lender=f"Lender {i}", type="personal loan", last4=f"{1000 + i}", status="active" if i % 3 else "closed",
                  emi=env(1000 + 100 * i), outstanding=env(5000 + 1000 * i), note=note) for i in range(12)]
    loans[0].update(lender="Ram Fincorp", last4="4417", overdue=env(22836, evidence=["bureau:cibil-2026-11-02/ram-fincorp-4417-0"]))
    empty_buckets = {b: env(0) for b in (
        "in: income", "in: transfer/cash", "in: unknown counterparty", "out: loan repayment",
        "out: people/unknown-merchant", "out: spending", "out: transfer/cash", "out: unknown counterparty")}
    return dict(
        contract="v1.1", user=USER, built_at="2026-11-04", window=dict(first="2025-10", last="2026-10"),
        identity=dict(self_anchor=dict(step=1, grade="proven", checks=["fixture"]),
                      household=[dict(code="SELF", relation="self", accounts=["2211"], messages=120)]),
        accounts={"SBI|2211": dict(institution="SBI", last4="2211", owner="SELF", types=["bank_account"],
                                   first_balance=2104.83, first_balance_at="2025-10-02", last_balance=2104.83,
                                   last_balance_at="2026-10-02", note="statement account 123456789012, helpline 9876543210, nominee Ravi Kumar")},
        credit=dict(report=dict(bureau="CIBIL", as_of="2026-11-02", score=661)),
        loans=dict(loans=loans),
        cards=[dict(card="HDFC Bank Credit Card XX8812", status="Active", limit=env(50000), balance=env(31000),
                    credit_limit=env(50000), outstanding=env(31000), utilisation=env(62, unit="%"))],
        cashflow={m: dict(money_in_read=env(32000, as_of=f"{m}-28"), money_out_read=env(30000 + 500 * i, as_of=f"{m}-28"),
                          unexplained_in=env(0), unexplained_out=env(0), buckets=dict(empty_buckets))
                  for i, m in enumerate(months("2025-10", 13))},
        income=dict(salary=env(32000, as_of="2026-08-01", evidence=["txn:L00003"]), salary_median=env(32000)),
        obligations=dict(loan_emis_total=env(0)), spending=dict(by_category={}, total=env(0)),
        commitments=[dict(item="IDFC First consumer loan ..2953", kind="loan", amount=env(2595), emi=env(2595))],
        open_questions=[], changes=[], holdings={}, policies=[], ratios={}, app_data={},
        holder_details=dict(employer=env("ACME PVT LTD", unit=None), vehicle=None))


if __name__ == "__main__":
    print(make(sys.argv[1] if len(sys.argv) > 1 else "/tmp/TEST01"))
