"""Tools for running the insight agent on agent-platform (docs/agent-v1/PLATFORM_BUILD_SPEC.md §3, §4).

Context and reading (plan TOOL steps and agents):
  insight_context        the run in short: cut-off, missing and stale sources, current state, area map by group
  insight_load_profile   the profile loader: which profile this run uses (contract, built_at, window) and its outline
  insight_area_brief     one area group (or one area) in one call: map entry, samples read in full, words, findings
  list_findings          this run's findings in short form, optionally by status

Code steps (plan TOOL steps only; no agent gets them):
  insight_coverage       step 6: areas with data but no coverage, and weak coverage
  insight_dedupe_tier0   steps 7-8: link findings that share a key (related). Merging them is not done here.
  insight_safety_order   steps 10 and 12: ordering for review (the safety rules are not written yet)
  insight_close          step 15: A8, costs, the context handed to review
  insight_send           step 14: refuses while placeholders are in use; the outbox is not built yet

All are pure code and read the run the service loaded for the user (smart_human/agent/service).
"""
import json

from smart_human.agent.model.objects import END_STATUSES
from smart_human.agent.tools.base import S, schema

READ_ROLES = ("investigator", "auditor", "writer")
OPEN = lambda f: f.get("status") not in END_STATUSES
DEPTH_RANK = {"D4": 0, "D3": 1, "D2": 2, "D1": 3}


def _clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def area_groups(ctx):
    """{group: [area ids]} from areas_v1.json, file order; default group cross. Also returns {area: group}."""
    from smart_human.agent.core.assets import AREAS
    doc = ctx.assets.json(AREAS)
    by_group, by_area = {}, {}
    for a in doc.get("areas") or []:
        g = a.get("group") or "cross"
        by_group.setdefault(g, []).append(a["id"])
        by_area[a["id"]] = g
    am = ctx.get("area_map.json") or {}
    for e in am.get("areas") or []:
        by_area.setdefault(e["area"], e.get("group") or "cross")
        if e["area"] not in by_group.get(by_area[e["area"]], []):
            by_group.setdefault(by_area[e["area"]], []).append(e["area"])
    names = list(by_group)
    groups = {e["area"]: by_area.get(e["area"], "cross") for e in am.get("areas") or []}
    return groups, names


def _coverage_by_area(ctx):
    """Areas closed so far: a coverage row, a finding that is not removed, or an open candidate (discovery)."""
    out = {}
    for r in ctx.rows("coverage.jsonl"):
        out[r["area"]] = r
    for f in ctx.rows("findings.jsonl"):
        a = f.get("area")
        if a and a not in out and f.get("status") != "removed":
            out[a] = dict(area=a, status="finding", finding_ids=[f.get("finding_id")], query_ids=[])
    for c in ctx.rows("candidates.jsonl"):
        a = c.get("area")
        if a and a not in out and c.get("status") in ("open", "deepening", "proposed"):
            out[a] = dict(area=a, status="candidates", finding_ids=[], candidate_ids=[c.get("candidate_id")], query_ids=[])
    # A partial area with no item at all (a needed source is missing and nothing else landed in it) has nothing to search:
    # close it here instead of spending a session on 20+ empty areas for a thin user.
    for e in (ctx.get("area_map.json") or {}).get("areas") or []:
        a = e.get("area")
        if a and a not in out and e.get("status") == "partial" and not e.get("evidence_count"):
            out[a] = dict(area=a, status="not_enough_data", finding_ids=[], query_ids=[], note="no item in this area and a source it needs is missing")
    return out


# ---------------------------------------------------------------------------------------------------------- reading
def context_summary(ctx, args):
    from smart_human.agent.service import active
    run, am = ctx.run, ctx.get("area_map.json") or {}
    cs = ctx.get("current_state.json") or {}
    groups, names = area_groups(ctx)
    by_group = {g: [] for g in names}
    no_data = []
    for e in am.get("areas") or []:
        if e.get("status") == "no_data":
            no_data.append(e["area"])
        else:
            by_group.setdefault(groups[e["area"]], []).append(dict(area=e["area"], status=e["status"], items=e.get("evidence_count", 0)))
    lines = cs.get("lines") or []
    ptr = active.read(ctx.runs, run.user_id) or {}
    return dict(context_id=run.run_id, status=ptr.get("status", "unknown"), data_cutoff=run.data_cutoff, send_date=run.send_date,
                missing_sources=[_clip(m.get("text"), 120) for m in run.missing_sources],
                stale_sources=[f["source"] for f in run.source_freshness or [] if f.get("stale")],
                current_state=[_clip(l.get("text"), 160) for l in lines[:12]],
                current_state_more=max(0, len(lines) - 12) + int(cs.get("overflow") or 0),
                areas_by_group={g: v for g, v in by_group.items() if v}, no_data_areas=no_data,
                findings=len(ctx.rows("findings.jsonl")), placeholders_in_use=len(run.placeholders or []))


