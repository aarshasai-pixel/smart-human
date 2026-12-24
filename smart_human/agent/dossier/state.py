"""Current state, built by code before any model reads the profile (v2.2).

A profile holds several dated figures for one account (an overdue from July, a bill fetched in November,
a bureau row from October) and several scores. A model reading them side by side quotes whichever it meets
first. This module picks the LATEST dated figure per account and per score, marks closed accounts, and states
where the data window ends, so the dossier can lead with one "current state" block and the checker can
reject claims that quote superseded figures.
"""
import re
from datetime import date

from .facts import numbers_in, parse_date

LOAN_SECTIONS = ("loans_and_cards",)
STATUS = re.compile(r"(?i)^(status|account status)$")
CLOSED_DATE = re.compile(r"(?i)^(closed|date closed|closed on|closure date)$")
OVERDUE = re.compile(r"(?i)overdue")
BILL = re.compile(r"(?i)latest bill|bill fetched|amount due|total due")
OUTSTANDING = re.compile(r"(?i)^(outstanding|principal outstanding|current balance|balance)$")
EMI = re.compile(r"(?i)^(emi|emi amount|instal+ment|instal+ment amount)$")
SCORE_FIELD = re.compile(r"(?i)^score\b|\bscore, report\b|^credit score$|^bureau score$")
PERIOD = re.compile(r"(20\d\d-\d\d-\d\d)\s+to\s+(20\d\d-\d\d-\d\d)")
DUE = re.compile(r"(?i)due\s+(20\d\d-\d\d-\d\d)")
TAIL = re.compile(r"(?:\.\.|XX|xx)(\w{4})\b")
WINDOW_SECTIONS = ("sources_and_coverage", "spending", "cash_flow_by_month", "obligations", "income",
                   "accounts_and_balances", "credit_seeking")


def _d(r):
    return parse_date(r.get("as_of")) or date.min


def _is_closed(value):
    # only a plain "Closed": a settled or written-off account can still carry a balance and a mark to clear
    return bool(re.search(r"(?i)^\s*closed\b", str(value))) and not re.search(r"(?i)settled|written", str(value))


