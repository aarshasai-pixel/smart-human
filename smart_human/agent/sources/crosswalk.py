"""Label crosswalk (handover H3b): this repo's N4/N5/N7 labels -> the vocabulary area_rules_v1.json uses.

    to_rules_vocab(item, lab, event_kind, n7) -> {sender_type, msg_type, payee_type, direction}

The tables live in assets/label_crosswalk_v1.json. For each field the first matching `when` row wins.
"""
import json
import os
import re

from smart_human.pipeline.nodes.n4_label import APPLICATION, OTP

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = os.path.join(os.path.dirname(HERE), "assets", "label_crosswalk_v1.json")
_CACHE = {}

GAP_PAYEES = {
    "rent": "rent has no rules payee type; travel_rent_lifestyle or rentals only through words",
    "society maintenance": "society maintenance has no rules payee type; words decide",
    "domestic help wages": "domestic help wages has no rules payee type; words decide",
}


def load(path=None):
    p = path or DEFAULT
    if p not in _CACHE:
        _CACHE[p] = json.load(open(p, encoding="utf-8"))
    return _CACHE[p]


def _norm_inst(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _as_list(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


def _eq(got, want):
    wants = _as_list(want)
    if isinstance(want, bool):
        return bool(got) is want
    g = "" if got is None else got
    return g in wants or str(g) in [str(w) for w in wants]


def _when(when, f, tables):
    for k, v in (when or {}).items():
        if k == "text_rx":
            text = f.get("text") or ""
            otp, app = bool(OTP.search(text)), bool(APPLICATION.search(text))
            if v == "otp_not_application" and not (otp and not app):
                return False
            if v == "otp_and_application" and not (otp and app):
                return False
            if v not in ("otp_not_application", "otp_and_application"):
                return False
        elif k == "institution_in":
            names = tables.get(v) or []
            inst = _norm_inst(f.get("institution"))
            if not inst or inst not in {_norm_inst(n) for n in names}:
                # also match if the institution contains the listed name
                if not any(_norm_inst(n) and _norm_inst(n) in inst for n in names):
                    return False
        elif k == "has_amount":
            if bool(f.get("has_amount")) is not bool(v):
                return False
        elif k == "sender_or_card":
            if not (f.get("sender_type") == "card" or f.get("account_type") == "credit_card"):
                return False
        elif k == "loan_or_nach":
            mode = str(f.get("payment_mode") or "").lower()
            if not (f.get("account_type") == "loan" or mode in ("nach", "ecs")):
                return False
        elif k == "sender_merchant":
            if not str(f.get("sender_type") or "").startswith("merchant_"):
                return False
        elif k == "event_type_or_kind":
            wants = set(_as_list(v))
            if f.get("event_type") not in wants and f.get("event_kind") not in wants:
                return False
        elif k == "n7_category_not":
            if f.get("n7_category") in _as_list(v) or f.get("n7_category") == v:
                return False
        elif k == "counterparty":
            if _norm_inst(f.get("counterparty")) != _norm_inst(v) and str(f.get("counterparty") or "") != str(v):
                return False
        else:
            if not _eq(f.get(k), v):
                return False
    return True


def _first(rows, fields, tables, default=""):
    for row in rows:
        if _when(row.get("when") or {}, fields, tables):
            return row.get("to", default)
    return default


def _amount_role(lab):
    for k in (lab.get("facts") or {}):
        b = re.sub(r"__\d+$", "", str(k))
        if b.startswith("amt_"):
            return b[4:]
        if b in ("amount", "balance"):
            return b
    return ""


def fields_from(item, lab, event_kind, n7):
    lab = lab or {}
    tl = lab.get("template_labels") or {}
    n7 = n7 or {}
    text = " ".join(x for x in (item.get("subject"), item.get("text")) if x)
    amts = item.get("amounts") or []
    return dict(
        sender_type=lab.get("sender_type") or item.get("sender_type") or "",
        event_type=(tl.get("event_type") or "").split("+")[0].strip(),
        status=tl.get("status") or "",
        account_type=tl.get("account_type") or "",
        alert_type=tl.get("alert_type") or "",
        bill_category=tl.get("bill_category") or "",
        document_type=tl.get("document_type") or "",
        case_type=tl.get("case_type") or "",
        message_class=lab.get("message_class") or item.get("msg_class") or "",
        direction=item.get("direction") or tl.get("direction") or n7.get("direction") or "",
        event_kind=event_kind or "",
        n7_group=n7.get("group") or "",
        n7_category=n7.get("category") or "",
        n7_role=n7.get("role") or "",
        has_amount=bool(amts) or bool(item.get("money_like")),
        amount_role=_amount_role(lab),
        institution=item.get("entity") or lab.get("institution") or "",
        text=text,
        payment_mode=tl.get("payment_mode") or n7.get("payment_mode") or item.get("payment_mode") or "",
        counterparty=item.get("counterparty") or n7.get("counterparty") or "",
    )


def to_rules_vocab(item, lab=None, event_kind=None, n7=None, tables=None):
    """Map one message item onto the rules vocabulary. Non-message items pass through."""
    tables = tables or load()
    f = fields_from(item or {}, lab, event_kind, n7)
    sender = _first(tables.get("sender_type") or [], f, tables, default="unknown")
    f["sender_type"] = sender  # later rows test the crosswalked sender
    msg = _first(tables.get("msg_type") or [], f, tables, default="other")
    payee = ""
    if n7 and (n7.get("category") or n7.get("role") or n7.get("group") or n7.get("counterparty")):
        payee = _first(tables.get("payee_type") or [], f, tables, default="")
    direction = f.get("direction") or ""
    if sender == "bnpl" and direction == "debit":
        direction = "bnpl_spend"
    elif direction in ("unknown", "none"):
        direction = ""
    return dict(sender_type=sender or "unknown", msg_type=msg or "other", payee_type=payee, direction=direction)


def known_gaps(n7, sender_raw):
    """Gaps the spec asks us to report, not map silently."""
    out = []
    cat = (n7 or {}).get("category")
    if cat in GAP_PAYEES:
        out.append(dict(kind="payee_gap", category=cat, note=GAP_PAYEES[cat]))
    if sender_raw == "employer":
        out.append(dict(kind="sender_gap", sender_type="employer",
                        note="employer senders become unknown; salary credits still reach income through (unknown, credit)"))
    return out
