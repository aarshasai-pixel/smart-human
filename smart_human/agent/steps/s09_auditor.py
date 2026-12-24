"""Step 9 · Auditor (H14). One session per proposed finding. The first user message is
{run_context, current_state, finding, tier0}; the investigator transcript is never included (A5).
A fix verdict sends the finding back to the investigator once ([reprompts] per_high_finding).
"""
import json
from concurrent.futures import ThreadPoolExecutor, as_completed

from smart_human.agent.llm.agent_loop import run_agent
from smart_human.agent.steps import s05_investigator


def _didnt(ctx, item, reason):
    have = {d.get("item") for d in ctx.run.didnt_finish}
    if item not in have:
        ctx.run.didnt_finish.append(dict(item=item, reason=reason))


def run_context(ctx):
    return dict(today=ctx.run.send_date or ctx.run.data_cutoff, data_cutoff=ctx.run.data_cutoff,
                send_date=ctx.run.send_date, context_id=ctx.run.run_id)


def first_message(ctx, finding):
    body = dict(run_context=run_context(ctx), current_state=ctx.get("current_state.json") or {},
                finding=finding, tier0=finding.get("tier0") or dict(status="passed", warnings=finding.get("warnings") or []))
    return json.dumps(body, ensure_ascii=False, default=str)


def _audit_one(ctx, finding):
    ctx.trace.step = "auditor"
    res = run_agent(ctx, "auditor", first_message(ctx, finding))
    return finding["finding_id"], res


def _reprompt_and_reaudit(ctx, finding):
    fix = (finding.get("verification") or {}).get("fix") or ""
    extra = (f"The auditor asked for a fix on {finding['finding_id']}. Apply it and propose the corrected finding. "
             f"Fix: {fix}")
    s05_investigator.run(ctx, extra=extra)
    again = next((f for f in ctx.rows("findings.jsonl") if f.get("finding_id") == finding["finding_id"]), finding)
    if again.get("status") != "proposed":
        return again
    _audit_one(ctx, again)
    return next((f for f in ctx.rows("findings.jsonl") if f.get("finding_id") == finding["finding_id"]), again)


def run(ctx):
    if ctx.llm is None:
        return dict(status="skipped", note="no LLM provider configured")
    if ctx.assets.prompt_is_placeholder("auditor") and getattr(ctx.llm, "name", "") != "mock":
        ctx.trace.event(tool="step:auditor", note="skipped: prompts/auditor.md is a placeholder")
        return dict(status="skipped", note="auditor prompt is a placeholder")
    lim = ctx.limits("auditor_run")
    max_findings = int(lim.get("max_findings") or 80)
    max_usd = float(lim.get("max_usd") or 30)
    parallel = max(1, int(lim.get("parallel_sessions") or 1))
    if getattr(ctx.llm, "name", "") == "mock":
        parallel = 1
    proposed = [f for f in ctx.rows("findings.jsonl") if f.get("status") == "proposed"]
    from smart_human.agent.dossier.prepare import investigator_mode
    if investigator_mode(ctx) == "cards":
        proposed = [f for f in proposed if (f.get("route") or "send") == "send"]
    todo, rest = proposed[:max_findings], proposed[max_findings:]
    for f in rest:
        _didnt(ctx, f["finding_id"], "auditor_run.max_findings reached; finding not audited")
    spent, audited, sessions = 0.0, 0, 0
    i = 0
    while i < len(todo):
        if spent >= max_usd:
            for f in todo[i:]:
                _didnt(ctx, f["finding_id"], "auditor_run.max_usd reached; finding not audited")
            break
        batch = todo[i:i + parallel]
        i += len(batch)
        results = []
        if parallel == 1 or len(batch) == 1:
            results = [_audit_one(ctx, f) for f in batch]
        else:
            with ThreadPoolExecutor(max_workers=parallel) as pool:
                futs = [pool.submit(_audit_one, ctx, f) for f in batch]
                for fut in as_completed(futs):
                    results.append(fut.result())
        for fid, res in results:
            sessions += 1
            spent += res.cost or 0.0
            finding = next((f for f in ctx.rows("findings.jsonl") if f.get("finding_id") == fid), None)
            if not finding:
                continue
            if finding.get("status") == "proposed" and (finding.get("verification") or {}).get("verdict") == "fix":
                n = int((ctx.assets.json("limits.toml").get("reprompts") or {}).get("per_high_finding") or 1)
                if n >= 1:
                    finding = _reprompt_and_reaudit(ctx, finding)
                    sessions += 1
                if finding.get("status") == "proposed":
                    _didnt(ctx, fid, "auditor fix failed again")
            elif finding.get("status") == "proposed":
                _didnt(ctx, fid, f"auditor session ended without a verdict ({res.stopped})")
            else:
                audited += 1
    ctx.trace.event(tool="step:auditor", sessions=sessions, audited=audited, cost=spent)
    return dict(status="done", note=f"{sessions} sessions, {audited} findings left the proposed state", sessions=sessions)
