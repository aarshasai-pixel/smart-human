"""Derived numbers code works out before any model reads the profile (d001...).

Field names vary across profile versions, so each metric finds its inputs by field-name patterns and
skips an entity that does not have them. Every derived value carries its formula and source fact ids.
"""
import re
from .calc import implied_rate, implied_rate_paid
from .facts import parse_date

PATTERNS = {
    "sanctioned": r"^(sanctioned|sanctioned or limit|sanctioned amount|sanctioned amount \(inr\)|loan amount|amount financed|disbursed amount|disbursed|high credit)$",
    "outstanding": r"^(outstanding|principal outstanding|balance|current balance|outstanding \(.*\))$",
    "emi": r"^(emi|emi amount|instalment|installment|emi \(.*\)|instalment field as printed|instalment amount)$",
    "emis_left": r"^(emis left|emis left \(lender letter\)|remaining tenure|tenure left)$",
    "tenure": r"^(tenure|tenure \(bureau\)|tenure \(months\)|repayment tenure)$",
    "rate": r"^(interest rate \(lender letter\)|interest rate|interest rate \(bureau\)|apr|roi)$",
    "opened": r"^(opened|date opened|open date)$",
    "limit": r"^(credit limit|card limit|limit|high credit|sanctioned)$",
    "status": r"^(status|account status)$",
    "overdue": r"^(overdue amount|overdue|amount overdue)$",
}
CARD = re.compile(r"credit card|\bcard\b", re.I)


NUMERIC_KEYS = ("sanctioned", "outstanding", "emi", "emis_left", "tenure", "rate", "limit")


def _pick(rows, key):
    """The first row whose field matches. For numeric keys a 0 or blank is 'not reported' (a bureau prints
    0.0 for an unknown rate or tenure), so such a row is skipped. The rate prefers the lender letter."""
    pat = re.compile(PATTERNS[key], re.I)
    hits = [r for r in rows if pat.match(r["field"].strip().lower())]
    if key == "rate":
        hits.sort(key=lambda r: 0 if "lender letter" in r["field"].lower() else 1)
    for r in hits:
        if key in NUMERIC_KEYS and key != "outstanding" and not r["number"]:
            continue
        return r
    return None


def _lender(item):
    """A loose lender key from the item name: the words before the product word, lower case."""
    words = re.split(r"\s+", re.sub(r"[^A-Za-z& ]", " ", item).strip().lower())
    stop = {"ltd", "limited", "pvt", "private", "bank", "finance", "financial", "company", "co", "and", "the"}
    key = [w for w in words[:3] if w not in stop]
    return " ".join(key[:2])


def _months_between(a, b):
    return (b.year - a.year) * 12 + (b.month - a.month) + (b.day - a.day) / 30.0


class Derived:
    def __init__(self):
        self.rows = []
        self.by_id = {}

    def add(self, name, entity, value, unit, formula, sources, note=""):
        did = f"d{len(self.rows) + 1:03d}"
        row = {"did": did, "name": name, "entity": entity, "value": round(float(value), 2), "unit": unit,
               "formula": formula, "sources": sources, "note": note}
        self.rows.append(row)
        self.by_id[did] = row
        return row

    def line(self, d):
        return f"{d['did']} {d['name']} = {d['value']:,.2f} {d['unit']} (= {d['formula']}; from {', '.join(d['sources'])}){(' — ' + d['note']) if d['note'] else ''}"


PAYEE = re.compile(r"\b(P\d{3})\b[:\s]+(?:(\d+),\s*)?(\d[\d,]*\.\d{2})(?:\s*\((\d+)\))?")
PREMIUM = re.compile(r"(?i)premium|policy|insurance")


