"""T6 · propose_finding (docs/agent-v1/T6_propose_finding.md): the only way a finding enters the run.

Pure code. Accepts or rejects; never edits (P7). Runs only exact checks the investigator can fix at once (§6, K3).
Accepted: {status: proposed, finding_id, insight_key, warnings}. Rejected: {status: rejected, problems, checks_failed}.
The key is <area>:<normalised subject> (K2), computed by code (P10). A repeat of a stored finding (same key and title, or
same key and kind on a named subject) is refused (check 11) unless it lists the old finding in related.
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
    for i, c in enumerate(f.get("claims") or [], 1):
        sup = c.get("support") or []
        if sup and all(prefix(s) == "page" for s in sup):
            w.append(f"claim {i} rests on the profile page only: the auditor confirms it against the raw data")
    cut = ctx.run.data_cutoff or date.today().isoformat()
    since = (date.fromisoformat(cut[:10]) - timedelta(days=30)).isoformat()
    for m in ctx.memory.read("messages_sent"):
        if m.get("insight_key") == key and str(m.get("sent_at") or "")[:10] >= since:
            w.append(f"the key matches a message sent on {str(m.get('sent_at'))[:10]} (last 30 days)")
    return w


STORE_PHASES = ("propose", "investigate", "closing")


def _store(ctx, f, status, finding_id=None, warnings=None, tier0=None):
    """Write the model's finding. Investigator sessions store the standard structure as given."""
    key = f"{f.get('area') or 'unmapped'}:{C.norm_subject(f.get('subject') or 'general')}"
    fid = finding_id or ctx.counter.next("find")
    w = list(warnings or [])
    fd = Finding.from_dict(dict(f, finding_id=fid, insight_key=key, status=status, warnings=w))
    if not fd.produced_by:
        fd.produced_by = dict(step=ctx.trace.step)
    row = fd.to_dict()
    row["tier0"] = tier0 or dict(status="unchecked", warnings=w, checks=[])
    if finding_id:
        old = next((r for r in ctx.rows("findings.jsonl") if r.get("finding_id") == finding_id), None) or {}
        row = dict(old, **row)
        ctx.replace_row("findings.jsonl", row)
    else:
        ctx.append("findings.jsonl", row)
    return dict(status=status, finding_id=fid, insight_key=key, warnings=w)


def _remember_card_finding(ctx, finding_id):
    loaded = ctx.state.get("_cards_part") or ctx.get("cards/loaded.json") or {}
    part = loaded.get("part") if loaded.get("stage") == "card" else ""
    if not part or not finding_id:
        return
    extras = ctx.get("cards/finding_fields.json") or {}
    extras[finding_id] = dict(extras.get(finding_id) or {}, finding_id=finding_id, card_id=part)
    ctx.put("cards/finding_fields.json", extras)