def data_sources(ctx):
    """Where this run's data came from (stage users: tables, profile file, counts). None for other sources."""
    rep = getattr(ctx.source, "stage_report", None)
    try:
        return rep() if rep else None
    except Exception as e:  # noqa: BLE001 - a report problem never fails the profile load
        return dict(error=type(e).__name__)


def load_profile(ctx, args):
    rep = ctx.get("prep_report.json") or {}
    sources = data_sources(ctx)
    if ctx.t2 is None:
        from smart_human.agent.tools.t2_profile import _page_text
        page = _page_text(ctx)
        if page:
            heads = [l[3:].strip() for l in page.splitlines() if l.startswith("## ")]
            return dict(profile=None, page_only=True, page_sections=heads, page_chars=len(page),
                        reason="this user has a profile page but no structured profile: read it with t2_profile_page "
                               "(section=<heading or its number>); t2_outline, t2_section and t2_fact are not available",
                        data_cutoff=ctx.run.data_cutoff, freshness=rep.get("freshness") or ctx.run.source_freshness,
                        missing_sources=[m.get("text") for m in ctx.run.missing_sources], data_sources=sources)
        return dict(profile=None, reason="no usable profile for this user: work from raw data (t1_*)",
                    missing_sources=[m.get("text") for m in ctx.run.missing_sources], data_sources=sources)
    from smart_human.agent.tools.t2_profile import outline
    out = outline(ctx, {})
    prof = {k: v for k, v in (out.get("profile") or {}).items() if k != "file"}  # the file path says nothing to the model
    return dict(out, profile=prof, data_cutoff=ctx.run.data_cutoff, data_sources=sources,
                profile_after_cutoff=bool(prof.get("built_at") and ctx.run.data_cutoff and str(prof["built_at"])[:10] > ctx.run.data_cutoff),
                freshness=rep.get("freshness") or ctx.run.source_freshness)


def area_brief(ctx, args):
    group, area = args.get("group"), args.get("area")
    if not group and not area:
        return dict(error="missing_input", reason="give group (one of the groups in insight_context) or area")
    groups, names = area_groups(ctx)
    am = ctx.get("area_map.json") or {}
    entries = {e["area"]: e for e in am.get("areas") or []}
    if area:
        if area not in entries:
            return dict(error="unknown_area", reason=f"no area {area} on this run's map; areas: {', '.join(sorted(entries))}")
        wanted = [area]
    else:
        if group not in names:
            return dict(error="unknown_group", reason=f"groups: {', '.join(names)}")
        wanted = [a for a in entries if groups.get(a) == group]
        # keep file order of the group
        order = []
        from smart_human.agent.core.assets import AREAS
        for a in ctx.assets.json(AREAS).get("areas") or []:
            if a.get("group") == group and a["id"] in entries:
                order.append(a["id"])
        if "unmapped" in entries and group == "cross":
            order.append("unmapped")
        wanted = order or wanted
    cov = _coverage_by_area(ctx)
    finds = ctx.rows("findings.jsonl")
    hunches = _hunches_by_area(ctx)
    out, empty = [], []
    for a in wanted:
        e = entries[a]
        if e.get("status") == "no_data":
            empty.append(a)
            continue
        samples = []
        if ctx.t1 is not None and e.get("sample_ids"):
            items, _ = ctx.t1.get(list(e["sample_ids"])[:3])
            samples = [dict(id=i["id"], date=i.get("event_date"), sender=i.get("sender"), text=_clip(((i.get("subject") or "") + " " + (i.get("text") or "")), 400))
                       for i in items]
        out.append(dict(area=a, status=e.get("status"), items=e.get("evidence_count", 0), with_amounts=e.get("amount_count", 0),
                        date_range=e.get("date_range"), senders=(e.get("senders") or e.get("top_senders") or [])[:4],
                        search_words=(e.get("search_words") or [])[:12],
                        profile_facts=e.get("profile_facts") or [], sample_ids=e.get("sample_ids") or [], samples=samples,
                        coverage=(cov.get(a) or {}).get("status", "none"),
                        findings=[dict(id=f["finding_id"], title=_clip(f.get("title"), 100), status=f.get("status")) for f in finds if f.get("area") == a],
                        expert_questions=_expert_questions(hunches.get(a) or [], full=bool(area))))
    return dict(group=group or groups.get(area), data_cutoff=ctx.run.data_cutoff, areas=out, no_data_areas=empty,
                next="investigate each area with t1_*/t2_*, propose findings with t6_propose_finding, and end every area "
                     "(also each no_data area, as skipped) with record_coverage")


