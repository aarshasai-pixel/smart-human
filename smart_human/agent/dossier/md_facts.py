"""Read the profile markdown itself: no normalizer, no model.

Every non-blank line of the profile that carries content becomes one fact whose id is its line number:
f0041 = line 41 of the profile file.

- Fact tables (| fact | item | field | value | unit | as of (period) | source | trust | note |) give one fact per row.
- Other tables (headline, open questions, wide account rows) give one fact per row or per filled cell.
- Prose lines are facts too (field "text"), so a model can cite them.

The page's own bracketed fact ids (`value [F0041]`) are kept in each fact's `ref`.
Numbered headings accept an optional period (`5 Loans` and `5. Loans`).
"""
import ast
import os
import re
import tempfile

from smart_human.agent.dossier import normalize as N
from smart_human.agent.dossier.facts import Facts, to_number

HEAD = re.compile(r"^(#{1,4})\s+(.*)$")
NUM_HEAD = re.compile(r"^(\d+)([a-z]?)\.?\s+(.*)$")
SEP = re.compile(r"^\|\s*:?-{2,}")
ISO = re.compile(r"\b(20\d\d-\d\d(?:-\d\d)?)\b")
DMY = re.compile(r"\b(\d{2})-(\d{2})-(20\d\d)\b")
PERIOD = re.compile(r"\(?\b(20\d\d-\d\d(?:-\d\d)?)\s+to\s+(20\d\d-\d\d(?:-\d\d)?)\b\)?")

# heading words -> the section keys the code steps (state, derived, checks) already use
ALIASES = {
    "ledger_and_unexplained_rows": "ledger_and_unexplained",
    "open_questions_and_unknowns": "open_questions",
    "open_questions_only_the_user_can_answer": "open_questions",
    "protection_savings_and_investments": "protection_savings_investments",
    "coverage": "sources_and_coverage",
    "sources": "sources_and_coverage",
    "credit_report": "credit_picture",
    "identity_occupation_and_app_account": "identity_and_household",
    "obligations_and_commitments": "obligations",
    "debt_position": "obligations_vs_income",
    "obligations_vs_income": "obligations_vs_income",
    "changes_in_the_window": "changes",
}


def _slug(title):
    t = re.sub(r"\(.*?\)", " ", title)
    t = re.sub(r"[^a-z0-9]+", "_", t.lower()).strip("_")
    return ALIASES.get(t, t)


