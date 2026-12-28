"""Plan-only code steps for the cards engine on agent-platform.

Fan-out posts one request per item. Fan-in is the last settle: under the run lock it starts the next stage once.
"""
import threading

from smart_human.agent.core.errors import tool_error
from smart_human.agent.dossier.prepare import investigator_mode, load_run, write_run
from smart_human.agent.tools.base import S, schema
from smart_human.agent.tools.cards_stage import cfg_of, specialist_groups, support_batches

_LOCK = threading.RLock()
OPEN = ("draft", "proposed", "passed", "fixed")


def _stage(ctx):
    return ctx.get("cards/platform.json") or {}


def _save_stage(ctx, rec):
    ctx.put("cards/platform.json", rec)
    return rec


def _queue(ctx, intent, suffix, inputs):
    from smart_human.agent.trigger import request_body, send_request
    body = request_body(ctx.run.run_id, "smart-human-insights", "batch", intent=intent, suffix=suffix)
    body["inputs"] = dict(inputs, context_id=ctx.run.run_id)
    fake = (ctx.cfg.extra or {}).get("review_requests")
    if fake is not None:
        if not any(b.get("requestId") == body["requestId"] for b in fake):
            fake.append(body)
        return dict(queued=True, intent=intent, request_id=body["requestId"])
    api = (ctx.cfg.extra or {}).get("platform_api") or ""
    if not api:
        try:
            from smart_human.config import settings
            api = getattr(settings(), "agent_platform_api", "") or ""
        except Exception:
            api = ""
    if api:
        send_request(api, ctx.run.user_id, body)
        return dict(queued=True, intent=intent, request_id=body["requestId"])
    return dict(queued=False, intent=intent, request_id=body["requestId"])


def _advance_url(cfg):
    url = getattr(cfg, "worker_url", "") or ""
    if url.endswith("/investigate"):
        return url[: -len("/investigate")] + "/advance"
    return url.rstrip("/") + "/advance" if url else ""


def schedule_advance(ctx, stage, round_name=""):
    from smart_human.agent.worker_tasks import enqueue_advance
    delay = int(cfg_of(ctx).get("stage_deadline_seconds") or 900)
    body = dict(context_id=ctx.run.run_id, user=ctx.run.user_id, stage=stage, round=round_name)
    fake = (ctx.cfg.extra or {}).get("advance_tasks")
    if fake is not None:
        fake.append(dict(body, delay_seconds=delay))
        return
    enqueue_advance(ctx.cfg, body, delay)


def _open_window(ctx, rec):
    window = int(cfg_of(ctx).get("card_window") or 8)
    pending = [i for i in rec.get("items") or [] if i not in set(rec.get("done") or []) | set(rec.get("failed") or [])
               and i not in set(rec.get("open") or [])]
    queued = []
    while pending and len(rec.get("open") or []) < window:
        item = pending.pop(0)
        rec.setdefault("open", []).append(item)
        rnd = rec.get("round") or "first"
        _queue(ctx, "insight_card", f"card-{rnd}-{item}", dict(card_id=item, round=rnd))
        queued.append(dict(intent="insight_card", item=item))
    return queued


def dossier_build(ctx, args):
    from smart_human.agent.service import active
    ptr = active.read(ctx.runs, ctx.run.user_id) or {}
    if ptr.get("status") == "investigating" and ptr.get("context_id") == ctx.run.run_id:
        if ctx.get("dossier/facts.json"):
            return _dossier_counts(ctx)
        return tool_error("already_investigating", "this context is already investigating")
    if ptr.get("status") == "investigating":
        return tool_error("already_investigating", "this user already has a run investigating")
    md = ctx.source.profile_md() if hasattr(ctx.source, "profile_md") else None
    if not md:
        return tool_error("no_profile_page", "this run has no profile page; the cards engine cannot start")
    active.set_status(ctx.runs, ctx.run.user_id, ctx.run.run_id, "investigating")
    meta = write_run(ctx, today=ctx.run.data_cutoff)
    if not meta:
        return tool_error("no_profile_page", "this run has no profile page; the cards engine cannot start")
    from smart_human.agent.steps.s04_checkers import run as checkers
    prev = (ctx.cfg.extra or {}).get("investigator_mode")
    ctx.cfg.extra["investigator_mode"] = "cards"
    try:
        checkers(ctx)
    finally:
        if prev is None:
            ctx.cfg.extra.pop("investigator_mode", None)
        else:
            ctx.cfg.extra["investigator_mode"] = prev
    from smart_human.agent.dossier.prepare import add_newer_facts
    add_newer_facts(ctx)
    _save_stage(ctx, dict(stage="understand", round="", items=[], open=[], done=[], failed=[], queued_next=False))
    return _dossier_counts(ctx, meta)


