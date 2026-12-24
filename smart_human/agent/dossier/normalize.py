"""Cell-splitting helpers used by the markdown fact parser.

Copied from the v1 normalizer (the few functions md_facts needs). Values are never changed:
a combined cell is split only when the labels and values line up.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
CONTRACT_PATH = os.path.normpath(os.path.join(HERE, "..", "assets", "profile_contract.json"))

with open(CONTRACT_PATH, encoding="utf-8") as _fh:
    CONTRACT = json.load(_fh)

LOAN_NAME = {alias: name for name, aliases in CONTRACT["loan_fields"]["names"].items() for alias in aliases}
LOAN_NAMES = sorted(CONTRACT["loan_fields"]["names"])
SECTION_FIELDS = {int(n): names for n, names in (CONTRACT.get("field_names") or {}).get("sections", {}).items()}
_SECTION_ALIAS = {n: {a: name for name, spec in names.items() for a in spec.get("aliases") or []}
                  for n, names in SECTION_FIELDS.items()}
_SECTION_PATTERNS = {n: [(re.compile(p, re.I), name) for name, spec in names.items() for p in spec.get("patterns") or []]
                     for n, names in SECTION_FIELDS.items()}
NUMERIC = re.compile(r"^[-+−(]?\s*[₹]?\s*[\d,]+(?:\.\d+)?\)?%?$")
HEAD_WORDS = {"date", "amount", "rate", "count", "value", "number", "balance", "limit", "tenure", "month", "months", "days"}
FACT_REF = re.compile(r"\s*\[(F\d{1,5}(?:[,;/ ]+F\d{1,5})*)\]")


def _join(*parts):
    return "; ".join(p for p in parts if p)


def share_qualifier(labels):
    """A bare head word after a qualified first label shares its qualifier."""
    first = labels[0].split()
    if len(first) < 2 or first[-1].lower() not in HEAD_WORDS:
        return labels
    qualifier = " ".join(first[:-1])
    return [labels[0]] + [f"{qualifier} {l}" if l.lower() in HEAD_WORDS and l.lower() != first[-1].lower() else l
                          for l in labels[1:]]


def _split_by_code(rec):
    """Records for each part of a combined field, 'single' when the value is one part, or None when the parts
    do not line up."""
    labels = [p.strip() for p in rec["field"].split(" / ")]
    if len(labels) < 2 or not all(labels) or len(set(labels)) < len(labels):
        return "single"
    sep = " / "
    values = rec["value"].split(sep)
    if len(values) != len(labels) or not all(v.strip() for v in values):
        return "single" if not re.search(r" / | ; |; ", rec["value"]) else None
    units = rec["unit"].split(" / ") if rec["unit"] else []
    same_kind = len(units) == 1 and all(NUMERIC.match(v.strip()) for v in values)
    labels = share_qualifier(labels)
    out = []
    for label, value, n in zip(labels, values, range(len(labels))):
        part = dict(rec, field=label, value=value.strip())
        if len(units) == len(labels):
            part["unit"] = units[n].strip()
        elif units and not same_kind:
            part["unit"] = ""
            part["note"] = _join(rec["note"], f"unit of the combined cell: {rec['unit']}")
        part["note"] = _join(part["note"], f"split from '{rec['field']}'")
        part["split"] = sep
        out.append(part)
    return out


def fixed_name(n, label):
    """The fixed name for a field label of section n by code: an exact alias or a pattern. None otherwise."""
    label = label.strip().lower()
    if n == 5 and label in LOAN_NAME:
        return LOAN_NAME[label]
    name = _SECTION_ALIAS.get(n, {}).get(label)
    if name:
        return name
    for rx, nm in _SECTION_PATTERNS.get(n, []):
        if rx.search(label):
            return nm
    return None


def strip_fact_refs(value):
    """Pull bracketed page fact ids ([F0041]) out of a cell. Returns (value without the ids, ids joined)."""
    refs = [r for m in FACT_REF.finditer(value or "") for r in re.split(r"[,;/ ]+", m.group(1)) if r]
    return FACT_REF.sub("", value or "").strip(), " ".join(refs)
