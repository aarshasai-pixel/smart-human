"""Step 5 · Investigator, in sessions (assets/investigator_sessions_v1.json).

Why sessions: one session over every area outgrew the context (older tool results were trimmed, profile reads included)
and a small model then closed areas from search snippets. Each session now gets a small scope and its own context:

  1. one session per group with areas that have signal (credit, income, spend, ...): those areas' map entries, the
     profile sections for that group in full with numbered, citable lines, and the findings so far; ends with
     insight_finish(scope="group:<group>")
  2. one session for `unmapped` when it has items; ends with insight_finish(scope="group:unmapped")
  3. the closing session: opportunities, links across areas, the overall story and plan (phases 2-4); ends with
     insight_finish() for the whole run

Each session keeps its own transcript (investigator/<name>.json): a Cloud Tasks retry resumes the unfinished session and
skips finished ones. Calls, seconds and cost are budgeted per session and in total (limits.toml [investigator]).
An auditor's fix request (extra) runs one targeted session, as before.
"""
import json
import time

from smart_human.agent.llm.agent_loop import run_agent
from smart_human.agent.tools.insight import investigator_brief

SESSIONS_ASSET = "investigator_sessions_v1.json"
DONE = ("done", "no_more_calls")


def context_text(ctx, mode="deep", extra=""):
    """The single-session brief (auditor fix requests, platform area_investigator)."""
    bundle = investigator_brief(ctx, {})
    parts = [json.dumps(bundle, ensure_ascii=False, default=str)]
    if extra:
        parts += ["## This session", extra]
    if ctx.t2 is None and (bundle.get("profile_outline") or bundle.get("profile_mode") == "page_only"):
        parts.append(bundle.get("profile_how") or "Read profile sections with t2_profile_page and cite lines as page:<key>#L<n>.")
    else:
        parts.append("Cite profile values as fact: IDs from t2_fact, or page lines as page:<key>#L<n>.")
    if bundle.get("ledger"):
        parts.append(bundle["ledger"])
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------------------------- session inputs
def _cfg(ctx):
    try:
        return ctx.assets.json(SESSIONS_ASSET) or {}
    except Exception:  # noqa: BLE001 - a missing asset means defaults
        return {}


def _has_signal(e):
    return e.get("status") == "has_signal" or bool(e.get("has_signal"))


def plan(ctx):
    """[(name, scope, areas)] in order: groups with signal, unmapped, then the closing session."""
    cfg = _cfg(ctx)
    am = ctx.get("area_map.json") or {}
    entries = am.get("areas") or []
    order = list(cfg.get("group_order") or [])
    groups = []
    for e in entries:
        g = e.get("group")
        if g and g not in groups and g not in order:
            order.append(g)
    for g in order:
        areas = [e["area"] for e in entries if e.get("group") == g and _has_signal(e) and e["area"] != "unmapped"]
        if areas:
            groups.append((g, f"group:{g}", areas))
    um = next((e for e in entries if e.get("area") == "unmapped"), None)
    if um and (_has_signal(um) or int(um.get("evidence_count") or um.get("items") or 0) > 0):
        groups.append(("unmapped", "group:unmapped", ["unmapped"]))
    groups.append(("closing", "", None))
    return groups


def _profile_sections(ctx, name, budget):
    """The profile sections for this session, numbered and citable, whole until the budget is spent; then cut with the
    offset to continue from (t2_profile_page uses the same numbering and offsets)."""
    from smart_human.agent.tools.t2_profile import _page_text, numbered, page_sections
    text = _page_text(ctx)
    if not text:
        return [], []
    cfg = _cfg(ctx)
    words = [w.lower() for w in (cfg.get("profile_sections") or {}).get(name, [])]
    always = [w.lower() for w in cfg.get("profile_always") or []]
    out, given, left = [], [], budget
    for key, title, lines in page_sections(text):
        t = title.lower()
        if not (any(w in t for w in always) or any(w in t for w in words)):
            continue
        body = numbered(key, lines)
        if left <= 500:
            out.append(dict(key=key, title=title, text="", next_offset="0",
                            note=f"not included (budget): open it with t2_profile_page(section='{key}')"))
            continue
        part = body[:left]
        row = dict(key=key, title=title, text=part)
        if len(part) < len(body):
            row.update(next_offset=str(len(part)), note=f"cut: continue with t2_profile_page(section='{key}', offset={len(part)})")
        else:
            given.append(key)
        out.append(row)
        left -= len(part)
    return out, given