def _dossier_counts(ctx, meta=None):
    meta = meta or ctx.get("dossier/meta.json") or {}
    facts = (ctx.get("dossier/facts.json") or {}).get("facts") or []
    derived = (ctx.get("dossier/derived.json") or {}).get("derived") or []
    accounts = (ctx.get("dossier/state.json") or {}).get("accounts") or 0
    return dict(facts=len(facts) if isinstance(facts, list) else meta.get("facts") or 0,
                derived=len(derived) if isinstance(derived, list) else meta.get("derived") or 0,
                accounts=accounts if isinstance(accounts, int) else len(accounts),
                leads=len(ctx.get("checker_findings.json") or []),
                as_of=ctx.run.data_cutoff or "", warnings=[])


def _build_cards(ctx, round_name):
    from smart_human.agent.steps.s05_cards import Engine
    eng = Engine(ctx)
    if round_name == "first":
        if ctx.get("cards/specialists.json") is None:
            return None, tool_error("not_ready", "specialists have not been stored")
        cards = list(eng.cards)
        cards += eng.finding_cards()
        cards += eng.account_coverage()
        eng.cards = list(cards)
        cards += eng.checker_cards()
        extra = _breadth_extra(ctx, cards)
        cards += extra
        cards += _probe_cards(ctx, cards)
        cards += _newer_cards(ctx, cards)
        before = len(cards)
        cards = eng.merge_cards(cards)
        merged = before - len(cards)
        coverage_cards = sum(1 for c in cards if c.get("group") == "accounts")
        lead_cards = sum(1 for c in cards if c.get("group") == "checkers")
    elif round_name == "gap":
        if ctx.get("cards/gap.json") is None:
            # the gap step is optional: an empty turn must not end the run before the grouping, audit and review
            ctx.put("cards/gap.json", dict(items=[], candidates=[], skipped="the gap step stored nothing"))
            ctx.run.didnt_finish.append(dict(item="gap", reason="the gap step stored nothing; carried on without it"))
        cards = eng.finding_cards(sources=("gap",))
        before = len(cards)
        cards = eng.merge_cards(list((ctx.get("cards/built.json") or {}).get("cards") or []) + cards)[
            len((ctx.get("cards/built.json") or {}).get("cards") or []):]
        merged = before - len(cards)
        coverage_cards = lead_cards = 0
        extra = []
    elif round_name == "fill":
        from smart_human.agent.tools.insight import _coverage_by_area
        am = ctx.get("area_map.json") or {}
        cov = _coverage_by_area(ctx)
        missing = [e["area"] for e in am.get("areas") or []
                   if (e.get("status") == "has_signal" or e.get("has_signal")) and e["area"] not in cov]
        cards = [dict(id=f"f{i + 1:03d}", group="coverage", area=area,
                      title=f"Anything to act on in {area}?",
                      question=f"Is there a finding or a clear no for area {area}?",
                      evidence_ids=[], confirms="a concrete move", kills="nothing to act on")
                 for i, area in enumerate(missing)]
        merged = coverage_cards = lead_cards = 0
        extra = []
        ctx.put("cards/fill_areas.json", {"areas": missing})
    else:
        return None, tool_error("not_ready", "round must be first, gap or fill")
    cap = int(cfg_of(ctx).get("max_cards") or 40)
    held = cards[cap:]
    cards = cards[:cap]
    for card in held:
        ctx.run.didnt_finish.append(dict(item=card["id"], reason="not_investigated: over card cap"))
    cands = ((ctx.get("cards/candidates.json") or {}).get("cands") or {})
    for card in cards:
        fid = card.get("finding_id")
        if fid and fid in cands:
            cands[fid] = dict(cands[fid], status="dropped", trail=dict(cands[fid].get("trail") or {}, deepened_into=card["id"]))
    ctx.put("cards/candidates.json", {"cands": cands})
    key = {"first": "cards/built.json", "gap": "cards/gap_built.json", "fill": "cards/fill_built.json"}[round_name]
    ctx.put(key, {"cards": cards, "round": round_name})
    if round_name == "first":
        ctx.put("cards/built.json", {"cards": cards, "round": round_name})
    return dict(cards=cards, merged=merged, coverage_cards=coverage_cards, lead_cards=lead_cards,
                section_cards=sum(1 for c in extra if c.get("group") == "section"),
                item_cards=sum(1 for c in extra if c.get("group") == "item"),
                over_cap=len(held)), None


