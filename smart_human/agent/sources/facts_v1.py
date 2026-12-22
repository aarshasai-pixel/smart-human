"""Adapter for this repo's pipeline output: N3–N8 facts files and the N9 profile (v1.1), read from one user's run folder.

The folder is runs/smart-human/v2/<uid>/ as the nodes write it (or a copy exported from BigQuery with the same paths).
Field mapping: sources/mappings/facts_v1.toml. Nothing here masks: run prep masks before anything reaches a tool.
"""
import json
import os
import re
import tomllib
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
        for n, a in enumerate(b.get("accounts") or []):
            amts = [dict(value=float(a[k]), role=k) for k in ("outstanding", "overdue", "emi", "credit_limit", "sanctioned")
                    if isinstance(a.get(k), (int, float)) and not isinstance(a.get(k), bool)]
            text = (f"Credit report ({rep.get('bureau')}, as of {date}): {a.get('lender')} {a.get('type')} account ending "
                    f"{a.get('last4')}; status {a.get('status')}; opened {a.get('opened')}; closed {a.get('closed')}; "
                    f"outstanding {a.get('outstanding')}; overdue {a.get('overdue')}; EMI {a.get('emi')}; "
                    f"credit limit {a.get('credit_limit')}; sanctioned {a.get('sanctioned')}; max DPD {a.get('max_dpd')}; "
                    f"last payment {a.get('last_payment')}; reported {a.get('date_reported')}")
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
            if r.get("kind") != "transaction" or r.get("merged_into") or r.get("amount") is None:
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