def _hunches_by_area(ctx):
    """assets/hunches_v1.json (the expert questions from the insight_v2 hunch library) by area; {} when the file is missing."""
    try:
        rows = ctx.assets.json("hunches_v1.json").get("hunches") or []
    except Exception:  # noqa: BLE001  the brief works without it
        return {}
    out = {}
    for h in rows:
        out.setdefault(h.get("area"), []).append(h)
    return out


def _expert_questions(rows, full):
    """For a whole group: id and question only (the brief stays small). For one area: also what confirms and what kills it."""
    if full:
        return [dict(id=h["id"], question=_clip(h.get("question"), 240), confirms=_clip(h.get("confirms"), 200),
                     kills=_clip(h.get("kills"), 200)) for h in rows]
    return [dict(id=h["id"], question=_clip(h.get("question"), 140)) for h in rows]


def list_findings(ctx, args):
    st = args.get("status")
    rows = [f for f in ctx.rows("findings.jsonl") if not st or f.get("status") == st]
    return dict(findings=[dict(finding_id=f["finding_id"], area=f.get("area"), title=_clip(f.get("title"), 120), depth=f.get("depth"),
                               status=f.get("status"), verdict=(f.get("verification") or {}).get("verdict", "")) for f in rows],
                total=len(rows))


# ---------------------------------------------------------------------------------------------------------- code steps
def coverage_check(ctx, args):
    am = ctx.get("area_map.json") or {}
    cov = _coverage_by_area(ctx)
    need = [e["area"] for e in am.get("areas") or [] if e.get("status") != "no_data"]
    missing = [a for a in need if a not in cov]
    weak = [a for a, r in cov.items() if r.get("status") == "nothing_found" and len(r.get("query_ids") or []) < 2]
    # findings is the stored count, including 0. Callers that read out["findings"] must not see a missing key.
    rep = dict(needed=len(need), covered=len([a for a in need if a in cov]), missing=missing, weak=weak,
               no_data_without_coverage=len([e for e in am.get("areas") or [] if e.get("status") == "no_data" and e["area"] not in cov]),
               findings=len(ctx.rows("findings.jsonl")))
    ctx.put("coverage_report.json", rep)
    return dict(rep, next="investigate only the missing and weak areas" if missing or weak else "coverage complete")


def dedupe_tier0(ctx, args):
    rows = ctx.rows("findings.jsonl")
    by_key = {}
    for f in rows:
        if OPEN(f):
            by_key.setdefault(f.get("insight_key"), []).append(f["finding_id"])
    merge = {k: v for k, v in by_key.items() if len(v) > 1}
    held = []
    for f in rows:
        if not OPEN(f):
            continue
        related = sorted(set(f.get("related") or []) | {i for i in by_key.get(f.get("insight_key"), []) if i != f["finding_id"]})
        # Investigator sessions store the model's finding; the per-finding investigation and the auditor judge it.
        # Tier 0 only links findings that share a key.
        if related != list(f.get("related") or []):
            ctx.replace_row("findings.jsonl", dict(f, related=related))
    rep = dict(findings=len(rows), same_key_groups=len(merge), merge_candidates=merge, held_by_tier0=held,
               note="dedupe links findings that share a key (related); merging them needs the dedupe spec")
    ctx.put("dedupe_tier0.json", rep)
    return dict(findings=len(rows), same_key_groups=len(merge), held_by_tier0=len(held))


def _money(f):
    try:
        m = f.get("money_at_stake") or {}
        return float(m.get("amount") if m.get("amount") not in (None, "") else (m.get("value") or 0))
    except (TypeError, ValueError):
        return 0.0


def safety_order(ctx, args):
    rows = [f for f in ctx.rows("findings.jsonl") if f.get("status") in ("passed", "proposed")]
    rows.sort(key=lambda f: (0 if f.get("status") == "passed" else 1, DEPTH_RANK.get(f.get("depth"), 9),
                             (f.get("deadline") or {}).get("date") or "9999", -_money(f)))
    bundle = dict(context_id=ctx.run.run_id, data_cutoff=ctx.run.data_cutoff, safety="not_built: safety and consistency spec not written",
                  order=[dict(finding_id=f["finding_id"], area=f.get("area"), title=f.get("title"), status=f.get("status"),
                              depth=f.get("depth"), verdict=(f.get("verification") or {}).get("verdict", "")) for f in rows])
    ctx.put("review_bundle.json", bundle)
    return dict(for_review=len(rows), passed=sum(1 for f in rows if f.get("status") == "passed"), safety="not_built")