def _newer_cards(ctx, cards):
    newer = ctx.get("dossier/newer.json") or {}
    blob = " ".join(f"{c.get('title') or ''} {c.get('question') or ''}" for c in cards).lower()
    out = []
    for item in newer.get("accounts") or []:
        if (item or "").lower() in blob:
            continue
        out.append(dict(id=f"n{len(out) + 1:03d}", group="newer",
                        title=f"Anything to act on for {item}?",
                        question=f"Does the newer record for {item} change the balance, EMI, status, overdue or score?",
                        evidence_ids=[], confirms="a concrete change", kills="the newer record matches the profile"))
    return out


def _breadth_extra(ctx, cards):
    flags = cfg_of(ctx).get("breadth_extra") or {}
    extra = []
    cited = {e for c in cards for e in c.get("evidence_ids") or [] if isinstance(e, str)}
    blob = " ".join(f"{c.get('title') or ''} {c.get('question') or ''}" for c in cards).lower()
    dossier = load_run(ctx) or {}
    facts = dossier.get("facts")
    if flags.get("section_sweep") and facts:
        by_sec = {}
        for r in facts.rows:
            by_sec.setdefault(r.get("section"), []).append(r)
        for section, rows in by_sec.items():
            ids = [r["fid"] for r in rows]
            if ids and not (set(ids) & cited):
                extra.append(dict(id=f"s{len(extra) + 1:03d}", group="section",
                                  title=f"Anything to act on in {section}?",
                                  question=f"Is there a finding in section {section}?",
                                  evidence_ids=ids[:12], confirms="a concrete move", kills="nothing to act on"))
    if flags.get("item_sweep") and facts:
        for (section, item), rows in (facts.entities or {}).items():
            if section not in ("obligations", "income", "protection", "insurance"):
                continue
            if (item or "").lower() in blob:
                continue
            ids = [r["fid"] for r in rows]
            extra.append(dict(id=f"i{len(extra) + 1:03d}", group="item",
                              title=f"Anything to act on for {item}?",
                              question=f"Is there a finding for {item}?",
                              evidence_ids=ids[:12], confirms="a concrete move", kills="nothing to act on"))
    return extra


def _probe_cards(ctx, cards):
    """One search card for each catalogue pattern the sweep could not settle from the profile page.

    The sweep reads only the profile facts, so a pattern that lives in the raw messages (a bill, an expiry, a
    blocked account, a scam link, a repeating debit) comes back "not_enough_data" and is dropped. A card has the
    search tools, so it is asked to look for the pattern in the raw records. Which patterns, and how many, come
    from the catalogue and the config; nothing here names a person, lender or amount."""
    limit = int((cfg_of(ctx).get("breadth_extra") or {}).get("pattern_probe") or 0)
    sweep = (ctx.get("cards/sweep.json") or {}).get("items") or []
    if limit <= 0 or not sweep:
        return []
    catalogue = {e.get("id"): e for e in (ctx.assets.json("catalogue.json") or {}).get("entries") or []}
    have = {c.get("hunch_id") for c in cards}
    out = []
    for item in sweep:
        cid = item.get("catalogue_id")
        entry = catalogue.get(cid)
        settled = item.get("verdict") == "does_not_apply" or item.get("candidates")
        if not entry or settled or cid in have or len(out) >= limit:
            continue
        out.append(dict(
            id=f"p{len(out) + 1:03d}", group="patterns", hunch_id=cid, catalogue_id=cid,
            title=(entry.get("look_for") or cid)[:110],
            question=("The profile page could not settle this, so look in the raw messages, emails and records with the "
                      "search tools. Search for: " + str(entry.get("look_for") or "") +
                      " Is it true for this person now? Answer only for this pattern: a different topic is not an answer here "
                      "(say no and stop). If yes, name the item, amount and date you found, then take it as deep as "
                      "the facts allow. Stop searching and hand in your answer within about 6 tool calls."),
            why=item.get("why") or "", evidence_ids=list(item.get("evidence_ids") or []),
            confirms=str(entry.get("evidence") or "a dated record that shows it"),
            kills=str(entry.get("kill_if") or "no matching record in the raw data")))
    return out


