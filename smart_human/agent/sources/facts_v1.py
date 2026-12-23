"""Adapter for this repo's pipeline output: N3–N8 facts files and the N9 profile (v1.1), read from one user's run folder.

The folder is runs/smart-human/v2/<uid>/ as the nodes write it (or a copy exported from BigQuery with the same paths).
Field mapping: sources/mappings/facts_v1.toml. Nothing here masks: run prep masks before anything reaches a tool.
"""
import json
import os
import re
import tomllib
from collections import defaultdict
from functools import cached_property

from smart_human.agent.model import ids
from smart_human.agent.sources.base import DataSource
from smart_human.agent.sources.crosswalk import known_gaps, to_rules_vocab

HERE = os.path.dirname(os.path.abspath(__file__))
MAPPING = os.path.join(HERE, "mappings", "facts_v1.toml")


def _money(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v or ""))
    try:
        return float(m.group(0).replace(",", "")) if m else None
    except ValueError:
        return None


def _fid(x):
    """A fact id as N4/N6 write it: N5 prefixes members with their node ("n4:", "n6:", "api:")."""
    x = str(x)
    return x.split(":", 1)[1] if re.match(r"^(n4|n6|api):", x) else x


def _base(k):
    """Template field names carry group suffixes (amt_transaction__1): the base name."""
    return re.sub(r"__\d+$", "", str(k))