def settle_audit(ctx, args):
    """After one audit task: if the finding is still proposed with no verdict, hold it so review can close."""
    fid = args.get("finding_id")
    held = []
    rows = ctx.rows("findings.jsonl")
    todo = [f for f in rows if (not fid or f.get("finding_id") == fid)]
    for f in todo:
        if f.get("status") == "proposed" and not f.get("verification"):
            held_row = dict(f, status="held", status_reason="audit_incomplete",
                            verification=dict(verdict="hold", reason="audit ended with no verdict",
                                              reason_code="evidence_conflict", step="audit_settle"))
            ctx.replace_row("findings.jsonl", held_row)
            held.append(f["finding_id"])
            have = {d.get("item") for d in ctx.run.didnt_finish}
            if f["finding_id"] not in have:
                ctx.run.didnt_finish.append(dict(item=f["finding_id"], reason="audit ended with no verdict"))
    if held:
        ctx.save_run()
    review = review_when_audited(ctx)
    return dict(finding_id=fid or "", held=held, review=bool(review),
                proposed_not_audited=sum(1 for f in ctx.rows("findings.jsonl")
                                         if f.get("status") == "proposed" and not f.get("verification")))


def settle_unaudited(ctx):
    """Hold every proposed finding that still has no verdict, then ask for review if none remain."""
    return settle_audit(ctx, {})


def review_when_audited(ctx):
    """Called after every verdict. When no proposed finding is left without one, ask the platform to close the run for review.
    The review used to be sent in the same second as the audits, so it closed with every finding still unaudited. The request ID is
    the same each time, so two verdicts landing together send one review."""
    from smart_human.agent.service import active
    from smart_human.agent.trigger import request_body, send_request
    # Findings routed note are not audited (only send is), so they must not hold the review back.
    if any(f.get("status") == "proposed" and not f.get("verification") and f.get("route") != "note"
           for f in ctx.rows("findings.jsonl")):
        return None
    ptr = active.read(ctx.runs, ctx.run.user_id) or {}
    if ptr.get("context_id") == ctx.run.run_id and ptr.get("status") != "ready":
        return None
    body = request_body(ctx.run.run_id, "smart-human-insights", "batch", intent="insight_review", suffix="review")
    fake = (ctx.cfg.extra or {}).get("review_requests")
    if fake is not None:
        fake.append(body)
        return dict(queued=True, intent="insight_review")
    api = (ctx.cfg.extra or {}).get("platform_api") or ""
    return send_request(api, ctx.run.user_id, body) if api else None


def close(ctx, args):
    from smart_human.agent.service import active
    from smart_human.agent.steps import s15_close
    settle_unaudited(ctx)
    am = ctx.get("area_map.json") or {}
    cov = _coverage_by_area(ctx)
    have = {d.get("item") for d in ctx.run.didnt_finish}
    for e in am.get("areas") or []:
        idle_derived = e.get("status") == "derived" and not e.get("has_signal")
        if e.get("status") != "no_data" and not idle_derived and e["area"] not in cov and f"area:{e['area']}" not in have:
            ctx.run.didnt_finish.append(dict(item=f"area:{e['area']}", reason="no coverage recorded (its investigator step failed or ran out)"))
    for c in ctx.rows("candidates.jsonl"):
        cid = c.get("candidate_id")
        if cid and cid not in have and c.get("status") in ("open", "deepening", "not_deepened"):
            ctx.run.didnt_finish.append(dict(item=cid, reason=c.get("drop_reason") or c.get("status") or "candidate not investigated"))
            have.add(cid)
    for f in ctx.rows("findings.jsonl"):
        if f.get("status") == "passed" and f["finding_id"] not in have:
            ctx.run.didnt_finish.append(dict(item=f["finding_id"], reason="passed the audit; waiting for human review and sending"))
    out = s15_close.run(ctx)
    ctx.run.steps = [s for s in ctx.run.steps if s["step"] != "platform"] + [dict(step="platform", n=15, status="done", note=out.get("note", ""))]
    ctx.save_run()
    rows = ctx.rows("findings.jsonl")
    count = lambda st: sum(1 for f in rows if f.get("status") == st)
    active.set_status(ctx.runs, ctx.run.user_id, ctx.run.run_id, "in_review")
    return dict(context_id=ctx.run.run_id, findings=len(rows), findings_ready=count("passed"), proposed_not_audited=count("proposed"),
                held=count("held"), removed=count("removed"),
                areas_without_coverage=sum(1 for d in ctx.run.didnt_finish if str(d.get("item", "")).startswith("area:")),
                didnt_finish=len(ctx.run.didnt_finish), status="in_review")