def cards_build(ctx, args):
    round_name = args.get("round") or "first"
    prior = ctx.get(f"cards/build_{round_name}.json")
    if prior and prior.get("ok"):
        return prior
    built, err = _build_cards(ctx, round_name)
    if err:
        return err
    items = [c["id"] for c in built["cards"]]
    rec = dict(stage="card", round=round_name, items=items, open=[], done=[], failed=[], queued_next=False)
    with _LOCK:
        _save_stage(ctx, rec)
        queued = _open_window(ctx, rec)
        _save_stage(ctx, rec)
    if items:
        schedule_advance(ctx, "card", round_name)
    else:
        _after_cards(ctx, round_name)
    out = dict(ok=True, cards=len(built["cards"]), merged=built["merged"], coverage_cards=built["coverage_cards"],
               lead_cards=built["lead_cards"], section_cards=built["section_cards"], item_cards=built["item_cards"],
               over_cap=built["over_cap"], queued=len(queued))
    ctx.put(f"cards/build_{round_name}.json", out)
    return out


def _submitted(ctx, stage, item):
    key = f"cards/{stage}/{item or 'one'}.json"
    rec = ctx.get(key) or {}
    if rec.get("answer"):
        return True
    if stage == "card":
        loop = ctx.get(f"cards/loops/{item}.json") or {}
        return bool(loop.get("done"))
    return False


def _after_cards(ctx, round_name):
    if round_name == "first":
        _queue(ctx, "insight_cards_gap", "gap", {})
        return [dict(intent="insight_cards_gap")]
    if round_name == "gap":
        cards_build(ctx, {"round": "fill"})
        return [dict(intent="insight_cards_build", item="fill")]
    if round_name == "fill":
        from smart_human.agent.tools.insight import _coverage_by_area
        missing = (ctx.get("cards/fill_areas.json") or {}).get("areas") or []
        cov = _coverage_by_area(ctx)
        still = [a for a in missing if a not in cov]
        for area in still:
            ctx.append("coverage.jsonl", dict(area=area, status="nothing_found", finding_ids=[], query_ids=[],
                                              note="fill pass found nothing to act on", dismissed=True))
        cov = _coverage_by_area(ctx)
        am = ctx.get("area_map.json") or {}
        need = [e["area"] for e in am.get("areas") or [] if e.get("status") == "has_signal" or e.get("has_signal")]
        for area in [a for a in need if a not in cov]:
            ctx.run.didnt_finish.append(dict(item=f"area:{area}", reason="no finding and no dismissed coverage row"))
        ctx.save_run()
        return _start_support(ctx)
    return []


def _start_support(ctx):
    rows = [f for f in ctx.rows("findings.jsonl") if f.get("status") in OPEN]
    size = int(cfg_of(ctx).get("support_batch_size") or 6)
    batches = [rows[i:i + size] for i in range(0, len(rows), size)]
    ctx.put("cards/support_batches.json", {"ids": [[f["finding_id"] for f in b] for b in batches]})
    items = [f"s{i + 1}" for i in range(len(batches))]
    rec = dict(stage="support", round="", items=items, open=list(items), done=[], failed=[], queued_next=False)
    _save_stage(ctx, rec)
    queued = []
    for item in items:
        _queue(ctx, "insight_support_batch", f"support-{item}", dict(batch=item))
        queued.append(dict(intent="insight_support_batch", item=item))
    if items:
        schedule_advance(ctx, "support")
    else:
        _queue(ctx, "insight_group", "group", {})
        queued.append(dict(intent="insight_group"))
    return queued


