"""Dossier tools for cards runs: facts, timeline, ledger, calc and public reference values.

The worker cards engine and the platform card agent share these handlers. A problem the model can fix
comes back as {error, reason}; the tools never raise into the run.
"""
import ast
import re

from smart_human.agent.core.errors import tool_error
from smart_human.agent.dossier.calc import FUNCS, ID, CalcError, evaluate
from smart_human.agent.dossier.prepare import load_run
from smart_human.agent.tools.base import I, L, S, schema

LEDGER_SECTIONS = {
    "ledger": ("ledger_and_unexplained", "ledger"),
    "cash_flow": ("cash_flow_by_month", "cash_flow"),
    "spending": ("spending",),
    "obligations": ("obligations",),
    "income": ("income",),
    "balances": ("accounts_and_balances",),
}
ALL_LEDGER = tuple(s for group in LEDGER_SECTIONS.values() for s in group)
STOCK = re.compile(r"(?i)\b(outstanding|balance|principal|sanction|total|overdue|amount due|limit|loan amount)\b")
RATE = re.compile(r"(?i)rate|apr|interest|roi")
MONTHLY = re.compile(r"(?i)\b(emi|instal+ment|fee|interest|premium|charge)\b")
FUNCS_OK = ("emi", "interest_total", "min", "max", "abs", "round")


def _dossier(ctx):
    d = load_run(ctx)
    if not d or not d.get("facts"):
        return None
    return d


def _fact_row(r):
    if not r:
        return None
    return dict(id=r.get("fid") or r.get("id"), section=r.get("section") or "", item=r.get("item") or "",
                field=r.get("field") or "", value=r.get("value"), number=r.get("number"),
                as_of=r.get("as_of") or "", note=r.get("note") or "", ref=r.get("ref") or "")


def _derived_row(d):
    return dict(id=d.get("did"), section="derived", item=d.get("entity") or "", field=d.get("name") or "",
                value=d.get("value"), number=d.get("value"), as_of="", note=d.get("formula") or "",
                ref=",".join(d.get("sources") or []))


def _web_values(ctx):
    rec = ctx.get("dossier/web.json") or {}
    if isinstance(rec, dict) and rec.get("values"):
        return {r["id"]: r for r in rec["values"] if r.get("id")}
    if isinstance(rec, dict):
        return {k: v for k, v in rec.items() if str(k).startswith("w") and isinstance(v, dict)}
    return {}


def _lookup(ctx, ident):
    d = _dossier(ctx)
    facts = d["facts"] if d else None
    derived = d.get("derived") if d else None
    if ident.startswith("f") and facts and facts.get(ident):
        return _fact_row(facts.get(ident))
    if ident.startswith("d") and derived and ident in derived.by_id:
        return _derived_row(derived.by_id[ident])
    if ident.startswith("r_"):
        ref = (ctx.assets.json("reference.json") or {}).get("values") or {}
        v = ref.get(ident)
        if isinstance(v, dict):
            return dict(id=ident, section="reference", item="", field=v.get("label") or ident,
                        value=v.get("value"), number=v.get("value") if isinstance(v.get("value"), (int, float)) else None,
                        as_of=v.get("as_of") or "", note="illustrative", ref=v.get("source") or "")
        if v is not None:
            return dict(id=ident, section="reference", item="", field=ident, value=v, number=v if isinstance(v, (int, float)) else None,
                        as_of="", note="illustrative", ref="")
    if ident.startswith("w"):
        rec = _web_values(ctx).get(ident)
        if rec:
            num = rec.get("number") if rec.get("number") is not None else rec.get("value")
            return dict(id=ident, section="web", item=rec.get("entity") or "", field=rec.get("label") or "web",
                        value=rec.get("value") if rec.get("value") is not None else rec.get("text"),
                        number=num if isinstance(num, (int, float)) else None,
                        as_of=rec.get("as_of") or "", note=rec.get("text") or "", ref=rec.get("ref_id") or "")
    return None


DOSSIER_ID = re.compile(r"^(?:f\d{3,}[a-z]?|d\d{3,}|r_[A-Za-z0-9_]+|w\d{3,})$")