BRIEF_BUDGET = 24 * 1024
OPPORTUNITY_KINDS = {"avoid", "recover", "switch", "use_existing", "claim", "entitlement", "protect"}


def investigator_brief(ctx, args):
    from smart_human.agent.tools.t2_profile import cut_page, _page_text
    group = args.get("group")
    am = ctx.get("area_map.json") or {}
    areas = list(am.get("areas") or [])
    if group:
        areas = [e for e in areas if e.get("group") == group or e.get("area") == "unmapped"]
    chk = ctx.get("checker_findings.json") or []
    if isinstance(chk, dict):
        chk = chk.get("findings") or chk.get("items") or []
    findings = []
    for i, c in enumerate(chk):
        cid = c.get("id") or c.get("chk_id") or f"chk:{i + 1}"
        if not str(cid).startswith("chk:"):
            cid = f"chk:{cid}"
        findings.append(dict(c, id=cid))
    page, page_cut = cut_page(_page_text(ctx) or "")
    run_context = dict(today=ctx.run.send_date or ctx.run.data_cutoff, data_cutoff=ctx.run.data_cutoff,
                       send_date=ctx.run.send_date, context_id=ctx.run.run_id)
    area_map = json.loads(json.dumps(dict(am, areas=areas) if group else am, default=str))
    # keep the brief small: areas with no data by name only; the fact report's headline numbers only
    area_map["no_data_areas"] = [e["area"] for e in area_map.get("areas") or [] if e.get("status") == "no_data"
                                 and e.get("area") != "unmapped"]
    area_map["areas"] = [e for e in area_map.get("areas") or [] if e.get("status") != "no_data" or e.get("area") == "unmapped"]
    fc = area_map.get("fact_coverage")
    if isinstance(fc, dict):
        area_map["fact_coverage"] = {k: fc[k] for k in ("facts", "with_area", "no_area_on_purpose", "unknown_payee", "no_area",
                                                         "pct_no_area_excluding_unknown_payee") if k in fc}
    area_map.pop("rule_hits", None)
    page_only = ctx.t2 is None and bool(page)
    profile_mode = "page_only" if page_only else ("structured" if ctx.t2 is not None else "none")
    if page_only:
        profile_how = ("This run has a profile page only. Open every truncated outline section with "
                       "t2_profile_page(section=<heading or number>). t2_outline, t2_section and t2_fact are not available. "
                       "Do not cite fact: IDs. Confirm important points in the raw data.")
    elif page_cut:
        profile_how = ("Some outline sections are cut. Open those with t2_profile_page(section=...) or t2_section, "
                       "and cite values as fact: IDs from t2_fact.")
    elif ctx.t2 is not None:
        profile_how = "Read profile sections with t2_section and cite values as fact: IDs from t2_fact."
    else:
        profile_how = "No profile for this run: work from raw data."
    prep = ctx.get("prep_report.json") or {}
    bundle = dict(run_context=run_context, area_map=area_map,
                  checker_findings=findings, profile_outline=page or "", truncated=list(page_cut),
                  profile_mode=profile_mode, profile_how=profile_how)
    if prep.get("ledger_rows") == 0:
        bundle["ledger"] = ("This run has no ledger rows. loan_flow still takes from and to; cash_calendar still takes month. "
                            "They do not take a filter. Use T1 for the raw money trail.")
    must_read = []
    bureau_n = (prep.get("items_per_source") or {}).get("bureau") or 0
    if bureau_n:
        must_read.append("Search t1 with sources [\"bureau\"] and read every tradeline with t1_get. "
                         "An open loan can sit in unmapped when area discovery missed it.")
    um = next((e for e in (am.get("areas") or []) if e.get("area") == "unmapped"), None)
    if um and (um.get("evidence_count") or um.get("items") or 0):
        must_read.append("unmapped has items no rule placed. Facet it, search it, and read the money, loan, "
                         "mandate, insurance, tax and income items before you close it.")
    if page_cut:
        must_read.append("Open every truncated profile section with t2_profile_page before finish: "
                         + ", ".join(str(s) for s in page_cut[:30]))
    if must_read:
        bundle["must_read"] = must_read
    truncated = list(page_cut)

    def dump(obj):
        return json.dumps(obj, ensure_ascii=False, default=str)

    def slim_size():
        return len(dump({k: bundle[k] for k in ("run_context", "area_map", "checker_findings")}).encode())

    if slim_size() > BRIEF_BUDGET:
        for e in (bundle["area_map"].get("areas") or []):
            e["sample_ids"] = []
        truncated.append("sample_ids")
    if slim_size() > BRIEF_BUDGET:
        for e in (bundle["area_map"].get("areas") or []):
            e["top_senders"] = []
            e["senders"] = []
        truncated.append("top_senders")
    bundle["truncated"] = truncated
    return bundle