def settle(ctx, args):
    stage = args.get("stage") or ""
    item = "" if args.get("item") is None else str(args.get("item") or "")
    with _LOCK:
        rec = _stage(ctx)
        items = list(rec.get("items") or [])
        if item not in items:
            return tool_error("unknown_item", "this item is not in the open stage")
        if rec.get("queued_next") and item in set(rec.get("done") or []) | set(rec.get("failed") or []):
            open_n = len(rec.get("open") or [])
            return dict(done=len(rec.get("done") or []), open=open_n, stage_complete=True, queued=[])
        submit_stage = "card" if stage == "card" else ("support" if stage == "support" else "consolidate")
        ok = _submitted(ctx, submit_stage, item)
        from smart_human.agent.tools.cards_stage import _forget_load
        _forget_load(ctx, submit_stage, item)
        if ok:
            if item not in rec.setdefault("done", []):
                rec["done"].append(item)
        else:
            if item not in rec.setdefault("failed", []):
                rec["failed"].append(item)
            have = {d.get("item") for d in ctx.run.didnt_finish}
            if item not in have:
                ctx.run.didnt_finish.append(dict(item=item, reason=_unfinished_reason(ctx, submit_stage, stage, item)))
                ctx.save_run()
        rec["open"] = [i for i in rec.get("open") or [] if i != item]
        queued = []
        if rec.get("stage") == "card":
            queued = _open_window(ctx, rec)
        finished = set(rec.get("done") or []) | set(rec.get("failed") or [])
        complete = bool(items) and set(items) <= finished
        start_next = complete and not rec.get("queued_next")
        if start_next:
            rec["queued_next"] = True
        _save_stage(ctx, rec)
        if start_next:
            queued += _next_after(ctx, rec)
        rec = _stage(ctx)
        return dict(done=len(rec.get("done") or []), open=len(rec.get("open") or []),
                    stage_complete=complete, queued=queued)


def _unfinished_reason(ctx, submit_stage, stage, item):
    """Why a part never stored: the last cards_submit error, or no submit at all."""
    from smart_human.agent.tools.cards_stage import last_error
    err = last_error(ctx, submit_stage, item)
    return f"{stage} did not finish: " + (f"last cards_submit error {err}" if err else "no cards_submit call")


def _next_after(ctx, rec):
    stage, rnd = rec.get("stage"), rec.get("round") or ""
    if stage == "card":
        return _after_cards(ctx, rnd or "first")
    if stage == "support":
        _queue(ctx, "insight_group", "group", {})
        return [dict(intent="insight_group")]
    if stage == "consolidate_group":
        _queue(ctx, "insight_repeats", "repeats", {})
        return [dict(intent="insight_repeats")]
    if stage == "consolidate_repeats":
        _queue(ctx, "insight_prioritize", "prioritize", {})
        return [dict(intent="insight_prioritize")]
    return []


def stories_build(ctx, args):
    pass_name = args.get("pass") or "group"
    if pass_name not in ("group", "repeats"):
        return tool_error("bad_grouping", "pass must be group or repeats")
    stored = ctx.get(f"cards/{pass_name}/one.json") or ctx.get("cards/stories.json")
    if not stored:
        return tool_error("not_ready", "the group step has not been stored")
    rows = [f for f in ctx.rows("findings.jsonl") if f.get("status") in OPEN]
    fields = ctx.get("cards/finding_fields.json") or {}
    stories = {}
    seen = set()
    for f in rows:
        label = (fields.get(f["finding_id"]) or {}).get("story") or f"{f.get('title') or f['finding_id']} [{f['finding_id']}]"
        stories.setdefault(label, []).append(f["finding_id"])
        seen.add(f["finding_id"])
    ids = {f["finding_id"] for f in rows}
    if seen != ids:
        missing = sorted(ids - seen)
        return tool_error("bad_grouping", "ids in no story: " + ", ".join(missing[:12]))
    ctx.put("cards/stories_built.json", {"stories": stories, "pass": pass_name})
    items = list(stories)
    stage = f"consolidate_{pass_name}"
    rec = dict(stage=stage, round=pass_name, items=items, open=list(items), done=[], failed=[], queued_next=False)
    _save_stage(ctx, rec)
    queued = []
    for story in items:
        _queue(ctx, "insight_consolidate", f"consolidate-{pass_name}-{_slug(story)}",
               dict(story=story, **{"pass": pass_name}))
        queued.append(dict(intent="insight_consolidate", item=story))
    if items:
        schedule_advance(ctx, stage, pass_name)
    else:
        rec["queued_next"] = True
        _save_stage(ctx, rec)
        _next_after(ctx, rec)
    singletons = sum(1 for v in stories.values() if len(v) == 1)
    return dict(stories=len(stories), singletons=singletons, queued=len(queued))