def _findings_short(ctx):
    return [dict(id=f.get("finding_id"), area=f.get("area"), subject=f.get("subject"), kind=f.get("kind"),
                 depth=f.get("depth"), title=f.get("title"), status=f.get("status"))
            for f in ctx.rows("findings.jsonl") if f.get("status") != "removed"]


def session_text(ctx, name, scope, areas):
    cfg = _cfg(ctx)
    am = ctx.get("area_map.json") or {}
    prep = ctx.get("prep_report.json") or {}
    budget = int((cfg.get("limits") or {}).get("max_profile_chars") or 60000)
    sections, given = _profile_sections(ctx, name, budget)
    if given:
        ctx.trace.event(tool="session:profile", session=name, sections=given)
    run_context = dict(today=ctx.run.send_date or ctx.run.data_cutoff, data_cutoff=ctx.run.data_cutoff,
                       send_date=ctx.run.send_date, context_id=ctx.run.run_id,
                       missing_sources=[m.get("text") for m in ctx.run.missing_sources or []],
                       stale_sources=[f["source"] for f in (prep.get("freshness") or []) if isinstance(f, dict) and f.get("stale")])
    profile = dict(mode="structured" if ctx.t2 is not None else ("page_only" if sections else "none"),
                   how=("Each section line starts with its number: cite it as page:<key>#L<n>. The profile is the pipeline's "
                        "reading of the data; confirm amounts and dates in raw items when you can and cite both."),
                   sections=sections)
    if name == "closing":
        bundle = dict(session=dict(name="closing", task=cfg.get("closing_task", ""),
                                   finish='insight_finish() with no scope, after phases 2-4 (no_d4_reason / no_opportunity_reason only '
                                          'when you really found none)'),
                      run_context=run_context, findings=_findings_short(ctx),
                      area_summary=[dict(area=e["area"], group=e.get("group"), status=e.get("status"),
                                         items=e.get("evidence_count")) for e in am.get("areas") or []],
                      profile=profile)
        if prep.get("ledger_rows") == 0:
            bundle["ledger"] = "No ledger rows this run: loan_flow and cash_calendar will return zeros; build the picture from the profile and raw items."
        return json.dumps(bundle, ensure_ascii=False, default=str)
    entries = [e for e in am.get("areas") or [] if e.get("area") in set(areas)]
    task = (cfg.get("unmapped_task") if name == "unmapped" else cfg.get("group_task")) or ""
    chk = [c for c in (ctx.get("checker_findings.json") or []) if isinstance(c, dict) and c.get("area") in set(areas)]
    bundle = dict(session=dict(name=name, scope=scope, areas=areas, task=task,
                               finish=f'insight_finish(scope="{scope}") once every area above has a finding or a coverage row'),
                  run_context=run_context, areas=entries, checker_findings=chk, findings_so_far=_findings_short(ctx), profile=profile)
    if name == "credit" and (prep.get("items_per_source") or {}).get("bureau"):
        bundle["must_read"] = ["Search sources [\"bureau\"] and read every tradeline with t1_get (open and closed): an open loan can "
                               "sit in unmapped when area discovery missed it."]
    return json.dumps(bundle, ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------------------------- run
def _single(ctx, mode, extra):
    resume = None
    stored = ctx.get("investigator_transcript.json")
    if stored and stored.get("messages") and stored.get("stopped") not in DONE:
        resume = stored["messages"]
    ctx.state["_finish_ok"] = False
    ctx.state["_session_areas"] = None
    res = run_agent(ctx, "investigator", context_text(ctx, mode, extra), resume=resume)
    return [dict(session="single", stopped=res.stopped, tool_calls=res.tool_calls, cost=round(res.cost, 4),
                 proposals=sum(1 for c in res.calls if c["name"] == "t6_propose_finding"))]


def _sessions(ctx):
    cfg = _cfg(ctx)
    lim_all = ctx.limits("investigator")
    per = cfg.get("limits") or {}
    total_s = float(lim_all.get("max_seconds") or 1500)
    total_usd = float(lim_all.get("max_usd") or lim_all.get("max_cost_usd") or 8.0)
    t0, spent, out = time.time(), 0.0, []
    for name, scope, areas in plan(ctx):
        key = f"investigator/{name}.json"
        stored = ctx.get(key) or {}
        if stored.get("stopped") in DONE:
            out.append(dict(session=name, stopped=stored["stopped"], skipped="finished before (resumed task)"))
            spent += float(stored.get("cost") or 0)
            continue
        left_s, left_usd = total_s - (time.time() - t0), total_usd - spent
        if left_s < 30 or left_usd <= 0:
            out.append(dict(session=name, stopped="not_started", reason="investigator time or cost budget spent"))
            continue
        calls = int(per.get("closing_tool_calls" if name == "closing" else
                            "unmapped_tool_calls" if name == "unmapped" else "group_tool_calls") or 60)
        share = float(per.get("max_seconds_per_session") or 600)
        ctx.state["_finish_ok"] = False
        ctx.state["_continue_rounds"] = 0
        ctx.state["_session_areas"] = set(areas) if areas is not None else None
        ctx.trace.event(tool="session:start", session=name, scope=scope or "all", areas=areas or [])
        before = len(ctx.rows("findings.jsonl"))
        res = run_agent(ctx, "investigator", session_text(ctx, name, scope, areas),
                        resume=stored.get("messages") if stored.get("messages") else None, transcript_key=key,
                        limits=dict(max_tool_calls=calls, max_seconds=min(share, left_s), max_usd=left_usd))
        spent += res.cost
        row = dict(session=name, scope=scope or "all", stopped=res.stopped, tool_calls=res.tool_calls, cost=round(res.cost, 4),
                   proposals=sum(1 for c in res.calls if c["name"] == "t6_propose_finding"),
                   findings_added=len(ctx.rows("findings.jsonl")) - before, finished=bool(ctx.state.get("_finish_ok")))
        ctx.trace.event(tool="session:end", **row)
        out.append(row)
    ctx.state["_session_areas"] = None
    return out


def run(ctx, mode="deep", extra=""):
    if ctx.llm is None:
        return dict(status="skipped", note="no LLM provider configured")
    if ctx.assets.prompt_is_placeholder("investigator") and getattr(ctx.llm, "name", "") != "mock":
        ctx.trace.event(tool="step:investigator", note="skipped: prompts/investigator.md is a placeholder")
        return dict(status="skipped", note="investigator prompt is a placeholder")
    single = bool(extra) or (_cfg(ctx).get("mode") == "single") or (ctx.cfg.extra or {}).get("investigator_mode") == "single"
    rows = _single(ctx, mode, extra) if single else _sessions(ctx)
    ctx.put("investigator_sessions.json", dict(mode="single" if single else "sessions", sessions=rows))
    findings = ctx.rows("findings.jsonl")
    calls = sum(r.get("tool_calls") or 0 for r in rows)
    props = sum(r.get("proposals") or 0 for r in rows)
    last = rows[-1].get("stopped") if rows else ""
    ctx.trace.event(tool="step:investigator", stopped=last, tool_calls=calls, findings=len(findings), sessions=len(rows))
    return dict(status="done", note=f"{len(findings)} findings · {len(rows)} session(s), {calls} tool calls, {props} proposals, last {last}",
                findings=len(findings))
