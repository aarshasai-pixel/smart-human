"""Input checks for T3 (§4, rule 1): cited numbers are confirmed in their source; transaction lists come only from a
ledger filter run by code. An uncited number, or a list of transactions typed by the model, is rejected."""
from smart_human.agent.core import numbers
from smart_human.agent.tools.resolve import resolve
from smart_human.agent.tools.t3_calc.registry import Refuse

FILTER_FIELDS = ("direction", "payee_type", "group", "counterparty", "lender", "entity", "account", "from", "to",
                 "is_lender", "is_payout", "amount_min", "amount_max")


def check_cited(ctx, name, x):
    if not isinstance(x, dict) or "value" not in x or "source" not in x:
        raise Refuse("uncited_input", f"{name} must be {{value, source}}: every number cites the item it came from")
    v = x["value"]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        try:
            v = float(str(v).replace(",", ""))
        except ValueError:
            raise Refuse("bad_input", f"{name}.value is not a number")
    r = resolve(ctx, x["source"])
    if not r.get("exists"):
        raise Refuse("source_not_found", f"{name}: source {x['source']} not found ({r.get('reason')})")
    vals = numbers.values(r.get("text") or "") + numbers.values(r.get("value")) + numbers.values(r.get("record"))
    for s in vals:
        if abs(s - v) <= 0.5 or abs(s * 100 - v) <= 0.5 or (v and abs(s - v * 100) <= 0.5):
            return float(v)
    raise Refuse("number_not_in_source", f"{name}: {v} is not in {x['source']}; cite the item that states it")


def check_filter(ctx, name, f):
    if isinstance(f, list):
        raise Refuse("use_ledger_filter", f"{name}: pass a ledger filter ({', '.join(FILTER_FIELDS)}), not a list of transactions; "
                                         "code pulls every matching row itself")
    if not isinstance(f, dict):
        raise Refuse("bad_input", f"{name} must be a ledger filter object")
    unknown = [k for k in f if k not in FILTER_FIELDS]
    if unknown:
        raise Refuse("bad_input", f"{name}: unknown filter fields {unknown}; fields: {', '.join(FILTER_FIELDS)}")
    return ledger_rows(ctx, f)


def _in_period(d, frm, to):
    if frm and d[:len(frm)] < frm:
        return False
    if to and d[:len(to)] > to:
        return False
    return True


def _match(v, want):
    if isinstance(want, list):
        return any(_match(v, w) for w in want)
    return str(v or "").lower() == str(want).lower()


def ledger_rows(ctx, f):
    cut = ctx.run.data_cutoff
    out = []
    for r in ctx.source.ledger():
        if cut and r["date"] > cut:
            continue
        if not _in_period(r["date"], f.get("from"), f.get("to")):
            continue
        ok = True
        for k in ("direction", "payee_type", "group", "counterparty", "lender", "entity", "account"):
            if f.get(k) not in (None, "", []) and not _match(r.get(k), f[k]):
                ok = False
        for k in ("is_lender", "is_payout"):
            if f.get(k) is not None and bool(r.get(k)) != bool(f[k]):
                ok = False
        if f.get("amount_min") is not None and r["amount"] < float(f["amount_min"]):
            ok = False
        if f.get("amount_max") is not None and r["amount"] > float(f["amount_max"]):
            ok = False
        if ok:
            out.append(r)
    return out


def check_inputs(ctx, calc, args):
    """args -> (resolved values for the function, the inputs record: cited values with sources, filters with every row ID)."""
    spec = calc.inputs
    unknown = [k for k in args if k not in spec]
    if unknown:
        hint = ""
        if "filter" in unknown and "filter" not in spec:
            hint = f"; {calc.name} reads the ledger itself and does not take a filter"
        example = {k: ("YYYY-MM" if k in ("from", "to", "month") else "...") for k in spec}
        raise Refuse("bad_input", f"{calc.name} takes {', '.join(spec) or 'no inputs'}; unknown: {', '.join(unknown)}{hint}. "
                                  f"Example inputs: {example}")
    vals, rec = {}, {}
    for name, s in spec.items():
        kind = s["kind"] if isinstance(s, dict) else s
        opt = isinstance(s, dict) and s.get("optional")
        if name not in args or args[name] in (None, ""):
            if opt or kind == "param" and isinstance(s, dict) and "default" in s:
                vals[name] = s.get("default") if isinstance(s, dict) else None
                continue
            raise Refuse("missing_input", f"{calc.name} needs {name}")
        x = args[name]
        if kind == "cited":
            vals[name] = check_cited(ctx, name, x)
            rec[name] = dict(value=vals[name], source=x["source"])
        elif kind == "filter":
            rows = check_filter(ctx, name, x)
            vals[name] = rows
            rec[name] = dict(filter=x, rows_used=[r["id"] for r in rows], rows=len(rows))
        elif kind == "param":
            if isinstance(x, (dict, list)):
                raise Refuse("bad_input", f"{name} is a setting, not a list or object")
            vals[name] = x
            rec[name] = x
        elif kind == "list":
            if not isinstance(x, list) or not x:
                raise Refuse("bad_input", f"{name} must be a non-empty list")
            items, irec = [], []
            for i, el in enumerate(x):
                if not isinstance(el, dict):
                    raise Refuse("bad_input", f"{name}[{i}] must be an object")
                one, r1 = {}, {}
                for fname, fkind in s["item"].items():
                    raw = el.get(fname)
                    # Models often send [{value, source}] instead of [{value: {value, source}}].
                    if (fkind == "cited" and fname == "value"
                            and not (isinstance(raw, dict) and "value" in raw and "source" in raw)
                            and "value" in el and "source" in el):
                        raw = dict(value=el["value"], source=el["source"])
                    if raw in (None, "") and fname not in el:
                        raise Refuse("missing_input", f"{name}[{i}] needs {fname}")
                    if fkind == "cited":
                        one[fname] = check_cited(ctx, f"{name}[{i}].{fname}", raw)
                        src = raw.get("source") if isinstance(raw, dict) else None
                        r1[fname] = dict(value=one[fname], source=src)
                    else:
                        one[fname] = el[fname]
                        r1[fname] = el[fname]
                items.append(one)
                irec.append(r1)
            vals[name] = items
            rec[name] = irec
    return vals, rec