def _person_payments(facts, der):
    """Join payments to people (P###) with the person's EMIs and premiums (v2.2).

    A UPI payment to a person that equals a loan EMI or a premium may be a payment to an agent, not to the
    lender or insurer; a large one-off payment to a person is worth a receipt check. Only payee lists that state
    a count per payee are read, so a one-off is known to be one payment."""
    targets = []                     # (amount, label, fid)
    for (section, item), rows in facts.entities.items():
        if section == "loans_and_cards":
            e = _pick(rows, "emi")
            if e and e["number"] and e["number"] >= 500:
                targets.append((e["number"], f"EMI of {item[:60]}", e["fid"]))
        for r in rows:
            if PREMIUM.search(f"{item} {r['field']}") and r["number"] and r["number"] >= 500 and \
                    re.search(r"(?i)premium|amount", r["field"]):
                targets.append((r["number"], f"{r['field']} of {item[:50]}", r["fid"]))
    seen = set()
    for r in facts.rows:
        if r["section"] not in ("spending", "ledger_and_unexplained", "cash_flow_by_month") or "P" not in str(r["value"]):
            continue
        for m in PAYEE.finditer(str(r["value"])):
            pid, cnt_a, amt, cnt_b = m.group(1), m.group(2), m.group(3), m.group(4)
            count = int(cnt_a or cnt_b or 0)
            total = float(amt.replace(",", ""))
            if not count or pid in seen:
                continue
            per = total / count
            match = next((t for t in targets if abs(per - t[0]) <= max(1.0, 0.01 * t[0])), None)
            if match:
                seen.add(pid)
                der.add("payment to a person equals a loan EMI or premium", pid, per, "INR",
                        f"{r['fid']} ({pid}, {count} payment{'s' if count > 1 else ''}) vs {match[2]}", [r["fid"], match[2]],
                        note=f"matches the {match[1]}; check it reached the lender/insurer (ask for the receipt), "
                             f"not an agent or a fraudster")
            elif count == 1 and total >= 10000:
                seen.add(pid)
                der.add("large one-off payment to a person", pid, total, "INR", f"{r['fid']} ({pid}, 1 payment)", [r["fid"]],
                        note="a single UPI payment to an individual; ask what it was for (a premium, deposit, loan or "
                             "advance?) and whether a receipt or policy exists")


BALANCE = re.compile(r"(?i)^(last stated (available )?balance( \(in window\))?|balance at statement end( \(statement\))?|"
                     r"available balance|closing balance|balance)$")
BAD_MARK = re.compile(r"(?i)written[- ]?off|settled|\bwo\b|suit filed|wilful")


