"""T1 · Raw evidence query (docs/agent-v1/T1_raw_evidence_query.md): facets, search, get, count, timeline.

Pure code. user_id and the cut-off come from the run, never from the model. Every result carries a query_id and IDs;
totals are always true (T1 rule 3); paging is by cursor.
"""
import re
from collections import OrderedDict
from datetime import date

from smart_human.agent.core.errors import ToolError
from smart_human.agent.tools.base import I, L, N, S, clean_enum, schema
from smart_human.agent.tools.t1_raw.index import DISTINCT_BY, FACET_BY, FilterError

ROLES_READ = ("investigator", "auditor", "card")
FILTERS = {
    "sources": L(S(), "any of sms, email, doc, bureau, app"),
    "sender": S("exact sender ID, or a prefix (JIO)"),
    "sender_type": S("label value, as facets shows it"),
    "msg_type": S("label value, as facets shows it"),
    "entity": S("institution, as facets shows it"),
    "counterparty": S("payee or payer of a money message, as facets shows it"),
    "area": S("area from the area map; 'unknown' for items with no area"),
    "person": S("holder | family | unknown"),
    "date_from": S("YYYY-MM-DD, inclusive, on event_date"),
    "date_to": S("YYYY-MM-DD, inclusive"),
    "text_any": L(S(), "words or phrases; matches if any appears (literal, case and spacing ignored)"),
    "text_all": L(S(), "matches only if all appear"),
    "regex": S("one pattern, for codes and formats"),
    "amount_min": N("on parsed amounts"),
    "amount_max": N("on parsed amounts"),
}
FILTER_KEYS = tuple(FILTERS)
MAX_PAGE, MAX_GET, COUNT_PAGE = 200, 50, 500


def _filters(args):
    return {k: args[k] for k in FILTER_KEYS if args.get(k) not in (None, "", [])}


def _reject_unknown(args, extra):
    unknown = [k for k in args if k not in FILTERS and k not in extra]
    if not unknown:
        return
    hint = "; use sources, not source" if "source" in unknown else ""
    raise ToolError("bad_input", f"unknown argument {unknown[0]!r}{hint}; filters: {', '.join(FILTER_KEYS)}")


def _t1(ctx):
    if ctx.t1 is None:
        raise ToolError("not_ready", "the raw index is not built yet (run prep builds it)")
    return ctx.t1


def _guard(fn):
    def wrapped(ctx, args):
        try:
            return fn(ctx, args)
        except FilterError as e:
            raise ToolError(e.error, e.reason)
    return wrapped


@_guard
def facets(ctx, args):
    _reject_unknown(args, {"by", "top"})
    by = clean_enum(args.get("by"), FACET_BY)
    if by not in FACET_BY:
        raise ToolError("bad_input", f"by must be one of {', '.join(FACET_BY)}")
    top = max(1, min(int(args.get("top") or 30), 200))
    f = _filters(args)
    out = _t1(ctx).facets(f, by, top)
    out["query_id"] = ctx.counter.next("q")
    if out["total_items"] == 0:
        h = ctx.t1.unknown_label_hint(f)
        if h:
            out["hint"] = h
    return out


@_guard
def search(ctx, args):
    _reject_unknown(args, {"sort", "limit", "cursor"})
    limit = max(1, min(int(args.get("limit") or 50), MAX_PAGE))
    offset = int(args.get("cursor") or 0)
    sort = args.get("sort") or "date_asc"
    if sort not in ("date_asc", "date_desc"):
        raise ToolError("bad_input", "sort is date_asc or date_desc")
    f = _filters(args)
    total, items = _t1(ctx).search(f, sort, limit, offset)
    nxt = offset + len(items)
    out = dict(total_matched=total, items=items, next_cursor=str(nxt) if nxt < total else "", query_id=ctx.counter.next("q"))
    if args.get("limit") and int(args["limit"]) > MAX_PAGE:
        out["note"] = f"limit capped at {MAX_PAGE}; total_matched is the true total"
    if total == 0:
        h = ctx.t1.unknown_label_hint(f)
        if h:
            out["hint"] = h
    return out


def get(ctx, args):
    _reject_unknown(args, {"ids"})
    want = list(args.get("ids") or [])
    if len(want) > MAX_GET:
        raise ToolError("too_many", f"get takes up to {MAX_GET} ids; got {len(want)}")
    items, missing = _t1(ctx).get(want)
    return dict(items=items, not_found=missing, query_id=ctx.counter.next("q"))


def _key(row, distinct_by, rx):
    d = row["event_date"] or ""
    if distinct_by == "month":
        return d[:7] or None
    if distinct_by == "day":
        return d or None
    if distinct_by == "sender":
        return row["sender"]
    if distinct_by == "counterparty":
        return row["counterparty"]
    if distinct_by == "amount":
        v = row["first_amount"]
        return None if v is None else (str(int(v)) if float(v).is_integer() else str(v))
    m = rx.search((row["subject"] or "") + " " + (row["text"] or ""))
    return (m.group(1) if m and m.groups() else (m.group(0) if m else None))


