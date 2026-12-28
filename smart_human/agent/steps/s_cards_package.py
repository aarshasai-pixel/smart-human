"""Cards-mode packaging: coverage, support/group/consolidate/repeats, tier0, ordering.

Sessions mode keeps the stubs. Nothing is dropped: a finding ends ready, held, removed, or on didnt_finish.
"""
import json
import re
from collections import OrderedDict

from smart_human.agent.dossier.prepare import investigator_mode, load_run
from smart_human.agent.steps.s05_cards import Engine, _ask, cfg_of
from smart_human.agent.tools.resolve import resolve
from smart_human.agent.tools.t6_propose import checks as C
from smart_human.agent.tools.t6_propose import area_ids

STOP = frozenset("your with this that from have will loan account amount should their which when into".split())
OPEN = ("draft", "proposed", "passed", "fixed")


def _open(ctx):
    return [f for f in ctx.rows("findings.jsonl") if f.get("status") in OPEN]


def _fields(ctx):
    return ctx.get("cards/finding_fields.json") or {}


def _save_fields(ctx, fields):
    ctx.put("cards/finding_fields.json", fields)


def _words(text):
    return {w for w in re.findall(r"[a-z]{4,}", str(text).lower()) if w not in STOP}


def move_carried(member, merged):
    mine = _words(" ".join([str(member.get("action") or "")] + [str(s) for s in member.get("steps") or []]))
    if len(mine) < 4:
        act = member.get("action")
        text = act.get("text") if isinstance(act, dict) else act
        mine = _words(text)
    if len(mine) < 4:
        return 1.0
    theirs = _words(" ".join([str(merged.get("claim") or ""), str(merged.get("title") or ""),
                              str((merged.get("action") or {}).get("text") if isinstance(merged.get("action"), dict)
                                  else merged.get("action") or "")]
                             + [str(s) for s in merged.get("steps") or []]))
    return len(mine & theirs) / len(mine)


def _support_ids(f):
    return {e for c in f.get("claims") or [] for e in c.get("support") or [] if isinstance(e, str)}


def urgent_apart(ctx, member, others):
    """True when an urgent finding (an area of risk tier A: overdue, freeze, fraud and the like) would be folded into
    a different topic: its area differs from every other member's and it shares no cited id with them. An urgent
    finding stays its own message; a real repeat that cites the same facts still merges."""
    tiers = {a.get("id"): a.get("risk_tier") for a in (ctx.assets.json("areas_v1.json") or {}).get("areas") or []}
    area = member.get("area")
    if tiers.get(area) != "A":
        return False
    if any(o.get("area") == area for o in others):
        return False
    return not any(_support_ids(member) & _support_ids(o) for o in others)


def coverage(ctx):
    """Step 6: every area with signal has a finding or a dismissed coverage row; one fill pass for gaps."""
    from smart_human.agent.tools.insight import _coverage_by_area
    am = ctx.get("area_map.json") or {}
    cov = _coverage_by_area(ctx)
    missing = [e["area"] for e in am.get("areas") or []
               if (e.get("status") == "has_signal" or e.get("has_signal")) and e["area"] not in cov]
    filled = []
    if missing and ctx.llm is not None:
        eng = Engine(ctx)
        eng.brief = ctx.get("cards/brief.json") or {}
        cards = []
        for area in missing:
            cards.append(dict(id=f"f{len(cards) + 1:03d}", group="coverage", area=area,
                              title=f"Anything to act on in {area}?",
                              question=f"Is there a finding or a clear no for area {area}?",
                              evidence_ids=[], confirms="a concrete move", kills="nothing to act on"))
        if cards:
            eng.investigate_cards(cards)
            filled = missing
            cov = _coverage_by_area(ctx)
            still = [a for a in missing if a not in cov]
            for area in still:
                ctx.append("coverage.jsonl", dict(area=area, status="nothing_found", finding_ids=[], query_ids=[],
                                                  note="fill pass found nothing to act on", dismissed=True))
    cov = _coverage_by_area(ctx)
    need = [e["area"] for e in am.get("areas") or [] if e.get("status") == "has_signal" or e.get("has_signal")]
    still = [a for a in need if a not in cov]
    for area in still:
        ctx.run.didnt_finish.append(dict(item=f"area:{area}", reason="no finding and no dismissed coverage row"))
    rep = dict(needed=len(need), covered=len(need) - len(still), missing=still, filled=filled)
    ctx.put("coverage_report.json", rep)
    return dict(status="done", note=f"{rep['covered']}/{rep['needed']} areas with signal covered", **rep)