def _cash_and_marks(facts, der, rates):
    """v2.3: two joins a human advisor makes at a glance.
    - the largest stated bank balance next to the dearest loan (move idle cash to costly debt, or note there is no buffer);
    - a clean open card next to written-off / settled accounts (keep it open and clean: it rebuilds the score)."""
    best = None
    for (section, item), rows in facts.entities.items():
        if section != "accounts_and_balances" or any(r["owner_unknown"] for r in rows):
            continue
        for r in rows:
            if BALANCE.match(r["field"].strip()) and r["number"] is not None and r["number"] >= 0:
                if best is None or r["number"] > best[0]:
                    best = (r["number"], item, r)
    dear = max(rates.items(), key=lambda kv: kv[1][0]) if rates else None
    if best and best[0] >= 100000:
        bal, item, r = best
        der.add("large balance sitting in a bank account", item, bal, "INR", r["fid"], [r["fid"]],
                note="if this is not a loan payout, business float or money already committed, the part not needed "
                     "for about 6 months of spend earns more in an FD / sweep-in FD or liquid fund than at a savings "
                     "rate (illustrative: (r_fd_rate − r_savings_account_rate) / 100 × amount a year); ask first")
    if best and dear:
        bal, item, r = best
        rate, src = dear[1]
        if bal >= 25000 and rate >= 10:
            der.add("largest stated bank balance next to the dearest loan", item, bal, "INR",
                    f"{r['fid']} vs {src}", [r["fid"], src],
                    note=f"dearest loan {dear[0][:60]} at {rate:g}%; if this balance is not a loan payout, PF advance or "
                         f"business float, part-prepaying that loan saves about rate × amount a year (keep a buffer)")
        elif bal < 25000:
            der.add("largest stated bank balance (small buffer)", item, bal, "INR", r["fid"], [r["fid"]],
                    note="little cash cover next to loan EMIs: build a small buffer before any prepayment")
    bad, clean = [], []
    for (section, item), rows in facts.entities.items():
        if section != "loans_and_cards":
            continue
        st = _pick(rows, "status")
        txt = " ".join(str(r["value"]) for r in rows if re.search(r"(?i)status", r["field"]))
        dpd = next((r for r in rows if re.match(r"(?i)^max dpd", r["field"]) and r["number"] is not None), None)
        if BAD_MARK.search(txt) or (dpd and dpd["number"] >= 90):
            bad.append((item, (dpd if dpd and dpd["number"] >= 90 else st or rows[0])["fid"]))
            continue
        if not CARD.search(item) or re.search(r"(?i)closed", txt):
            continue
        ov = _pick(rows, "overdue")
        lim = _pick(rows, "limit") or _pick(rows, "sanctioned")
        open_ok = (st and re.search(r"(?i)active|open|current|standard", str(st["value"]))) or (not st and lim)
        if open_ok and (not ov or not ov["number"]) and (not dpd or not dpd["number"]):
            clean.append((item, (st or lim)["fid"]))
    if bad and clean:
        for item, fid in clean:
            der.add("clean open card next to written-off/settled accounts", item, len(bad), "accounts marked",
                    f"{fid} vs {', '.join(f for _, f in bad[:4])}", [fid] + [f for _, f in bad[:4]],
                    note="keep this card open, small spends paid in full: it is the clean line that rebuilds the score; "
                         "closing it would leave only the bad marks")