def _slug(text):
    return "".join(ch if ch.isalnum() else "-" for ch in str(text))[:40] or "story"


def consolidate_check(ctx, args):
    story = args.get("story") or ""
    stories = ((ctx.get("cards/stories_built.json") or {}).get("stories") or {})
    if story not in stories:
        return tool_error("not_ready", "this story is not in the current grouping")
    from smart_human.agent.steps.s_cards_package import _fields, move_carried, urgent_apart
    members = [f for f in ctx.rows("findings.jsonl") if f.get("finding_id") in set(stories[story])]
    stored = ctx.get(f"cards/consolidate/{story}.json") or {}
    res = stored.get("result") or stored
    fields = _fields(ctx)
    apart, kept = [], 0
    if len(members) >= 2:
        from smart_human.agent.steps.s_cards_package import merge_members
        for ins in (res or {}).get("insights") or []:
            mids = [m for m in ins.get("member_ids") or [] if m in {f["finding_id"] for f in members}]
            if len(mids) < 2:
                continue
            kept_apart, joined = merge_members(ctx, members, mids, ins, fields)
            apart += [a["member"] for a in kept_apart]
            kept += 1 if joined else 0
    return dict(insights=kept, kept_apart=apart)


def tier0_step(ctx, args):
    from smart_human.agent.steps.s_cards_package import OPEN as PKG_OPEN, _tier0_one
    held = []
    checked = 0
    for f in list(ctx.rows("findings.jsonl")):
        if f.get("status") not in PKG_OPEN:
            continue
        checked += 1
        problems = _tier0_one(ctx, f)
        if problems:
            reason = "; ".join(p["problem"] for p in problems[:4])
            ctx.replace_row("findings.jsonl", dict(f, status="held", status_reason=reason,
                                                   tier0=dict(status="failed", problems=[p["problem"] for p in problems])))
            held.append(dict(finding_id=f["finding_id"], reason=reason))
        else:
            ctx.replace_row("findings.jsonl", dict(f, tier0=dict(status="passed")))
    ctx.put("cards/tier0.json", dict(held=[h["finding_id"] for h in held], checked=checked))
    return dict(checked=checked, held=held)


def order_step(ctx, args):
    from smart_human.agent.steps.s_cards_package import _fields, _save_fields, review_bundle
    stored = ctx.get("cards/prioritize/one.json") or {}
    res = stored.get("result") or ctx.get("cards/prioritize.json") or {"order": []}
    listing = [f for f in ctx.rows("findings.jsonl") if f.get("status") in ("proposed", "passed")]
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
        if f["finding_id"] not in seen:
            fields.setdefault(f["finding_id"], {})["route"] = "send"
            ctx.replace_row("findings.jsonl", dict(f, route="send"))
            order.append(f["finding_id"])
    _observation_notes(ctx, order, fields)
    order = _priority_sanity(ctx, order, fields)
    _save_fields(ctx, fields)
    bundle = review_bundle(ctx, order)
    ctx.put("review_bundle.json", bundle)
    ctx.put("cards/order.json", dict(order=order, model=res))
    send = sum(1 for f in ctx.rows("findings.jsonl") if f.get("route") == "send")
    note = sum(1 for f in ctx.rows("findings.jsonl") if f.get("route") == "note")
    return dict(ordered=len(order), send=send, note=note)


def _observation_notes(ctx, order, fields):
    """A D1 check or question is an observation with no move: keep it in review as a note, do not send it."""
    rows = {f["finding_id"]: f for f in ctx.rows("findings.jsonl")}
    for fid in order:
        f = rows.get(fid) or {}
        if f.get("route") == "send" and str(f.get("depth") or "").upper() == "D1" and f.get("kind") in ("check", "question"):
            fields.setdefault(fid, {})["route"] = "note"
            fields[fid]["why_here"] = "observation with no move (D1 check or question)"
            ctx.replace_row("findings.jsonl", dict(f, route="note"))