RAW_REF = re.compile(r"^(sms|email|doc|bureau|app):")


def _raw_lines(ctx, ids, chars=300):
    """Raw messages, emails and bureau rows cited by id: their date, sender and text, trimmed."""
    t1 = getattr(ctx, "t1", None)
    if not ids or t1 is None:
        return [], list(ids)
    try:
        items, missing = t1.get(list(ids))
    except Exception:
        return [], list(ids)
    lines = [f"{it.get('id')} [{it.get('source')}] {it.get('event_date') or ''} {it.get('sender') or ''}: "
             f"{' '.join(str(it.get('text') or '').split())[:chars]}" for it in items]
    return lines, list(missing)


def _cited(ctx, finding):
    """Everything the finding cites, resolved: dossier facts, derived values, public values (r_*, w###), and raw
    messages, emails and bureau rows; plus newer values of the cited facts. An id that cannot be shown is listed in
    not_shown, so the judge does not take a missing line as a missing fact."""
    from smart_human.agent.tools.t7_dossier import is_dossier_id, lookup_rows
    dossier = load_run(ctx) or {}
    facts = dossier.get("facts")
    derived = dossier.get("derived")
    ids = list(dict.fromkeys(C._cited_ids(finding)))
    f_ids = [i for i in ids if re.match(r"^f\d", str(i))]
    cited_facts = facts.cited_text(f_ids) if facts and f_ids else ""
    cited_derived = [derived.line(derived.by_id[i]) for i in ids if derived and i in derived.by_id]
    other = [i for i in ids if is_dossier_id(i) and not re.match(r"^f\d", str(i)) and not (derived and i in derived.by_id)]
    rows, missing = lookup_rows(ctx, other) if other else ([], [])
    public = [f"{r.get('id')}: {r.get('field')} = {r.get('value')}" + (f" (as of {r['as_of']})" if r.get("as_of") else "")
              + (f" [{r['note']}]" if r.get("note") else "") for r in rows]
    raw, raw_missing = _raw_lines(ctx, [i for i in ids if RAW_REF.match(str(i))])
    known = set(f_ids) | {i for i in ids if derived and i in derived.by_id} | {r.get("id") for r in rows}
    known |= {i for i in ids if RAW_REF.match(str(i))} - set(raw_missing)
    if facts and f_ids:
        known -= {i for i in f_ids if not facts.by_id.get(i)}
    not_shown = [i for i in ids if i not in known] + [m for m in missing if m not in ids]
    out = dict(id=finding["finding_id"], title=finding.get("title"),
               claim=" ".join(c.get("text") or "" for c in finding.get("claims") or []),
               cited_facts=cited_facts, cited_derived=cited_derived)
    if public:
        out["cited_public_values"] = public
    if raw:
        out["cited_raw"] = raw
    newer = C.newer_values(ctx, f_ids)
    if newer:
        out["newer_values"] = [f"{n['cited']} ({n['cited_value']}, {n['cited_as_of']}) is older than {n['newer']} "
                               f"({n['value']}, {n['as_of']}), {n['field']}" for n in newer]
    if not_shown:
        out["not_shown"] = list(dict.fromkeys(not_shown))
    return out


def support(ctx):
    rows = _open(ctx)
    size = int(cfg_of(ctx).get("support_batch_size") or 6)
    batches = [rows[i:i + size] for i in range(0, len(rows), size)]
    from smart_human.agent.tools.cards_stage import answered_ids, apply_support, expected_ids, stage_input
    ctx.put("cards/support_batches.json", {"ids": [[f["finding_id"] for f in b] for b in batches]})
    for i, batch in enumerate(batches):
        part = f"s{i + 1}"
        got, _ = stage_input(ctx, "support", part)
        user = (got or {}).get("input") or json.dumps([_cited(ctx, f) for f in batch], ensure_ascii=False, indent=1)
        res = _ask(ctx, "finding_support", "support", user, require=("verdicts",)) or {"verdicts": []}
        missing = [x for x in expected_ids(ctx, "support", part) if x not in answered_ids("support", res)]
        if missing:
            again = _ask(ctx, "finding_support", "support",
                         user + "\n\nAnswer only these finding ids: " + ", ".join(missing),
                         require=("verdicts",)) or {"verdicts": []}
            have = {v.get("id"): v for v in res.get("verdicts") or []}
            for v in again.get("verdicts") or []:
                have[v.get("id")] = v
            res = dict(res, verdicts=list(have.values()))
        apply_support(ctx, res, part)
    return list(ctx.get("cards/support.json") or [])