def compute(facts):
    der = Derived()
    for (section, item), rows in facts.entities.items():
        if section not in ("loans_and_cards", "credit_picture"):
            continue
        s, o, e = _pick(rows, "sanctioned"), _pick(rows, "outstanding"), _pick(rows, "emi")
        left, ten, op, lim = _pick(rows, "emis_left"), _pick(rows, "tenure"), _pick(rows, "opened"), _pick(rows, "limit")
        is_card = bool(CARD.search(item))
        # card utilisation
        limit_row = lim or (s if is_card else None)
        if is_card and limit_row and o and limit_row["number"] and o["number"] is not None and limit_row["number"] > 0:
            der.add("card utilisation", item, 100 * o["number"] / limit_row["number"], "%",
                    f"{o['fid']} / {limit_row['fid']} × 100", [o["fid"], limit_row["fid"]])
            continue
        if not (s and o and s["number"] and o["number"] is not None) or is_card:
            continue
        repaid = s["number"] - o["number"]
        der.add("principal repaid", item, repaid, "INR", f"{s['fid']} − {o['fid']}", [s["fid"], o["fid"]])
        der.add("share of loan still owed", item, 100 * o["number"] / s["number"], "%",
                f"{o['fid']} / {s['fid']} × 100", [o["fid"], s["fid"]])
        opened = parse_date(op["value"]) if op else None
        as_of = parse_date(o["as_of"]) or facts.report_date
        if opened and as_of and as_of > opened:
            m = _months_between(opened, as_of)
            if m >= 1:
                der.add("months since opened", item, m, "months", f"{o['fid']}.as_of − {op['fid']}", [op["fid"], o["fid"]])
                der.add("principal repaid per month", item, repaid / m, "INR/month",
                        f"({s['fid']} − {o['fid']}) / months open", [s["fid"], o["fid"], op["fid"]])
        # implied rate from the EMI
        stated = _pick(rows, "rate")
        if e and e["number"] and not (left and left["number"]) and not (ten and ten["number"]) and opened and as_of and as_of > opened:
            n_paid = int(_months_between(opened, as_of))
            rate = implied_rate_paid(s["number"], e["number"], n_paid, o["number"])
            if rate is not None:
                der.add("implied annual rate (from repayment so far)", item, rate, "%",
                        f"solve: {n_paid} payments of {e['fid']} take {s['fid']} down to {o['fid']}",
                        [s["fid"], e["fid"], o["fid"], op["fid"]],
                        note=("the stated rate is missing or 0" if not stated else f"stated rate {stated['fid']}") +
                        "; approximate: assumes equal EMIs from the month after opening, no fees financed")
        if e and e["number"]:
            if left and left["number"]:
                rate = implied_rate(o["number"], e["number"], left["number"])
                if rate:
                    der.add("implied annual rate (from EMI, balance, EMIs left)", item, rate, "%",
                            f"solve emi({o['fid']}, rate, {left['fid']}) = {e['fid']}", [o["fid"], e["fid"], left["fid"]])
            elif ten and ten["number"]:
                rate = implied_rate(s["number"], e["number"], ten["number"])
                if rate is not None:
                    der.add("implied annual rate (from EMI, sanctioned, tenure)", item, rate, "%",
                            f"solve emi({s['fid']}, rate, {ten['fid']}) = {e['fid']}", [s["fid"], e["fid"], ten["fid"]],
                            note="looks like a no-cost EMI" if rate < 1 else "")
    # the same lender charging different rates on its loans (ask it to reprice the dearer ones)
    rates = {}
    for d in der.rows:
        if d["name"].startswith("implied annual rate") and d["value"] >= 1:
            rates.setdefault(d["entity"], (d["value"], d["did"]))
    for (section, item), rows in facts.entities.items():
        if section != "loans_and_cards" or CARD.search(item):
            continue
        st = _pick(rows, "rate")
        if st and st["number"] and st["number"] >= 1:
            rates[item] = (st["number"], st["fid"])
    by_lender, seen_tail = {}, set()
    for item, (rate, src) in rates.items():
        tail = re.search(r"(?:\.\.|XX)(\w{4})\b", item)
        if tail:                       # one row per account: letters and bureau rows of one loan share the tail
            if tail.group(1) in seen_tail:
                continue
            seen_tail.add(tail.group(1))
        by_lender.setdefault(_lender(item), []).append((rate, item, src))
    for lender, loans in by_lender.items():
        if not lender or len(loans) < 2:
            continue
        low = min(loans)
        for rate, item, src in loans:
            if rate - low[0] >= 0.5:
                rows = facts.entities.get(("loans_and_cards", item)) or []
                o = _pick(rows, "outstanding")
                der.add("rate gap vs the same lender's cheapest loan", item, rate - low[0], "percentage points",
                        f"{src} − {low[2]}", [src, low[2]] + ([o["fid"]] if o else []),
                        note=f"same lender charges {low[0]:g}% on {low[1][:50]}" +
                        (f"; first-year interest gap ≈ {o['number'] * (rate - low[0]) / 100:,.0f} on the outstanding (approx.)" if o and o["number"] else ""))
    _person_payments(facts, der)
    _cash_and_marks(facts, der, rates)
    # totals the model should not add up by hand
    cp =[rows for (sec, _), rows in facts.entities.items() if sec == "credit_picture"]
    for rows in cp:
        lim = next((r for r in rows if re.match(r"card limit total", r["field"], re.I)), None)
        bal = next((r for r in rows if re.match(r"card balance total", r["field"], re.I)), None)
        if lim and bal and lim["number"] and bal["number"] is not None:
            der.add("overall card utilisation", "all cards", 100 * bal["number"] / lim["number"], "%",
                    f"{bal['fid']} / {lim['fid']} × 100", [bal["fid"], lim["fid"]])
    return der
