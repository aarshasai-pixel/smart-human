"""The ordered fact rules of the area step (area_rules_v1.json "fact_rules", built from the Rules tab of the area-rules
sheet by core/build_fact_rules.py).

A fact is one row of the v3 pipeline's n4/facts.jsonl or n6/facts.jsonl, normalised by the data source
(sources/facts_v1.py FactsV1.facts()): its label (the N4 event), fact type, status, account type, sender type,
document type, fields, the N7 payee type (category) and the payment it belongs to. The labels go to the rules as
they are: no crosswalk.

Rules run top to bottom and the first match wins. After that, four fixes so that the same money or loan is not
counted twice or shown as coming up when it is paid:
  1. a copied payment (payee type "counted on the paired row") gets the area of its main payment;
  2. a bill with status completed is paid: due_soon is taken off it (never shown as coming up);
  3. NeSL reports the same loan every month: one fact per Debt ID is kept, the latest; the older ones get no area
     on purpose (reason "older NeSL report of the same debt");
  4. (bureau) one line per loan across credit reports is done in the data source, where the tradelines are read.
Every fact keeps its area, the rule number and the step that chose it (fact_areas.jsonl).
"""
import re
from collections import Counter, defaultdict

PAYMENT_LABELS = {"debit", "credit"}
NOT_SPENT_STATUS = {"scheduled", "promised", "due"}
OUTCOMES = ("areas", "none", "unknown_payee", "same_as_main", "words", "no_match")
DEBT_ID_RX = re.compile(r"debt\s*(?:id|identifier)\s*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]{3,})", re.I)


def _base(k):
    return re.sub(r"__\d+$", "", str(k))


def _money(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(v or ""))
    try:
        return float(m.group(0).replace(",", "")) if m else None
    except ValueError:
        return None


def _low(v):
    return str(v or "").strip().lower()


class Fact:
    """A view of one normalised fact for matching."""

    def __init__(self, f):
        self.f = f
        self.label = _low(f.get("label"))
        self.fields = {}
        for k, v in (f.get("fields") or {}).items():
            if v not in (None, "", [], {}):
                self.fields.setdefault(_base(k), v)
        self.text = _low(f.get("text"))
        self.sender = " ".join(_low(f.get(k)) for k in ("company", "sender", "sender_entity"))
        # N6 writes "kind / subtype" ("loan_document / interest certificate"): either part may match, as snake_case
        dt = _low(f.get("document_type"))
        parts = [p.strip() for p in dt.split("/")] if dt else []
        self.doc_types = {dt} | {re.sub(r"[^a-z0-9]+", "_", p).strip("_") for p in parts if p}

    def get(self, key):
        return _low(self.f.get(key))

    def has(self, name):
        return name in self.fields or self.f.get(name) not in (None, "", [], {})

    def value(self, name):
        return self.fields.get(name, self.f.get(name))

    @property
    def is_payment(self):
        if self.label in PAYMENT_LABELS:
            return True
        return not self.label and (self.get("fact_type") == "transaction" or bool(self.f.get("in_ledger")))

    def flag(self, name):
        v = self.f.get(name, self.fields.get(name))
        return v is True or _low(v) in ("true", "yes", "1")


def matches(m, x):
    """True when every key of the match holds for fact x."""
    for k, want in m.items():
        if k == "label_in" and x.label not in want:
            return False
        if k == "label_none" and want and x.label:
            return False
        if k == "not_label_in" and x.label in want:
            return False
        if k == "payment" and want and not x.is_payment:
            return False
        if k == "not_payment" and want and x.is_payment:
            return False
        if k == "document_type_in":
            if not (x.doc_types & {_low(w) for w in want}):
                return False
        elif k in ("status_in", "account_type_in", "sender_type_in", "fact_type_in", "payee_type_in"):
            field = k[:-3]
            if x.get(field) not in {_low(w) for w in want}:
                return False
        if k == "has_all" and not all(x.has(n) for n in want):
            return False
        if k == "has_any" and not any(x.has(n) for n in want):
            return False
        if k == "has_none" and any(x.has(n) for n in want):
            return False
        if k == "gt":
            for name, lim in want.items():
                v = _money(x.value(name))
                if v is None or not v > float(lim):
                    return False
        if k == "text_any" and not any(w in x.text for w in want):
            return False
        if k == "text_all" and not all(w in x.text for w in want):
            return False
        if k == "text_none" and any(w in x.text for w in want):
            return False
        if k == "sender_any" and not any(w in x.sender for w in want):
            return False
        if k == "flag_true" and not any(x.flag(n) for n in want):
            return False
        if k == "any_of" and not any(matches(sub, x) for sub in want):
            return False
    return True