def group_stories(ctx, prompt="group"):
    rows = _open(ctx)
    listing = json.dumps([dict(id=f["finding_id"], title=f.get("title"),
                               claim=" ".join(c.get("text") or "" for c in f.get("claims") or []),
                               evidence_ids=[s for c in f.get("claims") or [] for s in c.get("support") or []])
                          for f in rows], ensure_ascii=False, indent=1)
    from smart_human.agent.tools.cards_stage import answered_ids, apply_group, expected_ids, stage_input
    got, _ = stage_input(ctx, prompt if prompt in ("group", "repeats") else "group")
    user = (got or {}).get("input") or f"## Insights ({len(rows)})\n{listing}"
    res = _ask(ctx, prompt, prompt, user, require=("stories",)) or {"stories": []}
    missing = [x for x in expected_ids(ctx, prompt, "") if x not in answered_ids(prompt, res)]
    if missing:
        again = _ask(ctx, prompt, prompt, user + "\n\nPlace only these finding ids: " + ", ".join(missing),
                     require=("stories",)) or {"stories": []}
        res = dict(res, stories=list(res.get("stories") or []) + list(again.get("stories") or []))
    apply_group(ctx, res, prompt=prompt)
    return _fields(ctx)


def consolidate(ctx):
    rows = _open(ctx)
    fields = _fields(ctx)
    groups = OrderedDict()
    for f in rows:
        key = re.sub(r"\W+", " ", str((fields.get(f["finding_id"]) or {}).get("story") or f["finding_id"]).lower()).strip()
        groups.setdefault(key or f["finding_id"], []).append(f)
    log = {}
    for key, members in groups.items():
        if len(members) < 2:
            continue
        cards = [dict(id=f["finding_id"], title=f.get("title"),
                      claim=" ".join(c.get("text") or "" for c in f.get("claims") or []),
                      action=(f.get("action") or {}).get("text"),
                      evidence_ids=[s for c in f.get("claims") or [] for s in c.get("support") or []])
                 for f in members]
        from smart_human.agent.tools.cards_stage import stage_input
        ctx.put("cards/stories_built.json", {"stories": {key: [f["finding_id"] for f in members]}})
        got, _ = stage_input(ctx, "consolidate", key)
        user = (got or {}).get("input") or (
            f"## Story: {key}\n## The {len(members)} insights in this story\n{json.dumps(cards, ensure_ascii=False, indent=1)}")
        res = _ask(ctx, f"consolidate:{members[0]['finding_id']}", "consolidate", user, require=("insights",)) or {}
        apart = []
        covered = set()
        for ins in res.get("insights") or []:
            mids = [m for m in ins.get("member_ids") or [] if m in {f["finding_id"] for f in members}]
            if len(mids) < 2:
                continue
            kept_apart, joined = merge_members(ctx, members, mids, ins, fields)
            apart += kept_apart
            covered |= set(joined)
        log[key] = dict(members=[f["finding_id"] for f in members], kept_apart=apart, merged=sorted(covered))
    ctx.put("cards/consolidated.json", log)
    return log


def package(ctx):
    if ctx.llm is None:
        return dict(status="skipped", note="no LLM provider configured")
    support(ctx)
    group_stories(ctx, "group")
    consolidate(ctx)
    group_stories(ctx, "repeats")
    consolidate(ctx)
    n = len(_open(ctx))
    return dict(status="done", note=f"{n} open finding(s) after packaging", findings=n)


def depth_rank(f, extra=None):
    """How much a finding carries, to pick the member that survives a merge: a priced move, steps in the person's own
    figures (a number, an id or an account) and claims count for it; steps that hand a check back count against."""
    steps = list((extra or {}).get("steps") or C._steps(f))
    formula = f.get("money_formula") or (f.get("money_at_stake") or {}).get("formula")
    personal = sum(1 for st in steps if re.search(r"\d", str(st)))
    handed = sum(1 for st in steps if C.HANDOFF.search(str(st)) or C.CONTACT_ASK.search(str(st)))
    return (2 if formula else 0) + personal - handed + 0.5 * len(f.get("claims") or [])