class State:
    def __init__(self, facts, derived):
        self.facts = facts
        self.accounts = {}          # item -> dict
        self.item_of = {}           # fid -> item (loan accounts only)
        self.scores = []            # (date, value, fid, source item)
        self.data_end = None
        self._build(derived)

    # ---------------- build ----------------
    def _build(self, derived):
        # the data window: the latest period end in the summary sections (ledger rows carry their own short periods)
        ends, ends_any = [], []
        for r in self.facts.rows:
            m = PERIOD.search(r.get("period") or "")
            e = parse_date(m.group(2)) if m else None
            if e:
                ends_any.append(e)
                if r["section"] in WINDOW_SECTIONS:
                    ends.append(e)
        if ends or ends_any:
            self.data_end = max(ends or ends_any)

        for (section, item), rows in self.facts.entities.items():
            if section == "credit_picture" or "score" in item.lower():
                for r in rows:
                    if SCORE_FIELD.search(r["field"]) and r["number"] and 300 <= r["number"] <= 900 and parse_date(r["as_of"]):
                        self.scores.append((_d(r), r["number"], r["fid"], item))
            if section not in LOAN_SECTIONS:
                continue
            a = {"item": item, "fids": [r["fid"] for r in rows]}
            for r in rows:
                self.item_of[r["fid"]] = item
            st = [r for r in rows if STATUS.match(r["field"].strip())]
            if st:
                last = max(st, key=_d)
                a["status"] = (str(last["value"]), last["fid"], last["as_of"])
            cl = [r for r in rows if CLOSED_DATE.match(r["field"].strip()) and parse_date(r["value"])]
            if cl:
                a["closed_on"] = (str(cl[0]["value"]), cl[0]["fid"])
            # a closed date alone is not enough when the latest status says settled / written off / active
            a["closed"] = bool(st and _is_closed(a["status"][0])) or bool(cl and not st)
            ov = [r for r in rows if OVERDUE.search(r["field"]) and not re.search(r"(?i)notice|reminder|count", r["field"])]
            ov = [r for r in ov if parse_date(r["as_of"])]
            if ov:
                ov.sort(key=_d)
                a["overdue_rows"] = [(_d(r), max(numbers_in(r["value"]) or [r["number"] or 0]), r["fid"]) for r in ov]
            bills = [r for r in rows if BILL.search(r["field"])]
            if bills:
                b = max(bills, key=_d)
                due = DUE.search(str(b["value"]))
                a["bill"] = (str(b["value"])[:80], b["fid"], b["as_of"], parse_date(due.group(1)) if due else None)
            for key, pat in (("outstanding", OUTSTANDING), ("emi", EMI)):
                hits = [r for r in rows if pat.match(r["field"].strip()) and r["number"] is not None]
                if hits:
                    h = max(hits, key=_d)
                    a[key] = (h["number"], h["fid"], h["as_of"])
            self.accounts[item] = a
        for d in derived.rows:
            if d["name"].startswith("implied annual rate") and d["entity"] in self.accounts:
                self.accounts[d["entity"]].setdefault("rate", (d["value"], d["did"]))
        self.scores.sort()

    # ---------------- reads used by the checker ----------------
    def latest_score(self):
        return self.scores[-1] if self.scores else None

    def latest_overdue(self, item):
        """(date, amount, fid) of the newest overdue figure, counting a newer bill with a past due date as unpaid."""
        a = self.accounts.get(item) or {}
        rows = a.get("overdue_rows") or []
        return rows[-1] if rows else None

    # ---------------- text for the dossier ----------------
    def block(self, today=None):
        out = ["## Current state (built by code: the LATEST dated figure wins; older figures are history)", ""]
        if self.data_end:
            out.append(f"- Data window: messages, statements and ledgers run to {self.data_end.isoformat()}. "
                       f"Nothing after {self.data_end.isoformat()} is in the data: a missing payment, SMS, EMI or credit "
                       f"after that date proves nothing. Bureau rows and fetched bills can be newer: use their own dates.")
        if self.scores:
            hist = "; ".join(f"{v:g} ({d.isoformat()}, {fid})" for d, v, fid, _ in self.scores[-8:])
            d, v, fid, _ = self.scores[-1]
            out.append(f"- Credit score: LATEST {v:g} on {d.isoformat()} ({fid}). History, oldest first: {hist}. "
                       f"Quote the latest; an older score is only for showing the trend.")
        open_lines, closed_recent, closed_old = [], [], []
        for label, a in self.grouped():
            if a.get("closed"):
                when = a.get("closed_on")
                cd = parse_date(when[0]) if when else None
                txt = f"{label}: CLOSED" + (f" on {when[0]} ({when[1]})" if when else f" (status {a['status'][0]}, {a['status'][1]})")
                if cd and (self.facts.report_date - cd).days > 400:
                    closed_old.append(f"{label} ({when[0][:7]})")
                else:
                    closed_recent.append(f"- {txt}. No EMIs remain: never call it active, upcoming or 'scheduled to close'.")
                continue
            bits = []
            if a.get("status"):
                bits.append(f"status {a['status'][0]} ({a['status'][1]}, {a['status'][2] or 'no date'})")
            if a.get("outstanding"):
                v, fid, asof = a["outstanding"]
                bits.append(f"outstanding {v:,.2f} ({fid}, {asof or 'no date'})")
            if a.get("emi"):
                v, fid, asof = a["emi"]
                bits.append(f"EMI {v:,.2f} ({fid})")
            if a.get("rate"):
                bits.append(f"implied rate {a['rate'][0]:.2f}% ({a['rate'][1]})")
            rows = a.get("overdue_rows") or []
            if rows:
                d, v, fid = rows[-1]
                txt = f"latest overdue {v:,.2f} on {d.isoformat()} ({fid})"
                older = [f"{x[1]:,.2f} on {x[0].isoformat()} ({x[2]})" for x in rows[:-1] if x[1] != v][-2:]
                if older:
                    txt += f" [older, superseded: {'; '.join(older)}]"
                if v == 0:
                    txt += " = CURRENT, nothing overdue as of that date"
                bits.append(txt)
            if a.get("bill"):
                val, fid, asof, due = a["bill"]
                flag = ""
                if due and today and due < today:
                    flag = " (due date has PASSED: check it was paid)"
                elif due and today:
                    flag = " (due date still ahead)"
                bits.append(f"latest bill {val} ({fid}, fetched {asof})" + flag)
            if a.get("also"):
                bits.append(f"same account also in: {'; '.join(a['also'][:3])}")
            if bits:
                open_lines.append(f"- {label}: " + "; ".join(bits))
        if open_lines:
            out += ["", "Open loans and cards (one line per account; bureau rows and lender letters merged by account number):"] + open_lines
        if closed_recent:
            # many closed accounts of one product (a run of gold loans) collapse into one line
            byprod = {}
            for line in closed_recent:
                prod = TAIL.sub("", line.split(": CLOSED")[0][2:]).strip()
                byprod.setdefault(prod, []).append(line)
            lines = []
            for prod, ls in byprod.items():
                if len(ls) <= 3:
                    lines += ls
                    continue
                tails = [m.group(0) for m in (TAIL.search(x) for x in ls) if m]
                dates = sorted(re.findall(r"CLOSED on (20\d\d-\d\d-\d\d)", " ".join(ls)))
                lines.append(f"- {prod}: {len(ls)} accounts CLOSED" + (f" between {dates[0]} and {dates[-1]}" if dates else "") +
                             f" ({', '.join(tails[:30])}). None of them is live: never call them active, pledged or due.")
            out += ["", "Closed in the last ~13 months:"] + lines
        if closed_old:
            out += ["", f"Closed earlier ({len(closed_old)}; history only): " + ", ".join(closed_old[:40]) +
                    (" …" if len(closed_old) > 40 else "")]
        return "\n".join(out) + "\n"

    def grouped(self):
        """Accounts merged by their tail (..4613 / XX2154): a bureau row and the lender's letters for one loan become
        one entry whose figures are the latest dated across all of them. Items without a tail stay as they are."""
        groups = {}
        for item, a in self.accounts.items():
            m = TAIL.search(item)
            key = m.group(1).upper() if m else item
            groups.setdefault(key, []).append((item, a))
        out = []
        for key, members in groups.items():
            if len(members) == 1:
                out.append(members[0])
                continue
            # the member with a status (the bureau row) names the account; others are letters / messages
            members.sort(key=lambda x: (0 if x[1].get("status") else 1, x[0]))
            label, base = members[0]
            merged = dict(base)
            merged["also"] = []
            for item, a in members[1:]:
                for k in ("outstanding", "emi", "bill"):
                    if a.get(k) and (not merged.get(k) or (parse_date(a[k][2]) or date.min) > (parse_date(merged[k][2]) or date.min)):
                        merged[k] = a[k]
                if a.get("overdue_rows"):
                    merged["overdue_rows"] = sorted((merged.get("overdue_rows") or []) + a["overdue_rows"])
                if a.get("rate") and not merged.get("rate"):
                    merged["rate"] = a["rate"]
                when = max((parse_date(self.facts.get(f)["as_of"]) or date.min for f in a["fids"]), default=date.min)
                merged["also"].append(f"{item[:45]} ({when.isoformat() if when != date.min else 'no date'})")
            out.append((label, merged))
        return out