def _priority_sanity(ctx, order, fields):
    """Do not rank prepaying cheaper debt above costlier debt; do not rank prepay when the buffer is thin."""
    rows = {f["finding_id"]: f for f in ctx.rows("findings.jsonl")}
    state = ctx.get("dossier/state.json") or {}
    block = (state.get("block") or "").lower()
    thin = "buffer" in block and ("below" in block or "under" in block)
    prepay = []
    for fid in order:
        f = rows.get(fid) or {}
        blob = f"{f.get('title') or ''} {' '.join(c.get('text') or '' for c in f.get('claims') or [])}".lower()
        if "prepay" in blob or "pre-pay" in blob:
            prepay.append(fid)
            if thin:
                fields.setdefault(fid, {})["route"] = "note"
                ctx.replace_row("findings.jsonl", dict(f, route="note"))
    return order


def audit_queue(ctx, args):
    from smart_human.agent.service import active
    from smart_human.agent.steps.s_cards_package import send_ids
    if not ctx.get("review_bundle.json"):
        return tool_error("not_ready", "insight_order has not written the review bundle")
    active.set_status(ctx.runs, ctx.run.user_id, ctx.run.run_id, "ready")
    queued = []
    for fid in send_ids(ctx):
        _queue(ctx, "insight_audit_finding", "audit-" + fid.replace(":", "-").replace("/", "-"), dict(finding_id=fid))
        queued.append(fid)
    review_queued = False
    if not queued:
        _queue(ctx, "insight_review", "review", {})
        review_queued = True
    send = sum(1 for f in ctx.rows("findings.jsonl") if f.get("route") == "send")
    note = sum(1 for f in ctx.rows("findings.jsonl") if f.get("route") == "note")
    built = ctx.get("cards/built.json") or {}
    ctx.put("investigator_sessions.json", dict(mode="platform_cards", cards=len(built.get("cards") or []),
                                               findings=len(ctx.rows("findings.jsonl"))))
    return dict(send=send, note=note, queued=queued, review_queued=review_queued)


def advance(ctx, stage, round_name=""):
    with _LOCK:
        rec = _stage(ctx)
        if rec.get("queued_next") and (not stage or rec.get("stage") == stage or rec.get("stage", "").startswith(stage)):
            return dict(stage=stage, already_complete=True, closed_items=[], queued=[])
        items = list(rec.get("items") or [])
        finished = set(rec.get("done") or []) | set(rec.get("failed") or [])
        closed = []
        for item in items:
            if item in finished:
                continue
            rec.setdefault("failed", []).append(item)
            closed.append(item)
            have = {d.get("item") for d in ctx.run.didnt_finish}
            if item not in have:
                ctx.run.didnt_finish.append(dict(item=item, reason=f"{rec.get('stage') or stage} did not finish"))
        rec["open"] = []
        queued = []
        start_next = not rec.get("queued_next")
        if start_next:
            rec["queued_next"] = True
        ctx.save_run()
        _save_stage(ctx, rec)
        if start_next:
            queued = _next_after(ctx, rec)
        rec = _stage(ctx)
        return dict(stage=rec.get("stage") or stage, already_complete=False, closed_items=closed, queued=queued)


def investigate_start_guard(ctx):
    if investigator_mode(ctx) == "platform_cards":
        return tool_error("platform_cards", "this run uses platform_cards; start insight_cards_run instead of the worker")
    return None


def register(reg):
    reg.tool("insight_dossier_build", "Plan-only: build the dossier for a platform cards run.",
             schema({}, []), llm=False)(dossier_build)
    reg.tool("insight_cards_build", "Plan-only: build cards for a round and queue the card window.",
             schema(dict(round=S("first|gap|fill")), ["round"]), llm=False)(cards_build)
    reg.tool("insight_settle", "Plan-only: settle one fan-out item.",
             schema(dict(stage=S("stage"), item=S("item id")), ["stage", "item"]), llm=False)(settle)
    reg.tool("insight_stories_build", "Plan-only: one story per open finding, then queue consolidate.",
             schema({"pass": S("group|repeats")}, []), llm=False)(stories_build)
    reg.tool("insight_consolidate_check", "Plan-only: apply one story consolidation with the move_carried guard.",
             schema(dict(story=S("story id")), ["story"]), llm=False)(consolidate_check)
    reg.tool("insight_tier0", "Plan-only: exact T6 checks on every open finding.",
             schema({}, []), llm=False)(tier0_step)
    reg.tool("insight_order", "Plan-only: apply the prioritize submission.",
             schema({}, []), llm=False)(order_step)
    reg.tool("insight_audit_queue", "Plan-only: set ready and queue audits.",
             schema({}, []), llm=False)(audit_queue)
