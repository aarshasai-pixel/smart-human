"""Fact index for insight_v2, built from normalized/profile.normalized.jsonl.

Every row becomes one fact with its own id (f0001...). The normalizer's `ref` (F0041) is kept but is not
unique (one combined cell can split into several rows), so it is never used as a citation id.
"""
import json
import re
from collections import OrderedDict
from datetime import date

_NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_DATE = re.compile(r"\b(\d{4})-(\d{2})(?:-(\d{2}))?\b")
_NOT_AMOUNT = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b|\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b|\.\.\d+|x{2,}\d+|\b\d+/\d+\b", re.I)
_UNKNOWN_OWNER = re.compile(r"unknown owner|owner unknown|owner: ?unknown|not (?:the )?(?:holder|user)'?s|someone else", re.I)


def to_number(value):
    """The single number in a value, or None when it holds none or several."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    t = str(value).replace("₹", "").replace("Rs.", "").replace("Rs", "").replace("INR", "").strip()
    t = t.rstrip("%").strip()
    if re.fullmatch(r"-?\d[\d,]*(?:\.\d+)?", t):
        return float(t.replace(",", ""))
    return None


def numbers_in(text):
    """Every amount-like number in a text (dates, masked tails and n/m counts removed)."""
    t = _NOT_AMOUNT.sub(" ", str(text or ""))
    out = []
    for m in _NUM.finditer(t):
        try:
            out.append(float(m.group(0).replace(",", "")))
        except ValueError:
            pass
    return out


def parse_date(text):
    m = _DATE.search(str(text or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
    except ValueError:
        return None


class Facts:
    def __init__(self, rows, note_chars=400, value_chars=700):
        self.rows = rows
        self.by_id = {r["fid"]: r for r in rows}
        self.note_chars = note_chars
        self.value_chars = value_chars
        self.entities = OrderedDict()
        for r in rows:
            self.entities.setdefault((r["section"], r["item"]), []).append(r)
        self._spread_unknown_owner()
        dates = [parse_date(r.get("as_of")) for r in rows]
        dates = [d for d in dates if d]
        self.report_date = max(dates) if dates else date.today()

    @classmethod
    def load(cls, path, note_chars=400, value_chars=700):
        rows = []
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                fid = f"f{len(rows) + 1:04d}"
                value = r.get("value")
                rows.append({
                    "fid": fid,
                    "section": r.get("section") or "unmapped",
                    "part": r.get("part") or "",
                    "item": (r.get("item") or "").strip(),
                    "field": (r.get("field") or "value").strip(),
                    "value": value,
                    "number": to_number(value),
                    "unit": r.get("unit") or "",
                    "as_of": r.get("as_of") or "",
                    "period": r.get("period") or "",
                    "trust": r.get("trust") or "",
                    "note": r.get("note") or "",
                    "source": r.get("source") or "",
                    "ref": r.get("ref") or "",
                    "owner_unknown": False,
                })
        return cls(rows, note_chars=note_chars, value_chars=value_chars)

    def _spread_unknown_owner(self):
        for (section, item), rows in self.entities.items():
            flag = "unknown_owner" in section or "unknown owner" in section.replace("_", " ")
            flag = flag or any(_UNKNOWN_OWNER.search(f"{r['item']} {r['field']} {r['note']}") for r in rows)
            if any(r["field"].lower() in ("owner", "ownership") and re.search(r"unknown|other|not", str(r["value"]), re.I)
                   for r in rows):
                flag = True
            if flag:
                for r in rows:
                    r["owner_unknown"] = True

    # ------------- lookups used by tools and checks -------------
    def get(self, fid):
        return self.by_id.get(fid)

    def search(self, text, limit=25):
        words = [w for w in re.split(r"\W+", (text or "").lower()) if len(w) > 2]
        scored = []
        for r in self.rows:
            hay = f"{r['section']} {r['item']} {r['field']} {r['value']} {r['note']}".lower()
            s = sum(1 for w in words if w in hay)
            if s:
                scored.append((s, r["fid"]))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [self.by_id[f] for _, f in scored[:limit]]

    def entity_rows(self, item_text):
        t = (item_text or "").lower()
        for (section, item), rows in self.entities.items():
            if t and (t in item.lower() or item.lower() in t):
                return rows
        return []

    def line(self, r, with_note=True):
        """One fact as the model sees it: id, field, value, unit, date, flags."""
        val = str(r["value"])
        if len(val) > self.value_chars:
            val = val[: self.value_chars] + " …"
        bits = [f"{r['fid']} {r['field']}: {val}"]
        if r["unit"] and r["unit"] not in ("", "INR", "₹"):
            bits.append(f"[{r['unit']}]")
        when = r["as_of"] or ""
        if r["period"]:
            when = f"{when} period {r['period']}".strip()
        if when:
            bits.append(f"(as of {when})")
        if r["owner_unknown"]:
            bits.append("{OWNER UNKNOWN}")
        if r["trust"] and r["trust"] not in ("proven", "statement", "balance-verified"):
            bits.append(f"<trust {r['trust']}>")
        if with_note and r["note"]:
            note = r["note"]
            if len(note) > self.note_chars:
                note = note[: self.note_chars] + "…"
            bits.append(f"— {note}")
        return " ".join(bits)

    def cited_text(self, ids):
        return "\n".join(self.line(self.by_id[i]) for i in ids if i in self.by_id)