def _scope_areas(ctx, scope):
    am = ctx.get("area_map.json") or {}
    entries = am.get("areas") or []
    if scope and str(scope).startswith("group:"):
        g = str(scope).split(":", 1)[1]
        if g == "unmapped":
            return [e for e in entries if e.get("area") == "unmapped"]
        return [e for e in entries if e.get("group") == g]
    return list(entries)


def _trace_tools(ctx):
    return [(e.get("tool") or "", (e.get("detail") or {}).get("args") or e.get("args") or {})
            for e in ctx.trace.read()]


def _searched_bureau(ctx):
    for tool, args in _trace_tools(ctx):
        if not str(tool).startswith("t1_"):
            continue
        src = args.get("sources") or []
        if isinstance(src, str):
            src = [src]
        if "bureau" in src:
            return True
        if args.get("msg_type") in ("tradeline", "score", "enquiry"):
            return True
    return False


def _section_keys(s):
    s = str(s or "").strip().lstrip("#").strip().lower()
    if not s:
        return set()
    num = s.split(" ", 1)[0].rstrip(".")
    return {s, num}


def _opened_profile_sections(ctx, needed):
    opened = set()
    for e in ctx.trace.read():
        tool = e.get("tool") or ""
        if tool == "t2_profile_page":
            opened |= _section_keys(((e.get("detail") or {}).get("args") or e.get("args") or {}).get("section"))
        elif tool == "session:profile":   # sections the investigator session was given in full
            for k in (e.get("detail") or {}).get("sections") or e.get("sections") or []:
                opened |= _section_keys(k)
    missing = []
    for heading in needed:
        keys = _section_keys(heading)
        if keys and keys.isdisjoint(opened):
            missing.append(heading)
    return missing


def _area_searched(ctx, area, entry):
    words = [w.lower() for w in (entry.get("search_words") or [])]
    for e in ctx.trace.read():
        args = (e.get("detail") or {}).get("args") or e.get("args") or {}
        tool = e.get("tool") or ""
        if not str(tool).startswith("t1_"):
            continue
        if args.get("area") == area:
            return True
        mapping = ctx.t1.db.execute("select area from item_area where area=?", (area,)).fetchone() if ctx.t1 else None
        for key in ("msg_type", "sender_type", "entity", "counterparty"):
            val = args.get(key)
            if not val or ctx.t1 is None:
                continue
            rows = ctx.t1.db.execute(
                f"select i.id from items i join item_area a on a.id=i.id where a.area=? and i.{key}=? limit 1",
                (area, val if not isinstance(val, list) else val[0])).fetchone()
            if rows:
                return True
        texts = []
        for k in ("text_any", "text_all"):
            v = args.get(k) or []
            texts += v if isinstance(v, list) else [v]
        if args.get("regex"):
            texts.append(args["regex"])
        if any(w and w in str(t).lower() for t in texts for w in words):
            return True
    return False