class FactsV1(DataSource):
    name = "facts_v1"

    def __init__(self, folder, user_id, mapping=None):
        self.folder, self.user_id = folder, user_id
        with open(mapping or MAPPING, "rb") as fh:
            self.map = tomllib.load(fh)
        self.files = self.map["files"]
        self.is_fixture = os.path.exists(self._p("fixture_marker"))

    # ---------------------------------------------------------------- file access
    def _p(self, key):
        return os.path.join(self.folder, self.files[key])

    def _json(self, key, default=None):
        p = self._p(key)
        return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else default

    def _jsonl(self, key):
        p = self._p(key)
        return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()] if os.path.exists(p) else []

    def profile_md(self):
        """The rendered profile page (n9/profile_v1.1.md), or None if it is missing.
        Firestore is used only when the run folder has no file and [agent] profile_from_firestore is on."""
        p = self._p("profile_md") if "profile_md" in self.files else os.path.join(self.folder, "n9/profile_v1.1.md")
        if os.path.exists(p):
            return open(p, encoding="utf-8").read()
        return None

    # ---------------------------------------------------------------- raw pieces
    @cached_property
    def _messages(self):
        return self._jsonl("messages")

    @cached_property
    def _labels(self):
        return {r["msg_id"]: r for r in self._jsonl("labels")}

    @cached_property
    def _events_raw(self):
        return self._jsonl("events")

    @cached_property
    def _ledger_raw(self):
        return self._jsonl("ledger")

    @cached_property
    def _categorised(self):
        return {r["row_id"]: r for r in self._jsonl("categorised") if r.get("row_id")}

    @cached_property
    def _party_codes(self):
        return self._json("party_codes", {}) or {}

    @cached_property
    def msg_item_id(self):
        """N3 msg_id -> item id. SMS are numbered in (time, msg_id) order over all SMS, so IDs do not depend on the cut-off."""
        out, seq = {}, 0
        for m in sorted(self._messages, key=lambda m: (m.get("ts_iso") or "", m["msg_id"])):
            if m.get("kind") == "email":
                out[m["msg_id"]] = ids.email_id(self.user_id, m["msg_id"][len("email:"):] if m["msg_id"].startswith("email:") else m["msg_id"])
            else:
                seq += 1
                out[m["msg_id"]] = ids.sms_id(self.user_id, seq)
        return out

    # ---------------------------------------------------------------- items
    def _msg_type(self, m, lab, ev_kind):
        for how in self.map["msg_type"]["order"]:
            if how == "event_kind" and ev_kind:
                return ev_kind
            if how == "template_event_type":
                et = ((lab.get("template_labels") or {}).get("event_type") or "").split("+")[0].strip()
                if et:
                    return et
            if how == "message_class" and lab.get("message_class"):
                return lab["message_class"]
        return None

    @cached_property
    def _counterparty_by_msg(self):
        """Payee or payer per message: from N7's categorised ledger row the message is part of, else the N5 event's party."""
        cp = {}
        for row in self._ledger_raw:
            cat = self._categorised.get(row.get("row_id"), {})
            for mid in row.get("merged_from") or ([row["msg_id"]] if row.get("msg_id") else []):
                if cat.get("counterparty") or cat.get("category"):
                    cp.setdefault(mid, dict(counterparty=cat.get("counterparty"), category=cat.get("category"),
                                            direction=row.get("direction"), group=cat.get("group"), role=cat.get("role"),
                                            payment_mode=row.get("payment_mode") or cat.get("payment_mode")))
        for e in self._events_raw:
            party = (e.get("party") or "").strip()
            if party and e.get("msg_id"):
                cp.setdefault(e["msg_id"], dict(counterparty=self._party_codes.get(party, party), category=None,
                                                direction=e.get("direction"), group=None, role=None,
                                                payment_mode=e.get("payment_mode")))
        return cp

    @cached_property
    def _event_kind_by_msg(self):
        out = {}
        for e in self._events_raw:
            if e.get("msg_id") and e.get("kind"):
                out.setdefault(e["msg_id"], e["kind"])
        return out

    def _message_items(self):
        out = []
        amounts_by_msg = {}
        for row in self._ledger_raw:
            for mid in row.get("merged_from") or ([row["msg_id"]] if row.get("msg_id") else []):
                if row.get("amount") is not None:
                    amounts_by_msg.setdefault(mid, []).append(dict(value=float(row["amount"]), role="transaction"))
        for m in self._messages:
            lab = self._labels.get(m["msg_id"], {})
            ev_kind = self._event_kind_by_msg.get(m["msg_id"])
            amts = []
            for k, v in (lab.get("facts") or {}).items():
                b = _base(k)
                if b.startswith("amt_") or b in ("amount", "balance", "avl_bal", "available_balance"):
                    val = _money(v)
                    if val is not None:
                        amts.append(dict(value=val, role=b))
            if not amts:
                amts = amounts_by_msg.get(m["msg_id"], [])
            n7 = self._counterparty_by_msg.get(m["msg_id"]) or {}
            cp, d = n7.get("counterparty"), n7.get("direction")
            ts = m.get("ts_iso") or ""
            raw_sender = lab.get("sender_type") or "unknown"
            raw_msg = self._msg_type(m, lab, ev_kind)
            raw_payee = n7.get("category")
            item = dict(
                id=self.msg_item_id[m["msg_id"]], raw_key=m["msg_id"], source="email" if m.get("kind") == "email" else "sms",
                event_date=ts[:10], seen_date=(m.get("read_ts_iso") or ts)[:10], ts=ts,
                sender=m.get("sender_entity") or m.get("sender_id"), subject=m.get("subject"), text=m.get("text") or "",
                sender_type=raw_sender, msg_type=raw_msg, msg_class=lab.get("message_class"), entity=lab.get("institution"),
                counterparty=cp, payee_type=raw_payee,
                direction=d or (lab.get("template_labels") or {}).get("direction"),
                amounts=amts, doc=None, locked=False, text_quality=None, language=lab.get("language"),
                money_like=bool(lab.get("money_like")) or bool(amts),
                payment_mode=n7.get("payment_mode"))
            mapped = to_rules_vocab(item, lab, ev_kind, n7)
            item["labels_raw"] = dict(sender_type=raw_sender, msg_type=raw_msg, payee_type=raw_payee,
                                      direction=item.get("direction"), n7=n7 or None)
            item.update(mapped)
            item["label_gaps"] = known_gaps(n7, raw_sender)
            out.append(item)
        return out

    def _doc_items(self):
        out = []
        email_ts = {m["msg_id"]: (m.get("ts_iso") or "")[:10] for m in self._messages if m.get("kind") == "email"}
        tdir = os.path.join(self.folder, self.files["doc_text_dir"])
        for d in self.documents():
            if d.get("kind") == "duplicate":
                continue
            h = d.get("sha1") or ids.short_hash(d.get("file"))
            date = email_ts.get("email:" + str(d.get("email")), email_ts.get(d.get("email"), ""))
            base = dict(source="doc", event_date=date, seen_date=date, ts=date, sender=os.path.basename(d.get("file") or ""),
                        subject=None, sender_type="document", msg_type=d.get("kind"), msg_class=None,
                        entity=d.get("issuer_hint"), counterparty=None, payee_type=None, direction=None, amounts=[],
                        text_quality="garbled" if d.get("grade") == "garbled" else None, language=None, money_like=False,
                        email_item=self.msg_item_id.get("email:" + str(d.get("email"))))
            if d.get("locked"):
                out.append(dict(base, id=ids.doc_id(h, 1), raw_key=d.get("doc_id"), text="", locked=True,
                                doc=dict(file=base["sender"], page=1, doc_type="locked", subtype=None, sha1=h)))
                continue
            p = os.path.join(tdir, f"{d.get('doc_id')}.txt")
            text = open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""
            for i, page in enumerate(text.split("\f")):
                if not page.strip():
                    continue
                out.append(dict(base, id=ids.doc_id(h, i + 1), raw_key=f"{d.get('doc_id')}#p{i + 1}", text=page, locked=False,
                                doc=dict(file=base["sender"], page=i + 1, doc_type=d.get("kind"), subtype=d.get("subtype"), sha1=h)))
        return out

    def _bureau_items(self):
        b = self.bureau()
        if not b:
            return []
        rep = b.get("report") or {}
        key = f"{rep.get('bureau') or 'bureau'}-{(rep.get('as_of') or '')[:10]}"
        date = (rep.get("as_of") or "")[:10]
        out = []
        for n, a in enumerate(self._bureau_accounts(b)):
            amts = []
            for k in ("outstanding", "overdue", "emi", "credit_limit", "sanctioned"):
                val = _money(a.get(k))
                if val is not None:
                    amts.append(dict(value=val, role=k))
            text = (f"Credit report ({rep.get('bureau')}, as of {date}): {a.get('lender')} {a.get('type')} account ending "
                    f"{a.get('last4')}; status {a.get('status')}; opened {a.get('opened')}; closed {a.get('closed')}; "
                    f"outstanding {a.get('outstanding')}; overdue {a.get('overdue')}; EMI {a.get('emi')}; "
                    f"interest rate {a.get('interest_rate')}; tenure {a.get('tenure')}; "
                    f"credit limit {a.get('credit_limit')}; sanctioned {a.get('sanctioned')}; max DPD {a.get('max_dpd')}; "
                    f"months with DPD {a.get('months_dpd_gt0')}; last payment {a.get('last_payment')}; "
                    f"reported {a.get('date_reported')}")
            out.append(dict(id=ids.bureau_id(key, a.get("lender"), a.get("last4"), n), raw_key=f"account[{n}]", source="bureau",
                            event_date=str(a.get("date_reported") or date)[:10] if a.get("date_reported") not in (None, "no data") else date,
                            seen_date=date, ts=date, sender=rep.get("bureau") or "bureau", subject=None, text=text,
                            sender_type="credit_bureau", msg_type="tradeline", msg_class="fact", entity=a.get("lender"),
                            counterparty=a.get("lender"), payee_type=None, direction=None, amounts=amts, doc=None, locked=False,
                            text_quality=None, language="en", money_like=bool(amts), record=a))
        if rep.get("score") is not None:
            out.append(dict(id=f"bureau:{ids.slug(key)}/score", raw_key="report.score", source="bureau", event_date=date, seen_date=date,
                            ts=date, sender=rep.get("bureau") or "bureau", subject=None,
                            text=f"Credit score {rep.get('score')} ({rep.get('bureau')}, as of {date})", sender_type="credit_bureau",
                            msg_type="score", msg_class="fact", entity=rep.get("bureau"), counterparty=None, payee_type=None,
                            direction=None, amounts=[], doc=None, locked=False, text_quality=None, language="en", money_like=False,
                            record=dict(score=rep.get("score"))))
        for n, e in enumerate(b.get("enquiries") or []):
            lender = e.get("lender") or e.get("member") or e.get("institution") or "enquiry"
            date_e = str(e.get("date") or e.get("enquiry_date") or date)[:10]
            text = (f"Credit enquiry ({rep.get('bureau')}, as of {date}): {lender} {e.get('type') or e.get('purpose') or ''} "
                    f"on {date_e}; amount {e.get('amount')}")
            out.append(dict(id=f"bureau:{ids.slug(key)}/enquiry-{n}", raw_key=f"enquiry[{n}]", source="bureau",
                            event_date=date_e, seen_date=date, ts=date_e, sender=rep.get("bureau") or "bureau", subject=None,
                            text=text, sender_type="credit_bureau", msg_type="enquiry", msg_class="fact", entity=lender,
                            counterparty=lender, payee_type=None, direction=None, amounts=[], doc=None, locked=False,
                            text_quality=None, language="en", money_like=False, record=e))
        return out

    @staticmethod
    def _bureau_accounts(b):
        """Tradelines, one per loan: a loan in several credit reports (same lender, open date and amount) is kept once,
        the most recently reported; the others are listed in also_reported_as."""
        accts = list(b.get("accounts") or [])
        for rep in list(b.get("reports") or []) + list(b.get("bureau_reports_in_documents") or []):   # other reports
            accts += list((rep or {}).get("accounts") or []) if isinstance(rep, dict) else []

        def key(a):
            lender = re.sub(r"[^a-z0-9]", "", str(a.get("lender") or "").lower())
            amt = _money(a.get("sanctioned")) or _money(a.get("credit_limit")) or _money(a.get("disbursed"))
            opened = str(a.get("opened") or "")[:10]
            return (lender, opened, amt) if lender and opened and opened != "no data" and amt else None
        keep, seen = [], {}
        for a in accts:
            k = key(a)
            if k is None:
                keep.append(a)
                continue
            if k not in seen:
                seen[k] = len(keep)
                keep.append(a)
                continue
            cur = keep[seen[k]]
            newer, older = (a, cur) if str(a.get("date_reported") or "") > str(cur.get("date_reported") or "") else (cur, a)
            newer = dict(newer, also_reported_as=list(cur.get("also_reported_as") or []) + [
                dict(source=older.get("source"), date_reported=older.get("date_reported"), last4=older.get("last4"))])
            keep[seen[k]] = newer
        return keep

    # ---------------------------------------------------------------- v3 facts (fact rules)
    @cached_property
    def is_v3(self):
        return os.path.exists(self._p("facts_n4")) or os.path.exists(self._p("facts_n6"))

    @cached_property
    def _payments(self):
        """fact_id -> (payment_id, payee type, in ledger) from the N5 ledger (payment_id + members, or v3 group_id + fids)
        and N7 (labels.jsonl when present, else ledger_categorised.jsonl)."""
        pay, members = {}, defaultdict(list)
        for r in self._ledger_raw:
            if r.get("kind") == "unexplained":
                continue
            pid = r.get("payment_id") or r.get("group_id") or r.get("row_id")
            fids = [m.get("fact_id") or m.get("fid") for m in r.get("members") or [] if isinstance(m, dict)]
            fids += [x for x in r.get("fids") or [] if isinstance(x, str)]
            fids = [_fid(x) for x in fids if x]          # N5 writes "n4:<fact_id>", "n6:<fact_id>", "api:<id>"
            if r.get("fact_id"):
                fids.append(r["fact_id"])
            for fid in fids:
                if fid:
                    pay.setdefault(fid, pid)
                    members[pid].append(fid)
            for k in (r.get("row_id"), r.get("payment_id"), r.get("group_id")):
                if k:
                    members.setdefault(k, members[pid])
        cat = {}
        rows = self._jsonl("labels_n7") if "labels_n7" in self.files else []
        n7 = [c for c in list(rows) + list(self._categorised.values())
              if c.get("category") or c.get("payee_type") or c.get("label")]
        for c in n7:        # a category given for the fact itself wins over its payment's
            for k in ("fact_id", "fid"):
                if c.get(k):
                    cat.setdefault(c[k], c.get("category") or c.get("payee_type") or c.get("label"))
        for c in n7:
            for k in ("payment_id", "row_id", "group_id"):
                for fid in members.get(c.get(k)) or []:
                    cat.setdefault(fid, c.get("category") or c.get("payee_type") or c.get("label"))
        return pay, cat

    @cached_property
    def _doc_page_item(self):
        """N6 (doc_id, page) -> the document page's item id."""
        out = {}
        for d in self.documents():
            h = d.get("sha1") or ids.short_hash(d.get("file"))
            for p in range(1, int(d.get("pages") or 0) + 1):
                out[(d.get("doc_id"), p)] = ids.doc_id(h, p)
        return out

    def facts(self):
        if not self.is_v3:
            return []
        pay, cat = self._payments
        text = {m["msg_id"]: f"{m.get('subject') or ''} {m.get('text') or ''}" for m in self._messages}
        out = []
        for key in ("facts_n4", "facts_n6"):
            for r in self._jsonl(key):
                fid = r.get("fact_id") or r.get("n6_fact_id")
                if not fid:
                    continue
                if key == "facts_n4":
                    item = self.msg_item_id.get(r.get("msg_id"))
                    body = text.get(r.get("msg_id"), "")
                else:
                    item = self._doc_page_item.get((r.get("doc_id"), int(r.get("page") or 1)))
                    body = " ".join(str(v) for v in (r.get("fields") or {}).values() if isinstance(v, (str, int, float)))
                lab = self._labels.get(r.get("msg_id"), {}) if key == "facts_n4" else {}
                out.append(dict(
                    fact_id=fid, item_id=item, node=key[-2:], ts=r.get("ts_iso") or "",
                    label=r.get("event") or r.get("label"), fact_type=r.get("fact_type"), status=r.get("status"),
                    account_type=r.get("account_type"), sender_type=r.get("sender_type"),
                    document_type=r.get("document_type") or (r.get("fields") or {}).get("document_type"),
                    company=r.get("company"), sender=r.get("sender_entity"), fields=r.get("fields") or {},
                    suspected_scam=r.get("suspected_scam") or lab.get("suspected_scam"), payee_type=cat.get(fid),
                    payment_id=pay.get(fid), in_ledger=fid in pay, text=body))
        have = {f["item_id"] for f in out if f["node"] == "n4"}
        for mid, lab in self._labels.items():          # N4 writes no fact for a suspected scam: rule 1 still sees it
            item = self.msg_item_id.get(mid)
            if lab.get("suspected_scam") and item and item not in have:
                out.append(dict(fact_id=f"scam:{mid}", item_id=item, node="n4", ts="", label=None, fact_type=None,
                                status=None, account_type=None, sender_type=lab.get("sender_type"), document_type=None,
                                company=lab.get("institution"), sender=None, fields={}, suspected_scam=True,
                                payee_type=None, payment_id=None, in_ledger=False, text=text.get(mid, "")))
        return out

    def _app_items(self):
        app = self._json("app_data", {}) or {}
        out = []
        for b in app.get("bills") or []:
            key = f"{b.get('lender')}-{b.get('type')}-{str(b.get('account') or '')[-4:]}"  # IDs carry last 4 digits only (P13)
            date = str(b.get("bill_date") or b.get("fetched") or "")[:10]
            amt = _money(b.get("amount"))
            out.append(dict(id=ids.app_id("bills", key), raw_key=key, source="app", event_date=date, seen_date=str(b.get("fetched") or date)[:10],
                            ts=date, sender="goodscore_app", subject=None,
                            text=f"Bill fetched: {b.get('lender')} {b.get('type')} account {b.get('account')}; amount {b.get('amount')}; due {b.get('due')}; bill date {b.get('bill_date')}",
                            sender_type="app", msg_type="bill", msg_class="fact", entity=b.get("lender"), counterparty=b.get("lender"),
                            payee_type=None, direction=None, amounts=[dict(value=amt, role="bill_amount")] if amt is not None else [],
                            doc=None, locked=False, text_quality=None, language="en", money_like=amt is not None, record=b))
        s = app.get("subscription")
        if s:
            out.append(dict(id=ids.app_id("subscription", s.get("product") or "goodscore"), raw_key="subscription", source="app",
                            event_date="", seen_date="", ts="", sender="goodscore_app", subject=None,
                            text=f"GoodScore subscription: {s.get('product')} plan {s.get('plan')}, status {s.get('status')}, amount {s.get('amount')}, successful payments {s.get('successful_payments')}",
                            sender_type="app", msg_type="subscription", msg_class="fact", entity="GoodScore", counterparty="GoodScore",
                            payee_type=None, direction=None, amounts=[], doc=None, locked=False, text_quality=None, language="en",
                            money_like=False, record=s))
        return out

    @cached_property
    def _items(self):
        return self._message_items() + self._doc_items() + self._bureau_items() + self._app_items()

    def items(self):
        return self._items

    # ---------------------------------------------------------------- ledger and the rest
    @cached_property
    def _ledger(self):
        L = self.map["ledger"]
        out = []
        for r in self._ledger_raw:
            if r.get("kind") not in (None, "transaction") or r.get("merged_into") or r.get("amount") is None:
                continue
            if r.get("status") not in (None, "completed"):   # v3: open rows are unexplained intervals
                continue
            if not r.get("row_id"):
                r = dict(r, row_id=r.get("payment_id") or r.get("group_id"))
                if not r["row_id"]:
                    continue
            c = self._categorised.get(r.get("row_id"), {})
            group, cat = c.get("group"), c.get("category")
            lender = c.get("counterparty") if group in L["lender_groups"] and cat not in L["not_lender_categories"] else None
            out.append(dict(id=ids.txn_id(r["row_id"]), row_id=r["row_id"], date=(r.get("ts") or "")[:10], ts=r.get("ts"),
                            amount=float(r["amount"]), direction=r.get("direction"), payee_type=cat, group=group, role=c.get("role"),
                            counterparty=c.get("counterparty") or r.get("party"), entity=r.get("institution"), lender=lender,
                            is_lender=bool(lender) or cat in L["payout_categories"], is_payout=cat in L["payout_categories"],
                            account=r.get("account"), owner=c.get("owner"),
                            message_ids=[self.msg_item_id[m] for m in (r.get("merged_from") or [r.get("msg_id")]) if m in self.msg_item_id],
                            grade=r.get("grade")))
        return sorted(out, key=lambda x: (x["ts"] or "", x["row_id"]))

    def ledger(self):
        return self._ledger

    def events(self):
        return [dict(item_id=self.msg_item_id.get(e.get("msg_id")), kind=e.get("kind"), date=(e.get("ts") or "")[:10],
                     amounts=e.get("amounts") or ({"amount": e["amount"]} if e.get("amount") is not None else {}),
                     party=self._party_codes.get((e.get("party") or "").strip(), e.get("party")), institution=e.get("institution"),
                     sender_type=e.get("sender_type"))
                for e in self._events_raw]

    def bureau(self):
        return self._json("bureau", {}) or {}

    def accounts(self):
        return self._json("accounts", {}) or {}

    def loans(self):
        return self._json("loans", {}) or {}

    def documents(self):
        return self._json("documents", []) or []

    def profile(self):
        p = self._json("profile")
        if not p:
            return None, dict(file=self.files["profile"], contract=None)
        return p, dict(file=os.path.basename(self.files["profile"]), contract=p.get("contract"), built_at=p.get("built_at"),
                       window=p.get("window"))

    def party_names(self):
        names = list(self._party_codes.keys())
        ident = self._json("identity_private", {}) or {}
        for p in ident.get("people", []) or []:
            names += list((p.get("names") or {}).keys()) if isinstance(p.get("names"), dict) else list(p.get("names") or [])
        return [n for n in names if isinstance(n, str)]

    def dedupe(self):
        return self._json("dedupe", {}) or {}

    def identity(self):
        return self._json("identity", {}) or {}
