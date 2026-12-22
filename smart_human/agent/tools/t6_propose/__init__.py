"""T6 · propose_finding (docs/agent-v1/T6_propose_finding.md): the only way a finding enters the run.

Pure code. Accepts or rejects; never edits (P7). Runs only exact checks the investigator can fix at once (§6, K3).
Accepted: {status: proposed, finding_id, insight_key, warnings}. Rejected: {status: rejected, problems, checks_failed}.
The key is <area>:<normalised subject> (K2), computed by code (P10). Several findings with one key are all accepted;
dedupe merges them later (rule 5).
"""
from datetime import date, timedelta

import re

from smart_human.agent.core.assets import AREAS
from smart_human.agent.model.ids import prefix
from smart_human.agent.model.objects import Finding
from smart_human.agent.tools.base import L, N, O, S, schema
from smart_human.agent.tools.resolve import resolve
from smart_human.agent.tools.t6_propose import checks as C

HOWTO_ID = re.compile(r"howto:[a-z0-9_]+")


def area_ids(ctx):
    am = ctx.get("area_map.json")
    if am and am.get("areas"):
        return {a["area"] for a in am["areas"]} | {"unmapped"}
    return {a["id"] for a in ctx.assets.json(AREAS).get("areas", [])} | {"unmapped"}


def normalise(f, step=""):
    """Prompt shape -> stored shape. Runs before the checks."""
    f = dict(f)
    m = f.get("money_at_stake")
    if isinstance(m, dict):
        m = dict(m)
        if m.get("amount") in (None, "") and m.get("value") not in (None, ""):
            m["amount"] = m["value"]
        m.pop("value", None)
        if not m.get("unit"):
            m["unit"] = "INR"
        f["money_at_stake"] = m
    act = f.get("action")
    if isinstance(act, str):
        f["action"] = dict(text=act, cites=HOWTO_ID.findall(act))
    pb = f.get("produced_by")
    if isinstance(pb, str):
        m = re.fullmatch(r"phase\s*([1-4])", pb.strip(), re.I)
        f["produced_by"] = dict(phase=m.group(1) if m else pb)
    elif not pb:
        f["produced_by"] = dict(step=step)
    return f


def warnings_for(ctx, f, key, warn):
    w = list(warn)
    if f.get("depth") in ("D3", "D4") and not any(prefix(s) == "calc" for c in f.get("claims") or [] for s in c.get("support") or []):
        w.append(f"depth {f['depth']} with no calc: anywhere")
    money = f.get("money_at_stake") or {}
    if not (f.get("deadline") or {}).get("date") and money.get("amount") in (None, "") and money.get("value") in (None, ""):
        w.append("no deadline and no money at stake")
    if not f.get("kind"):
        w.append("kind is empty")
    cut = ctx.run.data_cutoff or date.today().isoformat()
    since = (date.fromisoformat(cut[:10]) - timedelta(days=30)).isoformat()
    for m in ctx.memory.read("messages_sent"):
        if m.get("insight_key") == key and str(m.get("sent_at") or "")[:10] >= since:
            w.append(f"the key matches a message sent on {str(m.get('sent_at'))[:10]} (last 30 days)")
    return w


def propose(ctx, args):
    f = normalise({k: v for k, v in args.items() if k not in ("finding_id", "insight_key", "verification", "status")},
                  step=ctx.trace.step)
    lim = ctx.limits("investigator").get("max_proposals", 80)
    n = ctx.state.get("_t6_calls", 0) + 1
    ctx.state["_t6_calls"] = n
    if n > lim:
        return dict(status="rejected", problems=["limit_reached"], checks_failed=[])
    cache_d = {}

    def cache(i):
        if i not in cache_d:
            cache_d[i] = resolve(ctx, i)
        return cache_d[i]

    problems = C.c1_fields(ctx, f, area_ids(ctx))
    if not any(p["check"] == 1 and "missing" in p["problem"] and "claims" in p["problem"] for p in problems):
        problems += C.c2_ids(ctx, f, cache)
        p3, warn = C.c3_numbers(ctx, f, cache)
        problems += p3
        problems += C.c4_money(ctx, f, cache)
        problems += C.c6_person(ctx, f)
        problems += C.c7_time(ctx, f)
        problems += C.c8_howto(ctx, f, cache)
        problems += C.c_subject(ctx, f)
        if not problems:  # the support check costs an LLM call: only when everything exact has passed
            problems += C.c5_knowledge(ctx, f, cache)
    else:
        warn = []
    if problems:
        return dict(status="rejected", problems=[f"[check {p['check']}] {p['problem']}" for p in problems],
                    checks_failed=sorted({p["check"] for p in problems}))
    key = f"{f['area']}:{C.norm_subject(f.get('subject') or 'general')}"
    fid = ctx.counter.next("find")  # tagged per process in the HTTP service; a retried call is answered by its idempotency key
    w = warnings_for(ctx, f, key, warn)
    fd = Finding.from_dict(dict(f, finding_id=fid, insight_key=key, status="proposed", warnings=w))
    if not fd.produced_by:
        fd.produced_by = dict(step=ctx.trace.step)
    row = fd.to_dict()
    row["tier0"] = dict(status="passed", warnings=w,
                        checks=["fields", "ids", "numbers", "money", "knowledge", "person", "time", "howto", "subject"])
    ctx.append("findings.jsonl", row)
    return dict(status="proposed", finding_id=fid, insight_key=key, warnings=w)


CLAIM = O(dict(text=S("the claim in one sentence"), type=S("data | knowledge | derived"),
               support=L(S(), "IDs: raw (sms:, email:, doc:, bureau:, app:), fact:, txn:, chk: for data; ref:...#sN for knowledge; calc: or count: for derived"),
               numbers=L(O(dict(value=N(), source=S())), "optional: point a number at a specific source"),
               as_of=S("YYYY-MM-DD the claim is true as of"), strength=S("is | likely (likely must say so in words)")),
          req=("text", "type", "support", "as_of"))
FINDING = dict(
    area=S("from the area map"), subject=S("copied from a tool result: a counterparty, entity, bureau: account ID or vehicle number; 'general' if none"),
    kind=S("free label for the type of finding"), person=S("holder | family | unknown (unknown needs a question)"),
    depth=S("D1 fact surfaced | D2 facts connected | D3 sized, with a fix | D4 across areas and time"), title=S("one line"),
    claims=L(CLAIM), money_at_stake=O(dict(amount=N(), value=N("alias of amount"), unit=S(), period=S(), source=S("calc: ID"))),
    deadline=O(dict(date=S(), what=S(), source=S())),
    action=dict(description="a string citing howto: IDs, or {text, cites}",
                oneOf=[dict(type="string"), O(dict(text=S(), cites=L(S(), "howto: and other IDs")))]),
    questions=L(O(dict(text=S(), why=S(), answers_expected=L(S())))),
    produced_by=dict(description="phase1..phase4, or {phase, checker, procedure}",
                     oneOf=[dict(type="string"), O(dict(phase=S(), checker=S(), procedure=S()))]),
    related=L(S()))


def register(reg):
    reg.tool("t6_propose_finding", "The only way to return a finding. Code checks it at once: fields, every cited ID exists, every number in "
             "a claim is in that claim's cited sources, money at stake from a calc:, knowledge from a found reference whose quote supports it, "
             "a question when the person is unknown, as_of dates, approved how-tos, and the subject. Rejections say what to fix; fix and resubmit.",
             schema(FINDING, ["area", "subject", "person", "depth", "title", "claims", "produced_by"]), roles=("investigator",))(propose)