def insight_finish(ctx, args):
    scope = args.get("scope") or ""
    group_only = str(scope).startswith("group:")
    candidate_only = str(scope).startswith("candidate:")
    finding_only = str(scope).startswith("finding:")
    if finding_only:
        fid = str(scope).split(":", 1)[1]
        row = next((f for f in ctx.rows("findings.jsonl") if f.get("finding_id") == fid), None)
        if not row:
            return dict(status="rejected", gates_failed=[f"no finding {fid}"], open_areas=[],
                        findings=len(ctx.rows("findings.jsonl")))
        if row.get("status") not in ("proposed", "removed"):
            return dict(status="rejected",
                        gates_failed=["investigate the finding, then t6_propose_finding with its finding_id, or drop_finding"],
                        open_areas=[], findings=len(ctx.rows("findings.jsonl")))
        ctx.state["_finish_ok"] = True
        ctx.put(f"finish/finding-{fid.replace(':', '-').replace('/', '-')}.json", dict(scope=scope, finding_id=fid))
        return dict(status="finished", scope=scope, findings=len(ctx.rows("findings.jsonl")))
    if candidate_only:
        cid = str(scope).split(":", 1)[1]
        row = next((c for c in ctx.rows("candidates.jsonl") if c.get("candidate_id") == cid), None)
        if not row:
            return dict(status="rejected", gates_failed=[f"no candidate {cid}"], open_areas=[],
                        findings=len(ctx.rows("findings.jsonl")))
        if row.get("status") not in ("proposed", "dropped"):
            return dict(status="rejected",
                        gates_failed=["propose the finding with t6_propose_finding, or drop_candidate with a reason"],
                        open_areas=[], findings=len(ctx.rows("findings.jsonl")))
        ctx.state["_finish_ok"] = True
        ctx.put(f"finish/candidate-{cid.replace(':', '-').replace('/', '-')}.json", dict(scope=scope, candidate_id=cid))
        return dict(status="finished", scope=scope, findings=len(ctx.rows("findings.jsonl")))
    areas = _scope_areas(ctx, scope)
    cov = _coverage_by_area(ctx)
    failed, open_areas = [], []
    for e in areas:
        if e.get("status") != "has_signal" and not e.get("has_signal"):
            continue
        a = e["area"]
        if a not in cov:
            failed.append(f"I3: {a} has signal and no coverage row")
            open_areas.append(a)
        elif cov[a].get("status") == "findings" and not (cov[a].get("finding_ids") or cov[a].get("candidate_ids") or []):
            failed.append(f"I3: {a} is marked findings with no finding IDs")
            open_areas.append(a)
        elif not _area_searched(ctx, a, e):
            failed.append(f"I3: {a} was not searched by its label, area or words")
            open_areas.append(a)
    if not group_only:
        calcs = set()
        for e in ctx.trace.read():
            if e.get("tool") == "t3_calc" and not e.get("error"):
                args_c = (e.get("detail") or {}).get("args") or {}
                if args_c.get("name"):
                    calcs.add(args_c["name"])
        listed = ctx.call("t3_calc_list", {})
        names = {c.get("name") if isinstance(c, dict) else c for c in (listed.get("calculators") or [])}
        # phase 4: loan_flow and cash_calendar must have succeeded, not only been attempted
        for need in ("loan_flow", "cash_calendar"):
            if need not in calcs:
                failed.append(f"phase 4: {need} was not run successfully")
        finds = ctx.rows("findings.jsonl")
        if not any(f.get("depth") == "D4" for f in finds) and not str(args.get("no_d4_reason") or "").strip():
            failed.append("D4: no D4 finding and no no_d4_reason")
        if not any((f.get("kind") or "") in OPPORTUNITY_KINDS for f in finds) and not str(args.get("no_opportunity_reason") or "").strip():
            failed.append("I5: no opportunity finding and no no_opportunity_reason")
        prep = ctx.get("prep_report.json") or {}
        if (prep.get("items_per_source") or {}).get("bureau") and not _searched_bureau(ctx):
            failed.append("I3: credit-report tradelines were not searched; use t1 sources [\"bureau\"]")
        from smart_human.agent.tools.t2_profile import cut_page, _page_text
        _page, page_cut = cut_page(_page_text(ctx) or "")
        missed = _opened_profile_sections(ctx, page_cut)
        if missed:
            failed.append("I3: truncated profile sections not opened with t2_profile_page: " + ", ".join(missed[:12]))
            open_areas.extend(missed[:12])
    if failed:
        return dict(status="rejected", gates_failed=failed, open_areas=open_areas,
                    findings=len(ctx.rows("findings.jsonl")))
    rec = dict(no_d4_reason=args.get("no_d4_reason") or "", no_opportunity_reason=args.get("no_opportunity_reason") or "",
               scope=scope)
    ctx.state["_finish_ok"] = True
    if group_only:   # a group session ends; the run's finish is the closing session's
        ctx.put(f"finish/{scope.split(':', 1)[1]}.json", rec)
        return dict(status="finished", scope=scope, findings=len(ctx.rows("findings.jsonl")))
    ctx.put("finish.json", rec)
    ctx.save_run()
    return dict(status="finished", scope=scope or "all", findings=len(ctx.rows("findings.jsonl")))


def investigate_start(ctx, args):
    from smart_human.agent.service import active
    from smart_human.agent.tools.cards_platform import investigate_start_guard
    blocked = investigate_start_guard(ctx)
    if blocked:
        return blocked
    ptr = active.read(ctx.runs, ctx.run.user_id) or {}
    if ptr.get("status") == "investigating":
        return dict(error="already_investigating", reason="this context is already investigating")
    active.set_status(ctx.runs, ctx.run.user_id, ctx.run.run_id, "investigating")
    queue = (ctx.cfg.extra or {}).get("tasks")
    body = dict(context_id=ctx.run.run_id, user=ctx.run.user_id)
    if queue is not None:
        queue.append(body)
    else:
        from smart_human.agent.worker_tasks import enqueue_investigate
        enqueue_investigate(ctx.cfg, body)
    return dict(context_id=ctx.run.run_id, job="queued")


