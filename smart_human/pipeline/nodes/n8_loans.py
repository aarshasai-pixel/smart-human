"""N8 part 2: the loan dossier. One record per real loan or card, linking every source (decision N8, 23 Nov).

Node: run(ctx) reads and writes under ctx.run_dir.
Reads  n8/bureau.json, n7/ledger_categorised.jsonl (repayments), n5/events.jsonl (dues, mandates, notices), n4/labelled_messages.jsonl
       (lender messages and loan facts, incl. off-bureau society positions), n6/doc_facts.json (letters, certificates, statements)
Writes n8/loans.json: per loan: bureau account, lender messages, documents, repayments seen, EMI, status line, links with reasons;
       off-bureau loans; silent bureau loans; unlinked loan signals; n8/coverage.json
Links and their reasons: (1) same loan or card number, last 4 (or last 3 where the message masks more); (2) same lender and an
EMI equal to the bureau EMI; (3) for cards, the statement's card number vs bureau card with the same issuer, total due vs
reported balance. Each link records its reason; nothing is linked on lender name alone.
"""
import collections
import json
import os
import re
from datetime import datetime

from smart_human.pipeline.context import NodeContext

# SMS template libraries read for the off-bureau loan heads, in priority order (the first holder of a template id wins);
# the run's own one-off templates (n4/one_off_templates.jsonl) take the third place.
TEMPLATE_LIBRARIES = ("data/smart-human/templates/library/templates_rc1.9.jsonl",
                      "data/smart-human/templates/library/templates_learned_v1.jsonl")
TEAM_TEMPLATES = "data/smart-human/templates/library/templates_team_v1.jsonl"

norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
digits = lambda s: re.sub(r"\D", "", str(s or ""))


def _json(R, *p):
    return json.load(open(os.path.join(R, *p)))


def _jsonl(R, *p):
    return [json.loads(l) for l in open(os.path.join(R, *p))] if os.path.exists(os.path.join(R, *p)) else []


def same_lender(a, b):
    """Two writings of one lender: one inside the other, or the first 7 letters agree ('bajajfinance' / 'bajajfinserv'). Five
    letters were too few: 'bajaj finance' and 'bajaj allianz', 'aditya birla finance' and 'aditya birla health' are different."""
    a, b = norm(a), norm(b)
    return bool(a and b) and ((len(a) >= 4 and a in b) or (len(b) >= 4 and b in a) or (len(a) >= 7 and len(b) >= 7 and a[:7] == b[:7]))


def _sd(v):
    """Statement date as YYYY-MM-DD for ordering, from the usual printed forms."""
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d %b %Y", "%d %B %Y", "%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%d-%b-%y", "%d/%m/%y"):
        try:
            return datetime.strptime(str(v).strip(), fmt).strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            pass
    return None


def _d(v):
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d %B %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(v).strip(), fmt)
        except (ValueError, TypeError):
            pass
    return None