def merge_members(ctx, members, mids, ins, fields):
    """Merge the members of one consolidated insight into the deepest one. A member whose move the survivor's own text
    does not carry, or an urgent one that would fold into another topic, stays apart. Returns (kept_apart, merged)."""
    by_id = {f["finding_id"]: f for f in members}
    rows = {f["finding_id"]: f for f in ctx.rows("findings.jsonl")}
    keep = max(mids, key=lambda m: (depth_rank(rows.get(m) or by_id[m], fields.get(m)), -mids.index(m)))
    lead = rows[keep]
    lead_text = dict(title=lead.get("title"), claim=" ".join(c.get("text") or "" for c in lead.get("claims") or []),
                     action=lead.get("action"), steps=list((fields.get(keep) or {}).get("steps") or C._steps(lead)))
    apart, joined = [], []
    for mid in mids:
        if mid == keep:
            continue
        member = by_id[mid]
        extra = fields.get(mid) or {}
        share = move_carried(dict(member, steps=extra.get("steps"), action=member.get("action")), lead_text)
        others = [by_id[o] for o in mids if o != mid]
        if share < 0.3:
            apart.append(dict(member=mid, move_carried=round(share, 2)))
        elif urgent_apart(ctx, member, others):
            apart.append(dict(member=mid, urgent_other_topic=True))
        else:
            joined.append(mid)
    if not joined:
        return apart, []
    for mid in joined:
        ctx.replace_row("findings.jsonl", dict(rows[mid], status="removed", status_reason=f"merged into {keep}",
                                               related=[keep]))
    lead = dict(lead, title=(ins or {}).get("title") or lead.get("title"),
                related=sorted(set((lead.get("related") or []) + joined)))
    ctx.replace_row("findings.jsonl", lead)
    return apart, joined


def join_same_evidence(rows, fields, min_shared=2, min_share=0.5):
    """Findings that cite the same facts are one story even when the grouping step missed it: two or more shared
    cited ids (public r_ and w values excluded) covering at least half of the smaller finding's ids."""
    ids = {f["finding_id"]: {e for e in _support_ids(f) if not re.match(r"^(r_|w\d)", str(e))} for f in rows}
    label = {f["finding_id"]: (fields.get(f["finding_id"]) or {}).get("story") or f["finding_id"] for f in rows}
    order = [f["finding_id"] for f in rows]
    for i, a in enumerate(order):
        for b in order[i + 1:]:
            both = ids[a] & ids[b]
            small = min(len(ids[a]), len(ids[b]))
            if label[a] != label[b] and len(both) >= min_shared and small and len(both) / small >= min_share:
                old = label[b]
                for k in order:
                    if label[k] == old:
                        label[k] = label[a]
    for fid, lab in label.items():
        fields.setdefault(fid, {})["story"] = lab
    return fields


def _tier0_one(ctx, f):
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
        problems += C.c12_saving_not_stock(ctx, f, cache)
        problems += C.c13_rate_on_nonbase(ctx, f, cache)
        problems += C.c14_superseded(ctx, f, cache)
        problems += C.c15_formula(ctx, f, cache)
        problems += C.c16_check_first(ctx, f)
        problems += C.c17_money_period(ctx, f, cache)
        problems += C.c18_account_attribution(ctx, f, cache)
    return problems


def tier0(ctx):
    held = []
    for f in list(_open(ctx)):
        problems = _tier0_one(ctx, f)
        if problems:
            reason = "; ".join(p["problem"] for p in problems[:4])
            ctx.replace_row("findings.jsonl", dict(f, status="held", status_reason=reason,
                                                   tier0=dict(status="failed", problems=[p["problem"] for p in problems])))
            held.append(f["finding_id"])
        else:
            ctx.replace_row("findings.jsonl", dict(f, tier0=dict(status="passed",
                                                                checks=["fields", "ids", "numbers", "money", "person",
                                                                        "time", "howto", "subject", "card"])))
    ctx.put("cards/tier0.json", dict(held=held, checked=len(ctx.rows("findings.jsonl"))))
    return dict(status="done", note=f"{len(held)} held by tier0", held=len(held))


