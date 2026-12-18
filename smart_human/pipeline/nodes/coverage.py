"""Coverage node: coverage by institution for one run: what was read, how, and what was not. No answer key needed.

Reads the run's n4/n5/n6 outputs under ctx.run_dir.
Writes <run_dir>/COVERAGE.md and <run_dir>/coverage_by_institution.json
Per institution (banks first): money SMS, read by which source (rc1.9 / team / learned / one-off / generic reader / unread),
ledger rows, accounts with a balance chain and the share of intervals that close, statements read / unread and by which layout.
This is how a run on a user with no reference profile is judged.
"""
import collections
import json
import os

from smart_human.pipeline.context import NodeContext


def _jsonl(R, *p):
    return [json.loads(l) for l in open(os.path.join(R, *p))] if os.path.exists(os.path.join(R, *p)) else []


def _json(R, *p):
    return json.load(open(os.path.join(R, *p))) if os.path.exists(os.path.join(R, *p)) else {}


def run(ctx: NodeContext) -> None:
    """Entry point. ctx.run_dir is relative to the working directory (the runner chdirs there)."""
    R = ctx.run_dir
    lab = _jsonl(R, "n4", "labelled_messages.jsonl")
    led = _jsonl(R, "n5", "ledger.jsonl")
    acc = _json(R, "n5", "accounts.json")
    docs = _json(R, "n6", "documents.json") or []
    st = _json(R, "n6", "statements_log.json").get("docs", [])
    inst = collections.defaultdict(lambda: dict(type=None, money_sms=0, read=collections.Counter(), unread_examples=0, ledger_rows=0,
                                                accounts=[], statements=[]))
    for m in lab:
        if m["kind"] != "sms" or not m.get("money_like") or m.get("message_class") in ("marketing", "none"):
            continue
        k = m.get("institution") or m.get("sender_entity") or "?"
        x = inst[k]
        x["type"] = x["type"] or m.get("sender_type")
        x["money_sms"] += 1
        src = m.get("template_source")
        x["read"][src or ("generic reader" if m.get("generic_fields") else "unread")] += 1
    for r in led:
        if r.get("institution"):
            inst[r["institution"]]["ledger_rows"] += 1
    for k, a in acc.items():
        if a.get("intervals"):
            inst[a["institution"]]["accounts"].append(dict(last4=a["last4"], owner=a["owner"], intervals=a["intervals"], exact=a["intervals_exact"],
                                                           explained_pct=a.get("share_of_movement_explained")))
    byid = {d["doc_id"]: d for d in docs}
    for s in st:
        d = byid.get(s["doc"], {})
        inst[d.get("issuer_hint") or "statement (bank not named)"]["statements"].append(dict(doc=s["doc"], result=s["result"], layout=s.get("layout"), rows=s.get("rows")))
    out = {k: dict(v, read=dict(v["read"])) for k, v in inst.items()}
    json.dump(out, open(os.path.join(R, "coverage_by_institution.json"), "w"), indent=1)
    order = sorted(out.items(), key=lambda kv: (kv[1]["type"] not in ("bank", "card_issuer", "payment_app", "wallet"), -kv[1]["money_sms"]))
    L = ["# Coverage by institution", "", "| Institution | Type | Money SMS | Read by | Unread | Ledger rows | Balance chains (exact/intervals) | Statements |", "|---|---|---|---|---|---|---|---|"]
    for k, v in order:
        if not (v["money_sms"] or v["statements"] or v["ledger_rows"]):
            continue
        rd = ", ".join(f"{s} {n}" for s, n in sorted(v["read"].items(), key=lambda t: -t[1]) if s != "unread")
        ch = "; ".join(f"..{a['last4']} {a['exact']}/{a['intervals']}" for a in v["accounts"]) or "-"
        stx = "; ".join(f"{s['doc']} {s['result']}" + (f" ({s['layout']}, {s['rows']} rows)" if s["result"] == "read" else "") for s in v["statements"]) or "-"
        L.append(f"| {k} | {v['type'] or '?'} | {v['money_sms']} | {rd or '-'} | {v['read'].get('unread', 0)} | {v['ledger_rows']} | {ch} | {stx} |")
    tot = sum(v["money_sms"] for v in out.values())
    un = sum(v["read"].get("unread", 0) for v in out.values())
    L += ["", f"Money SMS {tot}; unread {un}. Statements read {sum(1 for s in st if s['result'] == 'read')} of {len(st)}."]
    open(os.path.join(R, "COVERAGE.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L[-1:]))