def is_dossier_id(ident):
    return bool(DOSSIER_ID.match(str(ident or "").strip()))


def lookup_rows(ctx, ids, limit=40):
    """(rows, missing) for dossier ids: any tool that is handed f####/d###/r_*/w### ids can read them."""
    rows, missing = [], []
    for i in list(dict.fromkeys(str(x).strip() for x in ids or []))[:limit]:
        row = _lookup(ctx, i) if _dossier(ctx) or i.startswith(("r_", "w")) else None
        (rows if row else missing).append(row or i)
    return rows, missing


def dossier_facts(ctx, args):
    d = _dossier(ctx)
    if not d:
        return tool_error("no_dossier", "this run has no dossier: the profile page is missing")
    ids = args.get("ids")
    search = args.get("search")
    if ids:
        if len(ids) > 40:
            return tool_error("too_many_ids", "pass at most 40 ids; split the call")
        facts, missing = [], []
        for i in ids:
            row = _lookup(ctx, str(i))
            if row:
                facts.append(row)
            else:
                missing.append(i)
        return dict(facts=facts, missing=missing)
    if search:
        limit = int(args.get("limit") or 20)
        limit = max(1, min(30, limit))
        hits = d["facts"].search(str(search), limit=limit)
        return dict(facts=[_fact_row(r) for r in hits], missing=[])
    return tool_error("bad_args", "pass ids (list) or search (words)")


def _item_names(facts):
    names = []
    for (_section, item), _rows in (facts.entities or {}).items():
        if item and item not in names:
            names.append(item)
    return names


def dossier_timeline(ctx, args):
    d = _dossier(ctx)
    if not d:
        return tool_error("no_dossier", "this run has no dossier: the profile page is missing")
    item = str(args.get("item") or "").strip()
    facts = d["facts"]
    names = _item_names(facts)
    t = item.lower()
    matched = [n for n in names if t and (t in n.lower() or n.lower() in t or (re.findall(r"\d{2,4}", item) and re.findall(r"\d{2,4}", item)[-1] in n))]
    if not matched:
        near = names[:5]
        return tool_error("not_found", "no item matches; try one of: " + (", ".join(near) if near else "none"))
    if len(matched) > 3:
        return tool_error("ambiguous", "more than 3 items match; call again with one name: " + ", ".join(matched[:8]))
    rows = []
    for name in matched:
        rows.extend(facts.entity_rows(name) or [])
    # unique by fid
    seen, uniq = set(), []
    for r in rows:
        if r["fid"] not in seen:
            seen.add(r["fid"])
            uniq.append(r)
    uniq.sort(key=lambda r: (r.get("as_of") or "", r["fid"]))
    latest = {}
    for r in uniq:
        latest[r.get("field") or "value"] = r["fid"]
    return dict(item=item, matched=matched, facts=[_fact_row(r) for r in uniq], latest=latest)


def dossier_ledger(ctx, args):
    d = _dossier(ctx)
    if not d:
        return tool_error("no_dossier", "this run has no dossier: the profile page is missing")
    facts = d["facts"]
    present = {r.get("section") for r in facts.rows}
    if not (present & set(ALL_LEDGER)):
        return tool_error("no_ledger", "the profile has none of the ledger, cash flow, spending, obligations, income or balance sections; do not call this tool again for this person: search the raw messages and emails with t1_search instead")
    section = args.get("section")
    allowed = set(ALL_LEDGER)
    if section:
        if section not in LEDGER_SECTIONS:
            return tool_error("no_ledger", f"section must be one of {', '.join(LEDGER_SECTIONS)}")
        allowed = set(LEDGER_SECTIONS[section])
        if not (present & allowed):
            return tool_error("no_ledger", f"the profile has no {section} section; search the raw messages and emails with t1_search instead")
    hits = [r for r in facts.search(str(args.get("search") or ""), limit=60) if r.get("section") in allowed]
    return dict(facts=[_fact_row(r) for r in hits[:30]], truncated=len(hits) > 30)