def _n(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _bureau_loans(bureau):
    """One record per bureau account."""
    loans = []
    for acc in bureau["accounts"]:
        rec = dict(key=f"{acc['lender']}|{acc['type']}|XX{acc['last4']}", lender=acc["lender"], type=acc["type"], last4=acc["last4"],
                   status=acc["status"], emi_bureau=acc["emi"], outstanding=acc["outstanding"], opened=acc["opened"], closed=acc["closed"],
                   links=[], repayments=[], messages=[], documents=[])
        loans.append(rec)
    return loans


def _link_repayments(loans, cat):
    """Repayments (N7 rows to a lender) -> the loan with the same lender and EMI."""
    for r in cat:
        if r["group"] != "Debt" or r["direction"] != "debit" or r["category"] == "credit card bill payment":
            continue
        cands = [l for l in loans if same_lender(l["lender"], r.get("evidence") or r.get("counterparty"))]
        by_emi = [l for l in cands if isinstance(l["emi_bureau"], (int, float)) and abs(l["emi_bureau"] - r["amount"]) < 1]
        pick = by_emi[0] if len(by_emi) == 1 else None
        reason = "same lender and EMI"
        if not pick and not by_emi:
            # the bureau did not report an EMI ('no data'): a repayment to a lender with exactly one open loan, opened before the
            # payment, and no EMI to compare against, is that loan's repayment
            open_ = [l for l in cands if str(l["status"]).lower() == "active" and not isinstance(l["emi_bureau"], (int, float))
                     and (not re.match(r"\d{4}-", str(l.get("opened") or "")) or str(l["opened"])[:10] <= r["ts"][:10])]
            if len(open_) == 1 and len([l for l in cands if str(l["status"]).lower() == "active"]) == 1:
                pick, reason = open_[0], "same lender, its only open loan; bureau reports no EMI"
        if pick:
            pick["repayments"].append(dict(row=r["row_id"], ts=r["ts"][:10], amount=r["amount"], grade=r["grade"], reason=reason))


def _link_messages(loans, lab):
    """Lender messages with a loan or card number. Returns the messages that fit more than one loan."""
    ambiguous_messages = []
    for mid, m in lab.items():
        if m["kind"] not in ("sms", "email") or not m.get("facts"):  # lender emails read by code carry the same facts as SMS
            continue
        nums = [digits(v) for k, v in m["facts"].items() if k.split("__")[-1] in ("account_number",) and digits(v)]
        if not nums:
            continue
        # 4 digits must equal the loan's last 4; a 3-digit mask may be its tail. One message goes to one loan: two loans of the same
        # lender whose numbers both fit ('XX5123' / 'XX0123' for '123') leave it unlinked and listed as ambiguous
        hits = [l for l in loans if same_lender(l["lender"], m.get("institution") or m["sender_entity"])
                and any((len(n) >= 4 and n[-4:] == str(l["last4"])) or (len(n) == 3 and str(l["last4"]).endswith(n)) for n in nums)]
        if len(hits) == 1:
            hits[0]["messages"].append(dict(msg=mid, ts=m["ts_iso"][:10], cls=m["message_class"], template=m["template_id"],
                                            reason="same lender and loan number last digits"))
        elif len(hits) > 1:
            ambiguous_messages.append(dict(msg=mid, loans=[l["key"] for l in hits], reason="loan number fits more than one loan"))
    return ambiguous_messages


def _link_documents(loans, docs):
    """Documents by number and lender; card statements become card candidates. Returns the loan documents whose loan is
    not in the bureau."""
    doc_only = {}  # loan documents whose loan is not in the bureau (taken after the report, or not reported): kept, not dropped
    for did, d in docs.items():
        f = d.get("fields") or {}
        num = digits(f.get("loan_account_last4") or f.get("card_last4")) or re.sub(r"[^A-Za-z0-9]", "", str(f.get("loan_account_last4") or "")).upper()
        issuer = f.get("lender") or f.get("issuer")
        if not num:
            continue
        linked = False
        raw_id = str(f.get("loan_account_last4") or "")
        for l in loans:
            # an alphanumeric loan number ('LYBL') is specific enough alone: a co-lent loan's papers come from the partner lender
            if (l["last4"] == num[-4:] and same_lender(l["lender"], issuer)) or (re.search(r"[A-Za-z]", raw_id) and str(l["last4"]).upper() == raw_id.upper()):
                l["documents"].append(dict(doc=did, kind=d["kind"], subtype=f.get("document_subtype") or d.get("subtype"), reason="same number and lender"))
                linked = True
        if not linked and d["kind"] == "loan_document" and issuer:
            k_ = (norm(issuer)[:12], num[-4:])
            rec_ = doc_only.setdefault(k_, dict(lender=issuer, last4=num[-4:], documents=[], emi=None, sanctioned=None, source="loan document (no bureau account)"))
            rec_["documents"].append(did)
            for fk in ("sanction_date", "tenure_months", "repayment_frequency"):
                rec_[fk] = rec_.get(fk) or f.get(fk)
            if rec_.get("sanction_date") and rec_.get("tenure_months"):
                y_, m_ = map(int, rec_["sanction_date"][:7].split("-"))
                m_ += int(rec_["tenure_months"])
                rec_["schedule_end"] = f"{y_ + (m_ - 1) // 12:04d}-{(m_ - 1) % 12 + 1:02d}"
            for fk, dk in (("current_emi", "emi"), ("emi_amount", "emi"), ("sanctioned_amount", "sanctioned")):
                try:
                    v_ = float(str(f.get(fk)).replace(",", "")) if f.get(fk) not in (None, "") else None
                except ValueError:
                    v_ = None
                rec_[dk] = rec_[dk] or v_
        # cards: statements carry the card number, the bureau carries its own account number -> issuer + balance
        if d["kind"] == "card_statement":
            for l in loans:
                if "card" in str(l["type"]).lower() and same_lender(l["lender"], issuer) and not any(x["doc"] == did for x in l["documents"]):
                    td = f.get("total_amount_due")
                    try:
                        td = float(str(td).replace(",", ""))
                    except (TypeError, ValueError):
                        td = None
                    l.setdefault("card_candidates", []).append(dict(doc=did, card_last4=num[-4:], statement_date=f.get("statement_date"), total_due=td))
    return doc_only


def _link_cards(loans):
    for l in loans:  # a card links to the card number whose latest statement due equals the reported balance
        cc = l.pop("card_candidates", [])
        if not cc:
            continue
        by_card = collections.defaultdict(list)
        for c in cc:
            by_card[c["card_last4"]].append(c)
        hit = [k for k, v in by_card.items() if any(c["total_due"] is not None and isinstance(l["outstanding"], (int, float)) and abs(c["total_due"] - l["outstanding"]) < 1 for c in v)]
        reason = "statement total due equals the reported balance"
        # a reissued card (lost, upgraded, expired): the card number changes and the statements continue, one number after the
        # other with no overlap. One card account; the latest number is the card now.
        reissued = []
        if len(hit) != 1 and len(by_card) > 1:
            spans = sorted(((min(_sd(c["statement_date"]) or "9" for c in v), max(_sd(c["statement_date"]) or "" for c in v), k) for k, v in by_card.items()))
            if all(spans[i][1] < spans[i + 1][0] for i in range(len(spans) - 1)) and all(s[1] for s in spans):
                reissued = [s[2] for s in spans[:-1]]
                by_card = {spans[-1][2]: [c for v in by_card.values() for c in v]}
        if len(hit) != 1 and len(by_card) == 1:
            # balances are read on different dates, so they rarely agree; one card of this issuer in the bureau and one card number
            # across all its statements is the same card
            same_issuer = [l2 for l2 in loans if "card" in str(l2["type"]).lower() and same_lender(l2["lender"], l["lender"])
                           and str(l2["status"]).lower() == str(l["status"]).lower()]
            if len(same_issuer) == 1:
                hit, reason = list(by_card), "the only card of this issuer in the bureau and the only card number in its statements"
        if len(hit) == 1:
            l["card_number_last4"] = hit[0]
            l["links"].append(dict(to=f"card ..{hit[0]} statements", reason=reason))
            l["documents"] += [dict(doc=c["doc"], kind="card_statement", reason=reason) for c in by_card[hit[0]]]
            latest = max(by_card[hit[0]], key=lambda c: _sd(c["statement_date"]) or "")
            l["card_latest_statement"] = latest
            if reissued:
                l["card_numbers_before"] = reissued
                l["links"][-1]["reason"] += f"; earlier card number(s) {', '.join('..' + r for r in reissued)} until the reissue"


def _load_templates(R):
    """The SMS templates by id: the libraries, then the run's one-off templates, then the team library."""
    TPL = {}
    for p in TEMPLATE_LIBRARIES + (os.path.join(R, "n4", "one_off_templates.jsonl"), TEAM_TEMPLATES):
        if os.path.exists(p):
            for l_ in open(p):
                t_ = json.loads(l_)
                TPL.setdefault(t_["template_id"], t_)
    return TPL


def _off_bureau(loans, lab, TPL):
    """Off-bureau loans: loan heads in society/lender position messages with no bureau account."""
    off = collections.defaultdict(dict)
    for mid, m in lab.items():
        if not m.get("facts") or m["message_class"] != "fact":
            continue
        if m["sender_entity"] and any(re.search(r"amt_outstanding", k) for k in m["facts"]) and not any(same_lender(l["lender"], m.get("institution") or "") for l in loans):
            heads, assets = {}, {}
            for spec in (TPL.get(m.get("template_id") or "") or {}).get("facts") or []:
                if spec.get("event_type") == "balance" and spec.get("account_type") != "loan" and spec.get("product_name"):
                    g = next((x for x in spec.get("groups", []) if x.split("__")[-1].startswith("amt_asset")), None)
                    if g and m["facts"].get(g) is not None:
                        assets[spec["product_name"]] = float(str(m["facts"][g]).replace(",", ""))
                if spec.get("account_type") == "loan" and spec.get("event_type") == "balance" and spec.get("product_name"):
                    g = next((x for x in spec.get("groups", []) if x.split("__")[-1].startswith("amt_outstanding")), None)
                    if g and m["facts"].get(g) is not None:
                        heads[spec["product_name"]] = float(str(m["facts"][g]).replace(",", ""))
            if not heads:
                continue  # an outstanding figure with no loan head named (a statement or a notice): not a loan we can state
            off[m.get("institution") or m["sender_entity"]][m["ts_iso"][:7]] = dict(msg=m["msg_id"], ts=m["ts_iso"][:10], heads=heads, total=round(sum(heads.values()), 2), assets=assets)
    return off


def _dossier(loans, docs):
    """Dossier values (what the profile states about each loan, with the source of each value)."""
    for l in loans:
        dv = {}
        letters = [(docs[x["doc"]], x["doc"]) for x in l["documents"] if x["doc"] in docs and x["kind"] == "loan_document"]
        stmts = [(f_, d_) for f_, d_ in letters if (f_.get("fields") or {}).get("principal_outstanding")]
        if stmts:  # the latest lender letter is the authority for the current position
            f_, d_ = max(stmts, key=lambda t: _d((t[0]["fields"].get("as_on_date") or t[0]["fields"].get("letter_date"))) or datetime.min)
            fd = f_["fields"]
            dv["letter"] = dict(doc=d_, as_on=str((_d(fd.get("as_on_date") or fd.get("letter_date")) or datetime.min).date()),
                                principal_outstanding=_n(fd.get("principal_outstanding")), emis_left=_n(fd.get("emis_left")),
                                rate=_n(fd.get("rate_of_interest")), emi=_n(fd.get("current_emi")), paid_in_period=_n(fd.get("total_emis_paid_in_period")),
                                period_from=str((_d(fd.get("period_from")) or datetime.min).date()), period_to=str((_d(fd.get("period_to")) or datetime.min).date()))
            L_ = dv["letter"]
            if L_["emi"] and L_["paid_in_period"]:
                L_["emis_paid_in_period"] = round(L_["paid_in_period"] / L_["emi"], 2)
        cert = [(f_, d_) for f_, d_ in letters if (f_.get("fields") or {}).get("sanctioned_amount")]
        if cert:
            dv["sanctioned"] = dict(value=_n(cert[0][0]["fields"]["sanctioned_amount"]), doc=cert[0][1])
        dv["repayments_seen"] = len(l["repayments"])
        # the same loan's EMI and amount from several sources: compared, never silently picked; values that cannot be true flagged
        emis = {k_: v_ for k_, v_ in (("bureau", l["emi_bureau"]), ("letter", (dv.get("letter") or {}).get("emi")),
                                      ("repayments (most common amount)", collections.Counter(x["amount"] for x in l["repayments"]).most_common(1)[0][0] if l["repayments"] else None))
                if isinstance(v_, (int, float)) and v_ > 0}
        conf = []
        if len(emis) > 1 and max(emis.values()) - min(emis.values()) > max(10, 0.01 * max(emis.values())):
            conf.append(dict(field="emi", values=emis))
        sanc = (dv.get("sanctioned") or {}).get("value")
        chk = []
        emi_ = l["emi_bureau"] if isinstance(l["emi_bureau"], (int, float)) else (dv.get("letter") or {}).get("emi")
        if sanc and emi_ and emi_ >= sanc:
            chk.append(f"EMI {emi_} is not below the sanctioned amount {sanc}")
        if sanc and isinstance(l["outstanding"], (int, float)) and l["outstanding"] > 1.5 * sanc:
            chk.append(f"outstanding {l['outstanding']} is over 1.5x the sanctioned amount {sanc}")
        if isinstance(l["outstanding"], (int, float)) and l["outstanding"] < 0:
            chk.append("negative outstanding")
        # the EMI the profile uses: bureau, else the lender's letter, else a repayment amount seen 2+ times on this loan
        rep_c = collections.Counter(x["amount"] for x in l["repayments"]).most_common(1)
        if isinstance(l["emi_bureau"], (int, float)) and l["emi_bureau"] > 0:
            dv["emi"] = dict(value=l["emi_bureau"], source="bureau")
        elif (dv.get("letter") or {}).get("emi"):
            dv["emi"] = dict(value=dv["letter"]["emi"], source=f"lender letter {dv['letter']['doc']}")
        elif rep_c and rep_c[0][1] >= 2:
            dv["emi"] = dict(value=rep_c[0][0], source=f"repayments: {rep_c[0][1]} payments of this amount (bureau reports no EMI)")
        if conf:
            dv["conflicts"] = conf
        if chk:
            dv["checks_failed"] = chk
        if "card" not in str(l["type"]).lower() and not stmts and str(l["status"]).lower() == "active" and isinstance(l["outstanding"], (int, float)) and l["outstanding"] > 0 and isinstance(l["emi_bureau"], (int, float)) and l["emi_bureau"]:
            dv["emis_left_formula"] = dict(value=round(l["outstanding"] / l["emi_bureau"], 1), how=f"outstanding {l['outstanding']} / EMI {l['emi_bureau']} (ignores interest)")
        l["dossier"] = dv


def _card_emi_plans(loans, docs):
    """Card EMI plans: one plan per (card, kind, booking date) across the card's statements; the latest statement that
    lists it wins."""
    for l in loans:
        if not l.get("card_number_last4"):
            continue
        plans = {}
        for x in l["documents"]:
            d = docs.get(x["doc"]) or {}
            for e in (d.get("fields") or {}).get("emi_lines") or []:
                amt = _n(e.get("original_amount"))
                if amt is None or not e.get("booking_date"):
                    continue  # amortisation lines without an amount belong to a plan already listed
                kind = "Merchant EMI" if re.search(r"merchant", e.get("description") or "", re.I) else "EMI on Call" if re.search(r"on call", e.get("description") or "", re.I) else (e.get("description") or "EMI")
                k = (kind, e["booking_date"], amt)
                sd = _d(d["fields"].get("statement_date")) or datetime.min
                if k not in plans or sd > plans[k]["_sd"]:
                    plans[k] = dict(kind=kind, booked=e["booking_date"], amount=amt, tenure=e.get("tenure_months"), instalment=_n(e.get("monthly_instalment")),
                                    latest_statement=x["doc"], _sd=sd)
        l["card_emi_plans"] = [{k: v for k, v in p_.items() if k != "_sd"} for p_ in sorted(plans.values(), key=lambda p_: p_["_sd"])]


def _lender_emis(cat):
    """Repayments to a lender grouped by amount (a lender may run several loans; an amount seen twice or more is an EMI)."""
    by_lender = collections.defaultdict(lambda: collections.defaultdict(list))
    for r in cat:
        if r["group"] == "Debt" and r["direction"] == "debit" and r["category"] != "credit card bill payment" and r["role"] == "lender":
            # the bureau lender when code matched one; otherwise the name in the bank row (an LLM's evidence note is not a name)
            nm_ = r.get("evidence") if str(r.get("step", "")).startswith("1 code: bureau lender") else (r.get("counterparty") or r.get("evidence"))
            by_lender[nm_][r["amount"]].append(dict(row=r["row_id"], ts=r["ts"][:10]))
    lender_emis = []
    for ln, amts in by_lender.items():
        emis = {a: v for a, v in amts.items() if len(v) >= 2}
        other = [dict(amount=a, **x) for a, v in amts.items() if len(v) < 2 for x in v]
        lender_emis.append(dict(lender=ln, emis=[dict(amount=a, debits=len(v), rows=v) for a, v in sorted(emis.items())], other_debits=other))
    return lender_emis


def _status_lines(loans):
    for l in loans:
        n = len(l["repayments"])
        parts = []
        if l["messages"] or l["repayments"] or l["documents"]:
            parts.append(f"{n} repayments seen" if n else "no repayments seen")
            if l["documents"]:
                parts.append(f"{len(l['documents'])} documents")
            if l["messages"]:
                parts.append(f"{len(l['messages'])} lender messages")
        l["status_line"] = "; ".join(parts) or "no messages or documents"


def _off_bureau_out(off):
    off_out = []
    for k, v in off.items():
        ms = sorted(v)
        first, last = v[ms[0]], v[ms[-1]]
        n_ = len(ms) - 1
        red = {h: round((first["heads"][h] - last["heads"].get(h, 0)) / n_) for h in first["heads"]} if n_ else {}
        # a head stuck at a token amount (no movement, under 100) is listed but not counted as a running loan
        running = [h for h in last["heads"] if last["heads"][h] >= 100 or red.get(h)]
        asset_change = {h: round((last["assets"].get(h, 0) - first["assets"][h]) / n_) for h in first.get("assets", {})} if n_ else {}
        off_out.append(dict(lender=k, positions=v, monthly_reduction=red, asset_monthly_change=asset_change, latest=dict(month=ms[-1], **last), monthly_reduction_total=round(sum(red.values()), 2),
                            reduction_how=f"(first - last position) / {n_} months, {ms[0]} to {ms[-1]}", running_heads=running,
                            token_heads={h: x for h, x in last["heads"].items() if h not in running}))
    return off_out


def _application_outcomes(bureau, cat, lab):
    """Application outcomes -> the bureau account opened by the same lender within 7 days (the application's result)."""
    outcomes = []
    _w = sorted({r["ts"][:7] for r in cat})  # the SMS window: outcomes are listed for applications inside it
    apps = [m for m in lab.values() if m.get("message_class") == "application_step" and m.get("credit_step") in ("application", "outcome")
            and (not _w or _w[0] <= m["ts_iso"][:7] <= _w[-1]) and len(str(m.get("institution") or "")) >= 4]
    for lender_ in {m.get("institution") for m in apps if m.get("institution")}:
        ms = [m for m in apps if m.get("institution") == lender_]
        for acc_ in bureau["accounts"]:
            try:
                op = datetime.strptime(str(acc_["opened"])[:10], "%Y-%m-%d")
            except ValueError:
                continue
            near = [m for m in ms if abs((datetime.strptime(m["ts_iso"][:10], "%Y-%m-%d") - op).days) <= 7]
            if near and same_lender(acc_["lender"], lender_):
                outcomes.append(dict(month=min(m["ts_iso"][:7] for m in near), lender=lender_, steps=len(near),
                                     result=f"disbursed: Rs {acc_['sanctioned']:,.0f} {str(acc_['type']).lower()} (bureau XX{acc_['last4']})" if isinstance(acc_.get("sanctioned"), (int, float)) else f"account opened {acc_['opened']} (bureau XX{acc_['last4']})",
                                     opened=acc_["opened"], evidence=[m["msg_id"] for m in near][:10]))
        if not any(o["lender"] == lender_ for o in outcomes):
            outcomes.append(dict(month=min(m["ts_iso"][:7] for m in ms), lender=lender_, steps=len(ms), result="no account seen in the bureau (outcome unknown)", evidence=[m["msg_id"] for m in ms][:10]))
    return outcomes


def run(ctx: NodeContext) -> None:
    """Entry point. ctx.run_dir is relative to the working directory (the runner chdirs there)."""
    R = ctx.run_dir
    O = os.path.join(R, "n8")
    bureau = _json(R, "n8", "bureau.json")
    cat = _jsonl(R, "n7", "ledger_categorised.jsonl")
    events = _jsonl(R, "n5", "events.jsonl")  # noqa: F841  (read as before; not used)
    lab = {r["msg_id"]: r for r in _jsonl(R, "n4", "labelled_messages.jsonl")}
    docs = _json(R, "n6", "doc_facts.json") if os.path.exists(os.path.join(R, "n6", "doc_facts.json")) else {}

    loans = _bureau_loans(bureau)
    active = [l for l in loans if str(l["status"]).lower() == "active"]
    _link_repayments(loans, cat)
    ambiguous_messages = _link_messages(loans, lab)
    doc_only = _link_documents(loans, docs)
    _link_cards(loans)
    TPL = _load_templates(R)
    off = _off_bureau(loans, lab, TPL)
    _dossier(loans, docs)
    _card_emi_plans(loans, docs)
    lender_emis = _lender_emis(cat)
    _status_lines(loans)
    silent = [l["key"] for l in active if not (l["messages"] or l["repayments"] or l["documents"] or l.get("card_number_last4"))]
    unlinked = [dict(row=r["row_id"], counterparty=r.get("evidence") or r.get("counterparty"), amount=r["amount"]) for r in cat
                if r["group"] == "Debt" and r["category"] != "credit card bill payment" and r["direction"] == "debit"
                and not any(r["row_id"] == x["row"] for l in loans for x in l["repayments"])]
    off_out = _off_bureau_out(off)
    outcomes = _application_outcomes(bureau, cat, lab)
    out = dict(node="N8", part="loans", loans=loans, off_bureau=off_out, application_outcomes=outcomes, lender_repayments_by_amount=lender_emis,
               silent_bureau_loans=silent, unlinked_repayments=unlinked, loans_not_in_bureau=list(doc_only.values()), ambiguous_messages=ambiguous_messages)
    json.dump(out, open(os.path.join(O, "loans.json"), "w"), indent=1, default=str)
    cov = dict(active=len(active), active_linked=sum(1 for l in active if l["messages"] or l["repayments"] or l["documents"] or l.get("card_number_last4")),
               off_bureau=len(off), silent=len(silent), unlinked_repayments=len(unlinked))
    json.dump(cov, open(os.path.join(O, "coverage.json"), "w"), indent=1)
    print(json.dumps(cov))
    for l in active:
        print(l["key"], "|", l["status_line"], "|", l.get("card_number_last4"), [x["amount"] for x in l["repayments"]][:8])