class FactRules:
    def __init__(self, rules_doc, word_areas):
        self.rules = list(rules_doc.get("fact_rules") or [])
        self.word_areas = word_areas
        self.payee_areas = {}
        for r in self.rules:
            if r["step"].startswith("4.") and r.get("outcome") == "areas":
                for p in r["match"].get("payee_type_in") or []:
                    self.payee_areas[_low(p)] = list(r["areas"])

    def classify(self, f):
        """-> dict(areas, rule, step, outcome, reason, not_spent) for one normalised fact."""
        x = Fact(f)
        for r in self.rules:
            if not matches(r["match"], x):
                continue
            out = dict(rule=r["no"], step=r["step"].split(".")[0], outcome=r["outcome"], areas=[], reason="",
                       not_spent=bool(r.get("not_spent")) or (x.label == "debit" and x.get("status") in NOT_SPENT_STATUS))
            if r["outcome"] == "areas":
                areas = list(r["areas"])
                if r.get("plus_payee_area"):
                    areas += [a for a in self.payee_areas.get(x.get("payee_type"), []) if a not in areas]
                out["areas"] = areas
            elif r["outcome"] == "words":
                w = self.word_areas(x.text)
                if not w:
                    continue          # the word rule matched nothing: the fact has no area
                out["areas"] = w
            return out
        return dict(rule=None, step=None, outcome="no_match", areas=[], reason="no rule matched", not_spent=False)


def _debt_id(f):
    for k, v in (f.get("fields") or {}).items():
        b = _base(k)
        if "debt" in b and ("id" in b or "number" in b or "ref" in b) and not b.startswith("amt_") and v not in (None, ""):
            return str(v).strip()
    m = DEBT_ID_RX.search(str(f.get("text") or ""))
    return m.group(1) if m else None


def classify_all(rules, facts):
    """Classify every fact and apply the fixes. -> {fact_id: result}."""
    res = {f["fact_id"]: rules.classify(f) for f in facts}
    by_id = {f["fact_id"]: f for f in facts}

    # 1. copied payment -> the area of its main payment (same payment_id; the main one is not itself a copy)
    groups = defaultdict(list)
    for f in facts:
        if f.get("payment_id"):
            groups[f["payment_id"]].append(f["fact_id"])
    for fid, r in res.items():
        if r["outcome"] != "same_as_main":
            continue
        pid = by_id[fid].get("payment_id")
        main = next((res[o] for o in groups.get(pid, []) if o != fid and res[o]["outcome"] not in ("same_as_main",)), None)
        if main and main["outcome"] == "areas":
            r.update(outcome="areas", areas=list(main["areas"]), reason=f"copy of the main payment (rule {main['rule']})")
        elif main:
            r.update(outcome=main["outcome"], areas=list(main["areas"]), reason="copy of the main payment")
        else:
            r.update(outcome="no_match", areas=[], reason="copied payment without its main payment")

    # 2. a completed bill is paid: never shown as coming up
    for fid, r in res.items():
        f = by_id[fid]
        if _low(f.get("status")) == "completed" and "due_soon" in r["areas"] and (
                _low(f.get("label")) == "bill_due" or _low(f.get("fact_type")) == "bill"):
            r["areas"] = [a for a in r["areas"] if a != "due_soon"]
            r["reason"] = "bill already paid: not coming up"
            if not r["areas"]:
                r["outcome"] = "none"

    # 3. NeSL: one fact per Debt ID, the latest
    latest = {}
    for f in facts:
        if "nesl" not in " ".join(_low(f.get(k)) for k in ("company", "sender", "sender_entity")):
            continue
        d = _debt_id(f)
        if not d:
            continue
        cur = latest.get(d)
        if cur is None or (f.get("ts") or "") > (by_id[cur].get("ts") or ""):
            latest[d] = f["fact_id"]
    keep = set(latest.values())
    for f in facts:
        if "nesl" in " ".join(_low(f.get(k)) for k in ("company", "sender", "sender_entity")) and _debt_id(f) and f["fact_id"] not in keep:
            res[f["fact_id"]].update(outcome="none", areas=[], reason="older NeSL report of the same debt")
    return res


def coverage(facts, res, examples=3):
    """Task 5 report: facts with no area (by label, with example fact IDs), unknown payees apart."""
    n = len(facts)
    c = Counter(r["outcome"] for r in res.values())
    no_area = [f for f in facts if res[f["fact_id"]]["outcome"] == "no_match"]
    unknown = [f for f in facts if res[f["fact_id"]]["outcome"] == "unknown_payee"]
    by_label = defaultdict(list)
    for f in no_area:
        by_label[f.get("label") or "(no label)"].append(f["fact_id"])
    pct = (lambda k: round(100.0 * k / n, 1) if n else 0.0)
    return dict(
        facts=n, with_area=c["areas"], no_area_on_purpose=c["none"], unknown_payee=c["unknown_payee"], no_area=c["no_match"],
        pct_no_area=pct(c["no_match"] + c["unknown_payee"]), pct_no_area_excluding_unknown_payee=pct(c["no_match"]),
        pct_no_area_of_facts_without_unknown_payee=(round(100.0 * c["no_match"] / (n - c["unknown_payee"]), 1)
                                                   if n - c["unknown_payee"] > 0 else 0.0),
        target_pct=5.0, meets_target=(pct(c["no_match"]) < 5.0) if n else None,
        no_area_by_label=[dict(label=k, n=len(v), examples=v[:examples])
                          for k, v in sorted(by_label.items(), key=lambda kv: -len(kv[1]))],
        unknown_payee_examples=[f["fact_id"] for f in unknown[:examples]],
        rule_hits=dict(Counter(str(r["rule"]) for r in res.values() if r["rule"] is not None).most_common()))
