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


def _cited(ctx, finding):
    dossier = load_run(ctx) or {}
    facts = dossier.get("facts")
    derived = dossier.get("derived")
    ids = [s for c in finding.get("claims") or [] for s in c.get("support") or []]
    cited_facts = facts.cited_text([i for i in ids if str(i).startswith("f")]) if facts else ""
    cited_derived = []
    if derived:
        cited_derived = [derived.line(derived.by_id[i]) for i in ids if i in derived.by_id]
    return dict(id=finding["finding_id"], title=finding.get("title"),
                claim=" ".join(c.get("text") or "" for c in finding.get("claims") or []),
                cited_facts=cited_facts, cited_derived=cited_derived)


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
            merged_text = dict(title=ins.get("title"), claim=ins.get("claim"), action=ins.get("action"),
                               steps=ins.get("steps") or [])
            keep_apart = []
            for mid in mids:
                member = next(f for f in members if f["finding_id"] == mid)
                extra = fields.get(mid) or {}
                share = move_carried(dict(member, steps=extra.get("steps"), action=member.get("action")), merged_text)
                if share < 0.3:
                    keep_apart.append(mid)
                    apart.append(dict(member=mid, move_carried=round(share, 2)))
            if keep_apart:
                continue
            keep = mids[0]
            for mid in mids[1:]:
                row = next(f for f in ctx.rows("findings.jsonl") if f["finding_id"] == mid)
                ctx.replace_row("findings.jsonl", dict(row, status="removed",
                                                       status_reason=f"merged into {keep}", related=[keep]))
                covered.add(mid)
            lead = next(f for f in ctx.rows("findings.jsonl") if f["finding_id"] == keep)
            if ins.get("title"):
                lead = dict(lead, title=ins["title"])
            ctx.replace_row("findings.jsonl", lead)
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