def ordering(ctx):
    rows = [f for f in ctx.rows("findings.jsonl") if f.get("status") in ("proposed", "passed", "held", "removed")]
    listing = [dict(id=f["finding_id"], title=f.get("title"), status=f.get("status"),
                    claim=" ".join(c.get("text") or "" for c in f.get("claims") or []))
               for f in rows if f.get("status") in ("proposed", "passed")]
    brief = ctx.get("cards/brief.json") or {}
    res = {"order": []}
    if ctx.llm is not None and listing:
        from smart_human.agent.tools.cards_stage import stage_input
        got, _ = stage_input(ctx, "prioritize")
        user = (got or {}).get("input") or (
            f"## Brief\n{brief.get('summary', '')}\n\n## Checked insights\n{json.dumps(listing, ensure_ascii=False, indent=1)}")
        res = _ask(ctx, "prioritize", "prioritize", user, require=("order",)) or {"order": []}
    fields = _fields(ctx)
    seen, order = set(), []
    for o in res.get("order") or []:
        fid = o.get("id")
        row = next((f for f in ctx.rows("findings.jsonl") if f.get("finding_id") == fid), None)
        if not row or fid in seen:
            continue
        route = "note" if str(o.get("route") or "").lower() == "note" else "send"
        fields.setdefault(fid, {})["route"] = route
        fields[fid]["why_here"] = o.get("why_here")
        ctx.replace_row("findings.jsonl", dict(row, route=route))
        order.append(fid)
        seen.add(fid)
    for f in listing:
        if f["id"] not in seen:
            row = next(r for r in ctx.rows("findings.jsonl") if r["finding_id"] == f["id"])
            fields.setdefault(f["id"], {})["route"] = "send"
            ctx.replace_row("findings.jsonl", dict(row, route="send"))
            order.append(f["id"])
    _save_fields(ctx, fields)
    bundle = review_bundle(ctx, order)
    ctx.put("review_bundle.json", bundle)
    ctx.put("cards/order.json", dict(order=order, model=res))
    return dict(status="done", note=f"{len(order)} ordered; {sum(1 for f in ctx.rows('findings.jsonl') if f.get('route')=='send')} send",
                ordered=len(order))


def review_bundle(ctx, order=None):
    fields = _fields(ctx)
    unfinished = {d.get("item") for d in ctx.run.didnt_finish}
    items = []
    seen = set()
    for f in ctx.rows("findings.jsonl"):
        fid = f["finding_id"]
        seen.add(fid)
        status = f.get("status")
        if status == "removed":
            state, reason = "removed", f.get("status_reason") or "removed"
        elif status == "held":
            state, reason = "held", f.get("status_reason") or "held"
        elif fid in unfinished:
            state, reason = "did_not_finish", next((d.get("reason") for d in ctx.run.didnt_finish if d.get("item") == fid), "")
        else:
            state, reason = "ready", ""
        items.append(dict(finding_id=fid, state=state, reason=reason, route=f.get("route") or (fields.get(fid) or {}).get("route"),
                          title=f.get("title"), status=status,
                          support=(fields.get(fid) or {}).get("support")))
    for d in ctx.run.didnt_finish:
        if d.get("item") not in seen:
            items.append(dict(finding_id=d.get("item"), state="did_not_finish", reason=d.get("reason"), route=None,
                              title="", status=""))
    return dict(context_id=ctx.run.run_id, order=order or [i["finding_id"] for i in items], items=items,
                counts=dict(ready=sum(1 for i in items if i["state"] == "ready"),
                            held=sum(1 for i in items if i["state"] == "held"),
                            removed=sum(1 for i in items if i["state"] == "removed"),
                            did_not_finish=sum(1 for i in items if i["state"] == "did_not_finish")))


def send_ids(ctx):
    routes = set(cfg_of(ctx).get("audit_routes") or ["send"])
    out = []
    for f in ctx.rows("findings.jsonl"):
        if f.get("status") != "proposed":
            continue
        route = f.get("route") or "send"
        if route in routes:
            out.append(f["finding_id"])
    return out


def dispatch(ctx, cards_fn, stub_fn):
    if investigator_mode(ctx) in ("cards", "platform_cards"):
        return cards_fn(ctx)
    return stub_fn(ctx)