@_guard
def count(ctx, args):
    _reject_unknown(args, {"definition", "distinct_by", "cursor"})
    definition = (args.get("definition") or "").strip()
    if not definition:
        raise ToolError("missing_input", "count needs a one-sentence definition of what is counted")
    distinct_by = args.get("distinct_by") or ""
    rx = None
    if distinct_by and distinct_by not in DISTINCT_BY:
        try:
            rx = re.compile(distinct_by, re.I)
        except re.error as e:
            raise ToolError("bad_regex", f"distinct_by is not one of {', '.join(DISTINCT_BY)} and not a valid regex: {e}")
    f = _filters(args)
    rows = _t1(ctx).rows(f)
    all_ids = [r["id"] for r in rows]
    groups = OrderedDict()
    if distinct_by:
        for r in rows:
            k = _key(r, distinct_by, rx)
            if k is not None:
                groups.setdefault(k, []).append(r["id"])
        groups = OrderedDict(sorted(groups.items(), key=lambda kv: str(kv[0])))
    n = len(groups) if distinct_by else len(all_ids)
    count_id = ctx.counter.next("count")
    record = dict(count_id=count_id, count=n, definition=definition, distinct_by=distinct_by or None, filters=f,
                  groups=[dict(key=k, ids=v) for k, v in groups.items()], ids=all_ids, total_items=len(all_ids))
    ctx.put(f"counts/{count_id.rsplit('/', 1)[1]}.json", record)
    offset = int(args.get("cursor") or 0)
    page = all_ids[offset:offset + COUNT_PAGE]
    nxt = offset + len(page)
    out = dict(record, ids=page, next_cursor=str(nxt) if nxt < len(all_ids) else "", query_id=ctx.counter.next("q"))
    if len(all_ids) == 0:
        h = ctx.t1.unknown_label_hint(f)
        if h:
            out["hint"] = h
    return out


def _bucket(d, b):
    if not d:
        return None
    if b == "day":
        return d
    if b == "month":
        return d[:7]
    y, m, dd = map(int, d.split("-"))
    iso = date(y, m, dd).isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


@_guard
def timeline(ctx, args):
    _reject_unknown(args, {"bucket"})
    b = args.get("bucket") or "month"
    if b not in ("day", "week", "month"):
        raise ToolError("bad_input", "bucket is day, week or month")
    rows = _t1(ctx).rows(_filters(args))
    agg = OrderedDict()
    for r in rows:
        k = _bucket(r["event_date"], b)
        a = agg.setdefault(k, dict(period=k, count=0, sum_amount=0.0, ids_sample=[]))
        a["count"] += 1
        if r["first_amount"] is not None:
            a["sum_amount"] = round(a["sum_amount"] + r["first_amount"], 2)
        if len(a["ids_sample"]) < 5:
            a["ids_sample"].append(r["id"])
    out_rows = sorted(agg.values(), key=lambda a: str(a["period"]))
    return dict(total_matched=len(rows), bucket=b, rows=out_rows, query_id=ctx.counter.next("q"))


def register(reg):
    reg.tool("t1_facets", "What is in the user's raw data: counts of items per label value (sender_type, msg_type, "
             "counterparty, entity, area, person, source, month), under optional filters. Use it first, before you know what to search for.",
             schema(dict(FILTERS, by=S("one of " + ", ".join(FACET_BY)), top=I("values to show, default 30, max 200")), ["by"]),
             roles=ROLES_READ)(facets)
    reg.tool("t1_search", "Find raw items (SMS, email, document pages, credit-report records, app records) by labels and words. "
             "Returns the true total_matched and one page; use next_cursor for more. Search by labels and payees first, words second.",
             schema(dict(FILTERS, sort=S("date_asc (default) or date_desc"), limit=I("page size, default 50, max 200"),
                         cursor=S("next_cursor from the previous page")), []), roles=ROLES_READ)(search)
    reg.tool("t1_get", "Read up to 50 items in full by ID.", schema(dict(ids=L(S(), "item IDs")), ["ids"]), roles=ROLES_READ)(get)
    reg.tool("t1_count", "Count items under filters, with a required one-sentence definition; optional distinct_by "
             "(month, day, sender, counterparty, amount, or a regex with one capture group). Returns a count_id to cite and every ID counted. "
             "Every count in a finding must come from here or from a calculator.",
             schema(dict(FILTERS, definition=S("what is counted, one sentence"), distinct_by=S("month | day | sender | counterparty | amount | <regex>"),
                         cursor=S("to page the IDs past 500")), ["definition"]), roles=ROLES_READ)(count)
    reg.tool("t1_timeline", "How often over time: items per day, week or month under filters, with summed amounts and sample IDs.",
             schema(dict(FILTERS, bucket=S("day | week | month")), ["bucket"]), roles=ROLES_READ)(timeline)