def _cells(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _when(cell):
    """'2026-07-23 (2026-01-01 to 2026-11-09)' -> ('2026-07-23', '2026-01-01 to 2026-11-09', rest)."""
    cell = DMY.sub(lambda m: f"{m.group(3)}-{m.group(2)}-{m.group(1)}", cell or "")
    period = ""
    m = PERIOD.search(cell)
    if m:
        period = f"{m.group(1)} to {m.group(2)}"
        cell = (cell[:m.start()] + cell[m.end():]).strip()
    d = ISO.search(cell)
    as_of = d.group(1) if d else ""
    rest = ISO.sub("", cell).strip(" ()")
    return as_of, period, rest


def _col(cols, name):
    for k, i in cols.items():
        if k == name or k.startswith(name + " ") or k.startswith(name + "["):
            return i
    return None


def _value_and_ref(cell, existing_ref=""):
    value, refs = N.strip_fact_refs(cell)
    ref = existing_ref or refs
    if existing_ref and refs and refs not in existing_ref:
        ref = f"{existing_ref} {refs}".strip()
    return value, ref


_LEAD_NUM = re.compile(r"^[-+]?\d[\d,]*(?:\.\d+)?")


def _cell_parts(cell):
    """A rendered cell may be a dict dump or an amount with a date in parentheses. Keep the written
    value readable; pull as_of when the cell states one."""
    text = (cell or "").strip()
    as_of = ""
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = ast.literal_eval(text)
        except (ValueError, SyntaxError):
            obj = None
        if isinstance(obj, dict) and "value" in obj:
            v = obj.get("value")
            text = "" if v is None else str(v)
            as_of = str(obj.get("as_of") or "")[:10]
            return text, as_of
    m = ISO.search(text)
    if m and to_number(text) is None:
        as_of = m.group(1)
    return text, as_of


def _number(value):
    n = to_number(value)
    if n is not None:
        return n
    t = str(value or "").replace("₹", "").replace("Rs.", "").replace("Rs", "").replace("INR", "").strip()
    m = _LEAD_NUM.match(t)
    if not m:
        return None
    rest = t[m.end():].strip()
    if rest and not rest.startswith("(") and not rest.startswith("%"):
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _fact_row(fid, section, part, cols, cells):
    def get(k):
        i = _col(cols, k)
        return cells[i] if i is not None and i < len(cells) else ""
    as_of, period, rest = _when(get("as of"))
    if not period and get("period"):
        period = _when(get("period"))[1] or get("period")
    if get("how"):
        rest = (rest + "; " if rest else "") + "how: " + get("how")
    note = get("note")
    if rest:
        note = f"{note} (date: {rest})".strip() if note else f"(date: {rest})"
    value, ref = _value_and_ref(get("value"), get("fact"))
    value, cell_as_of = _cell_parts(value)
    if " / " in value and " / " in get("field"):
        cell_as_of = ""   # a combined cell ('opened / balance / ...'): its first date is one part's value, not the row's as-of
    return {"fid": fid, "section": section, "part": part, "item": get("item"), "field": get("field") or "value",
            "value": value, "number": _number(value), "unit": get("unit"), "as_of": cell_as_of or as_of, "period": period,
            "trust": get("trust"), "note": note, "source": get("source"), "ref": ref,
            "owner_unknown": False}


LETTERS = "abcdefghijklmnopqrstuvwxyz"
WIDE_KEYS = ("loan", "account", "card", "lender", "active account", "card (bureau)", "commitment")
META_COLS = ("source", "facts", "fact", "note", "trust", "as of", "as of (period)")


def _wide_header(header):
    if not header or len(header) < 4:
        return False
    first = header[0]
    if first in ("month", "category", "item", "what"):
        return True
    return first in WIDE_KEYS or any(k in first for k in ("loan", "account", "card", "lender"))


def _wide(fid, section, part, header, cells, sec_n, taken):
    item = cells[0]
    meta = {h: (cells[i] if i < len(cells) else "") for i, h in enumerate(header) if h in META_COLS}
    as_of, period, _ = _when(meta.get("as of") or meta.get("as of (period)") or "")
    out = []
    for i, h in enumerate(header[1:], 1):
        if h in META_COLS or i >= len(cells) or not cells[i]:
            continue
        if len(out) >= len(LETTERS):
            break
        value, ref = _value_and_ref(cells[i], meta.get("facts") or meta.get("fact") or "")
        value, cell_as_of = _cell_parts(value)
        r = {"fid": fid + LETTERS[len(out)], "section": section, "part": part, "item": item, "field": h,
             "value": value, "number": _number(value), "unit": "", "as_of": cell_as_of or as_of, "period": period,
             "trust": meta.get("trust", ""), "note": meta.get("note", ""), "source": meta.get("source", ""),
             "ref": ref, "owner_unknown": False}
        _rename(r, sec_n, taken)
        out.append(r)
    return out


def _rename(r, sec_n, taken):
    if sec_n is None:
        return
    label = r["field"].strip().lower()
    name = N.fixed_name(sec_n, label)
    seen = taken.setdefault((sec_n, r["item"]), set())
    if name and name != label and name not in seen:
        r["note"] = (r["note"] + "; " if r["note"] else "") + f"field as written: {r['field']}"
        r["field"] = name
    seen.add(r["field"].strip().lower())


def _split(r, sec_n, taken):
    """A combined cell ('opened / balance / EMI field' over 'd / v / v') becomes one fact per part, ids f0123a, f0123b..."""
    parts = N._split_by_code(dict(r))
    if not isinstance(parts, list) or len(parts) > len(LETTERS):
        _rename(r, sec_n, taken)
        return [r]
    out = []
    for k, p in enumerate(parts):
        p = {key: p.get(key, r.get(key)) for key in r}
        p["fid"] = r["fid"] + LETTERS[k]
        p["number"] = to_number(p["value"])
        _rename(p, sec_n, taken)
        out.append(p)
    return out


def load_md(path, note_chars=400, value_chars=700):
    with open(path, encoding="utf-8-sig") as fh:
        lines = fh.read().split("\n")
    rows, order = [], []
    section, part, title = "preamble", "", "Preamble"
    base_titles = {}
    header, cols = None, None
    sec_n, taken = None, {}
    for n, raw in enumerate(lines, 1):
        line = raw.rstrip()
        fid = f"f{n:04d}"
        if not line.strip():
            header = None
            continue
        h = HEAD.match(line)
        if h:
            header = None
            level, text = len(h.group(1)), h.group(2).strip()
            if level == 1:
                order.append(("head", 1, text))
                continue
            if level == 2:
                m = NUM_HEAD.match(text)
                if m:
                    num, letter, title = m.group(1), m.group(2), m.group(3)
                    sec_n = int(num)
                    if not letter:
                        base_titles[num] = title
                    section = _slug(base_titles.get(num, title))
                    part = title
                else:
                    title = text
                    section, part, sec_n = _slug(text), text, None
            else:
                part = text
            order.append(("head", level, text))
            continue
        if line.lstrip().startswith("|"):
            if SEP.match(line.strip()):
                continue
            cells = _cells(line)
            if header is None:
                header = [c.lower().replace("_", " ").strip() for c in cells]
                cols = {c: i for i, c in enumerate(header)}
                order.append(("table", header))
                continue
            if {"item", "field", "value"} <= set(cols):
                r = _fact_row(fid, section, part, cols, cells)
                subs = _split(r, sec_n, taken)
                rows += subs
                order += [("fact", x["fid"]) for x in subs]
                continue
            elif _wide_header(header):
                subs = _wide(fid, section, part, header, cells, sec_n, taken)
                rows += subs
                order += [("fact", x["fid"]) for x in subs]
                continue
            else:
                item = cells[0] if cells else ""
                rest_bits = []
                refs = []
                for i, c in enumerate(cells[1:], 1):
                    if not c:
                        continue
                    val, ref = _value_and_ref(c)
                    if ref:
                        refs.append(ref)
                    rest_bits.append(f"{header[i] if i < len(header) else 'col'}: {val}")
                rest = "; ".join(rest_bits)
                as_of = ""
                for i, c in enumerate(cells):
                    if i < len(header) and "as of" in header[i]:
                        as_of = _when(c)[0]
                field = "question" if section == "open_questions" else (header[1] if len(header) > 1 else "value")
                value_cell = cells[1] if len(cells) > 1 else rest
                value_plain, value_ref = _value_and_ref(value_cell)
                r = {"fid": fid, "section": section, "part": part, "item": item, "field": field, "value": rest,
                     "number": to_number(value_plain) if len(cells) == 2 else None, "unit": "", "as_of": as_of,
                     "period": "", "trust": "", "note": "", "source": "",
                     "ref": " ".join(dict.fromkeys(([value_ref] if value_ref else []) + refs)),
                     "owner_unknown": False}
            rows.append(r)
            order.append(("fact", fid))
            continue
        header = None
        text = line.strip()
        text = re.sub(r"^[-*]\s+", "", text)
        value, ref = _value_and_ref(text)
        rows.append({"fid": fid, "section": section, "part": part, "item": "", "field": "text", "value": value,
                     "number": None, "unit": "", "as_of": "", "period": "", "trust": "", "note": "", "source": "",
                     "ref": ref, "owner_unknown": False})
        order.append(("fact", fid))
    facts = Facts(rows, note_chars=note_chars, value_chars=value_chars)
    facts.md_order = order
    facts.source_path = path
    return facts


def load_md_text(text, note_chars=400, value_chars=700):
    """Parse markdown from a string (writes a temp file so line ids stay stable)."""
    fd, path = tempfile.mkstemp(suffix=".md")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        facts = load_md(path, note_chars=note_chars, value_chars=value_chars)
        facts.source_path = None
        return facts
    finally:
        os.unlink(path)