def propose(ctx, args):
    # apply_card passes _phase "card" itself: ctx.state is shared by the requests running on one context, so the
    # dispatch-set phase can belong to another request
    args = dict(args or {})
    explicit = args.pop("_phase", None)
    phase = explicit or ctx.state.get("_session_phase")
    card_phase = phase == "card"
    if card_phase:
        phase = None  # card steps always run the full checks and store the finding
    fid_in = str(args.get("finding_id") or ctx.state.get("_finding_id") or "").strip()
    f = normalise({k: v for k, v in args.items() if k not in ("finding_id", "insight_key", "verification", "status")},
                  step=ctx.trace.step)
    lim = ctx.limits("investigator").get("max_proposals", 80)
    n = ctx.state.get("_t6_calls", 0) + (0 if card_phase else 1)
    ctx.state["_t6_calls"] = n
    # a sessions investigator shares one budget for the run; in cards mode every card shares the run context, so a
    # run-wide cap would refuse late cards: each card is held to two submits by cards_submit instead
    if not card_phase and n > lim:
        return dict(status="rejected", problems=["limit_reached"], checks_failed=[],
                    findings=len(ctx.rows("findings.jsonl")))
    if phase in STORE_PHASES:
        missing = [k for k in ("area", "title", "claims") if f.get(k) in (None, "", [], {})]
        if missing:
            return dict(status="rejected", problems=[f"standard finding needs {', '.join(missing)}"],
                        checks_failed=[], findings=len(ctx.rows("findings.jsonl")))
        if phase in ("propose", "closing"):
            return _store(ctx, f, "draft")
        if phase == "investigate" and fid_in:
            have = next((r for r in ctx.rows("findings.jsonl") if r.get("finding_id") == fid_in), None)
            if not have:
                return dict(status="rejected", problems=[f"no finding {fid_in} to investigate"],
                            checks_failed=[], findings=len(ctx.rows("findings.jsonl")))
            return _store(ctx, f, "proposed", finding_id=fid_in)
        return _store(ctx, f, "proposed")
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
        problems += C.c_card(ctx, f)
        problems += C.c_duplicate(ctx, f, f"{f.get('area')}:{C.norm_subject(f.get('subject') or 'general')}")
        problems += C.c12_saving_not_stock(ctx, f, cache)
        problems += C.c13_rate_on_nonbase(ctx, f, cache)
        problems += C.c14_superseded(ctx, f, cache)
        problems += C.c15_formula(ctx, f, cache)
        problems += C.c16_check_first(ctx, f)
        problems += C.c17_money_period(ctx, f, cache)
        problems += C.c18_account_attribution(ctx, f, cache)
        problems += C.c19_handoff(ctx, f)
        problems += C.c20_nothing_to_do(ctx, f)
        problems += C.c21_direction(ctx, f, cache)
        problems += C.c22_owed_money(ctx, f, cache)
        problems += C.c23_past_deadline(ctx, f)
        if not problems:  # the support check costs an LLM call: only when everything exact has passed
            problems += C.c5_knowledge(ctx, f, cache)
    else:
        warn = []
    if problems:
        return dict(status="rejected", problems=[f"[check {p['check']}] {p['problem']}" for p in problems],
                    checks_failed=sorted({p["check"] for p in problems}),
                    findings=len(ctx.rows("findings.jsonl")))
    key = f"{f['area']}:{C.norm_subject(f.get('subject') or 'general')}"
    w = warnings_for(ctx, f, key, warn)
    out = _store(ctx, f, "proposed", finding_id=None, warnings=w,
                 tier0=dict(status="passed", warnings=w,
                            checks=["fields", "ids", "numbers", "money", "knowledge", "person", "time", "howto", "subject"]))
    from smart_human.agent.tools.runtime import mark_candidate_proposed
    mark_candidate_proposed(ctx, out["finding_id"])
    if card_phase:
        _remember_card_finding(ctx, out["finding_id"])
    return out


CLAIM = O(dict(text=S("the facts, or why they matter; one or two sentences"), type=S("data | knowledge | derived"),
               support=L(S(), "IDs: raw (sms:, email:, doc:, bureau:, app:), fact:, page:<key>#L<n> (a profile page line), txn:, chk:, dossier f#### for data; ref:...#sN, r_*, w### for knowledge; calc:, count: or d### for derived"),
               numbers=L(O(dict(value=N(), source=S())), "optional: point a number at a specific source"),
               as_of=S("YYYY-MM-DD the claim is true as of"), strength=S("is | likely (likely must say so in words)")),
          req=("text", "type", "support", "as_of"))
FINDING = dict(
    area=S("from the area map"), subject=S("copied from a tool result: a counterparty, entity, bureau: account ID or vehicle number; 'general' if none"),
    kind=S("act | fix | save | check | question; or an opportunity label: avoid | recover | switch | use_existing | claim | entitlement | protect"), person=S("holder | family | unknown (unknown needs a question)"),
    depth=S("D1 fact surfaced | D2 facts connected | D3 sized, with a fix | D4 across areas and time"), title=S("the move, one line, as an instruction"),
    claims=L(CLAIM), money_at_stake=O(dict(amount=N(), value=N("alias of amount"), unit=S(), period=S(), source=S("calc: ID"))),
    deadline=O(dict(date=S(), what=S(), source=S())),
    action=dict(description="numbered what-to-do steps, one per line starting 1.; cite howto: IDs, or {text, cites}",
                oneOf=[dict(type="string"), O(dict(text=S(), cites=L(S(), "howto: and other IDs")))]),
    questions=L(O(dict(text=S(), why=S(), answers_expected=L(S())))),
    produced_by=dict(description="phase1..phase4, or {phase, checker, procedure}",
                     oneOf=[dict(type="string"), O(dict(phase=S(), checker=S(), procedure=S()))]),
    related=L(S()),
    finding_id=S("investigation only: the draft finding this session is updating"))


def register(reg):
    reg.tool("t6_propose_finding", "Return a finding in the standard structure, with evidence IDs on every claim. "
             "In an investigator session the model proposal is stored as given: propose sessions write a draft, "
             "and the investigation of that finding writes the proposed finding. "
             "On a platform one-area run with no session, code still checks fields, IDs, numbers, money, person, time, how-tos, subject and repeats.",
             schema(FINDING, ["area", "subject", "person", "depth", "title", "claims", "produced_by"]), roles=("investigator", "card"))(propose)