def send(ctx, args):
    from smart_human.agent.service import active
    ph = sorted({p["file"] for p in (ctx.run.placeholders or [])} | {p["file"] for p in ctx.assets.placeholders})
    ptr = active.read(ctx.runs, ctx.run.user_id) or {}
    if ptr.get("context_id") == ctx.run.run_id and ptr.get("status") not in ("in_review", "sending"):
        return dict(error="not_ready", reason=f"the context is {ptr.get('status')}; send only after the run closed and was reviewed")
    if ph:
        ctx.trace.event(tool="insight_send", note="blocked: placeholders in use", placeholders=ph)
        return dict(status="blocked", sent=0, reason=f"nothing sent: {len(ph)} placeholder file(s) in use", placeholders=ph)
    return dict(status="not_built", sent=0, messages=len(ctx.rows("messages.jsonl")), reason="outbox spec not written; nothing is sent")


def register(reg):
    reg.tool("insight_context", "This run in short: context_id, cut-off and send date, missing and stale sources, what is true now "
             "(current state), the areas with data by investigator group, and how many findings exist. Call it first.",
             schema({}, []), roles=READ_ROLES)(context_summary)
    reg.tool("insight_load_profile", "Load the user's profile for this run: which profile (contract, built_at, window), whether it is "
             "newer than the cut-off, source freshness, and the outline of every section with its status. Read sections with t2_section "
             "and values with t2_fact. page_only means only the rendered page exists: read it with t2_profile_page. No profile means: work "
             "from raw data. data_sources says where a stage user's data came from.", schema({}, []), roles=READ_ROLES)(load_profile)
    reg.tool("insight_area_brief", "Everything to start an area group (or one area) in one call: for each area with data its status, "
             "counts, dates, senders, search words, profile facts, three samples read in full, coverage so far and its findings; "
             "and the areas with no data (record them as skipped).",
             schema(dict(group=S("investigator group, from insight_context"), area=S("one area instead of a group")), []),
             roles=("investigator",))(area_brief)
    reg.tool("list_findings", "This run's findings in short form (id, area, title, depth, status, verdict), optionally only one status "
             "(proposed | passed | held | removed).", schema(dict(status=S("proposed | passed | held | removed")), []),
             roles=("auditor", "writer", "card"))(list_findings)
    reg.tool("insight_coverage", "Step 6: which areas with data have no coverage, and which nothing_found rows rest on fewer than two "
             "searches. Also returns findings: how many findings this run has stored so far.", schema({}, []), llm=False)(coverage_check)
    reg.tool("insight_dedupe_tier0", "Steps 7-8: link findings that share a key by writing them into related. "
             "It does not re-run T6 and it does not merge findings.", schema({}, []), llm=False)(dedupe_tier0)
    reg.tool("insight_safety_order", "Steps 10 and 12: order the findings for review and write the review bundle (safety rules not "
             "built yet).", schema({}, []), llm=False)(safety_order)
    reg.tool("insight_audit_settle", "After one finding's audit: if it is still proposed with no verdict, hold it as audit_incomplete, "
             "then ask for review when every proposed finding has a verdict or a hold.",
             schema(dict(finding_id=S()), ["finding_id"]), llm=False)(settle_audit)
    reg.tool("insight_close", "Step 15: every area and finding is accounted for (A8), costs are written and the run goes to review.",
             schema({}, []), llm=False)(close)
    reg.tool("insight_send", "Step 14, after review: send the approved messages. Refuses while placeholder files are in use; the "
             "outbox is not built yet.", schema({}, []), llm=False)(send)
    reg.tool("insight_investigator_brief", "The investigator's inputs: run_context, area_map (optionally one group plus unmapped), "
             "checker_findings with chk: IDs, and profile_outline from the rendered page.",
             schema(dict(group=S("optional investigator group")), []), llm=False, roles=("investigator",))(investigator_brief)
    reg.tool("insight_finish", "End the investigation. Code checks coverage of every has_signal area, phase 4 calculators, a D4 "
             "finding or no_d4_reason, and an opportunity finding or no_opportunity_reason.",
             schema(dict(no_d4_reason=S(), no_opportunity_reason=S(), scope=S("group:<g> for a group step")), []),
             roles=("investigator",))(insight_finish)
    reg.tool("insight_investigate_start", "Queue the investigator session for this context. Returns at once.",
             schema({}, []), llm=False)(investigate_start)