def _bare_constants(formula):
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError:
        return None
    found = []

    def walk(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            found.append(node.value)
        for child in ast.iter_child_nodes(node):
            walk(child)
    walk(tree)
    return found


def _bad_functions(formula):
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError:
        return []
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id not in FUNCS:
            bad.append(node.func.id)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id not in FUNCS_OK and node.func.id in FUNCS:
            # months() is allowed in the engine calc; the platform tool lists only the six names
            if node.func.id not in FUNCS_OK:
                bad.append(node.func.id)
    return bad


def _calc_warnings(ctx, formula, inputs, period):
    warnings = []
    facts = (_dossier(ctx) or {}).get("facts")
    for ident, value in (inputs or {}).items():
        row = _lookup(ctx, ident) or {}
        label = f"{row.get('field') or ''} {row.get('item') or ''}"
        if STOCK.search(label):
            warnings.append(f"{ident} is a balance or total, not a saving")
        if facts and ident.startswith("f"):
            rec = facts.get(ident)
            if rec:
                newer = [r for r in facts.entity_rows(rec.get("item") or "")
                         if r.get("field") == rec.get("field") and (r.get("as_of") or "") > (rec.get("as_of") or "")]
                if newer:
                    warnings.append(f"{ident} has a newer value {newer[-1]['fid']}")
        if RATE.search(label) and STOCK.search(formula):
            warnings.append(f"a rate {ident} is applied to a running total")
        if period == "per_year" and MONTHLY.search(label) and re.search(r"\*\s*12\b|\b12\s*\*", formula or ""):
            warnings.append(f"{ident} is a monthly figure multiplied to a year")
    return warnings


ALLOWED_COUNTS = frozenset(list(range(1, 13)) + [100])


def same_value_ids(ctx, values, per=3):
    """{literal: [ids]} for public values, derived values and facts whose number equals a literal typed into a
    formula (a rate typed as 15.42 or 0.1542 matches a derived 15.42): the id the formula should use."""
    cands = []
    ref = (ctx.assets.json("reference.json") or {}).get("values") or {}
    for k, v in ref.items():
        n = v.get("value") if isinstance(v, dict) else v
        if isinstance(n, (int, float)) and not isinstance(n, bool):
            cands.append((k, float(n)))
    d = _dossier(ctx)
    if d:
        derived = d.get("derived")
        for row in (derived.rows if derived else []):
            n = row.get("value")
            if isinstance(n, (int, float)) and not isinstance(n, bool):
                cands.append((row.get("did"), float(n)))
        for row in d["facts"].rows:
            n = row.get("number")
            if isinstance(n, (int, float)) and not isinstance(n, bool):
                cands.append((row.get("fid"), float(n)))
    out = {}
    for c in dict.fromkeys(values):
        want = {round(float(c), 4), round(float(c) * 100, 4)}
        ids = [i for i, n in cands if i and round(n, 4) in want]
        if ids:
            out[c] = list(dict.fromkeys(ids))[:per]
    return out


def dossier_calc(ctx, args):
    d = _dossier(ctx)
    if not d:
        return tool_error("no_dossier", "this run has no dossier: the profile page is missing")
    formula = str(args.get("formula") or "").strip()
    period = args.get("period") or ""
    if not formula:
        return tool_error("parse_error", "formula is empty")
    try:
        ast.parse(formula, mode="eval")
    except SyntaxError as exc:
        return tool_error("parse_error", f"bad formula: {exc.msg}")
    bad = _bad_functions(formula)
    if bad:
        return tool_error("bad_function", f"functions allowed: {', '.join(FUNCS_OK)}; not {', '.join(bad)}")
    from smart_human.agent.tools.t6_propose.checks import bare_literals
    bare = bare_literals(formula, period)
    if bare:
        if not period and all(c in ALLOWED_COUNTS for c in bare) and bare_literals(formula, "per_year") == []:
            return tool_error("bare_constant", "a whole number 1 to 12 (months) or 100 is allowed only with period "
                              "set: call again with the same formula and period per_month, per_year or one_time")
        shown = ", ".join(str(c) for c in list(dict.fromkeys(bare))[:6])
        hints = same_value_ids(ctx, bare)
        hint = (" Ids that hold these values: " + "; ".join(f"{c} is {', '.join(ids)}" for c, ids in hints.items())
                + ".") if hints else ""
        return tool_error("bare_constant", f"these numbers are not from an id: {shown}. Replace each with the fact id "
                          "(dossier_facts), derived id (d###) or public value id (dossier_reference) it comes from; "
                          "a whole number 1 to 12 (months) or 100 is allowed only as a multiplier or divisor, with period set. "
                          "A rate or price that is not in the data needs a public value id (dossier_reference) or a "
                          "w### from t4_lookup." + hint)
    unknown, empty = [], []

    def resolve(ident):
        if not ID.match(ident):
            unknown.append(ident)
            return None
        row = _lookup(ctx, ident)
        if row is None:
            unknown.append(ident)
            return None
        num = row.get("number")
        if num is None:
            empty.append(ident)
            return None
        return num

    try:
        got = evaluate(formula, resolve)
    except CalcError as exc:
        msg = str(exc)
        if unknown:
            return tool_error("unknown_id", f"unknown id {unknown[0]}")
        if empty:
            return tool_error("no_value", f"{empty[0]} has no number")
        if "unknown name" in msg:
            return tool_error("unknown_id", msg)
        if "no single number" in msg:
            return tool_error("no_value", msg)
        return tool_error("parse_error", msg)
    if unknown:
        return tool_error("unknown_id", f"unknown id {unknown[0]}")
    inputs = []
    for ident, value in (got.get("inputs") or {}).items():
        row = _lookup(ctx, ident) or {}
        inputs.append(dict(id=ident, value=value, label=row.get("field") or ident, as_of=row.get("as_of") or ""))
    return dict(value=got["value"], formula=formula, inputs=inputs, period=period,
                warnings=_calc_warnings(ctx, formula, got.get("inputs") or {}, period))


def dossier_reference(ctx, args):
    vals = (ctx.assets.json("reference.json") or {}).get("values") or {}
    as_of = (ctx.assets.json("reference.json") or {}).get("as_of") or ""
    rid = args.get("id")
    topic = str(args.get("topic") or "").lower()
    if rid:
        v = vals.get(rid)
        if not v:
            return tool_error("unknown_id", f"no reference value {rid}")
        row = v if isinstance(v, dict) else dict(value=v, label=rid)
        return dict(values=[dict(id=rid, label=row.get("label") or rid, value=row.get("value"), unit=row.get("unit") or "",
                                 source=row.get("source") or "", as_of=row.get("as_of") or as_of, illustrative=True)])
    out = []
    for k, v in vals.items():
        row = v if isinstance(v, dict) else dict(value=v, label=k)
        blob = f"{k} {row.get('label') or ''}".lower()
        if topic and topic not in blob:
            continue
        out.append(dict(id=k, label=row.get("label") or k, value=row.get("value"), unit=row.get("unit") or "",
                        source=row.get("source") or "", as_of=row.get("as_of") or as_of, illustrative=True))
    return dict(values=out)


def register(reg):
    roles_stage = ("card", "cards_stage", "auditor")
    roles_card = ("card",)
    reg.tool("dossier_facts", "Read profile facts by id or search them.",
             schema(dict(ids=L(S(), "fact ids"), search=S("words"), limit=I("1-30")), []),
             roles=roles_stage)(dossier_facts)
    reg.tool("dossier_timeline", "Every fact of one account or item, oldest first.",
             schema(dict(item=S("account or item name, or its last 4 digits")), ["item"]),
             roles=("card", "auditor"))(dossier_timeline)
    reg.tool("dossier_ledger", "Ledger, cash flow, spending, obligations, income and balance rows.",
             schema(dict(search=S("payee, category or month"), section=S("ledger|cash_flow|spending|obligations|income|balances")),
                    ["search"]),
             roles=roles_card)(dossier_ledger)
    reg.tool("dossier_calc", "Compute a number from fact ids.",
             schema(dict(formula=S("arithmetic over ids"), period=S("per_month|per_year|one_time")), ["formula"]),
             roles=("card", "auditor"))(dossier_calc)
    reg.tool("dossier_reference", "Public typical values with ids r_*.",
             schema(dict(id=S("one r_* id"), topic=S("optional filter")), []),
             roles=roles_card)(dossier_reference)
