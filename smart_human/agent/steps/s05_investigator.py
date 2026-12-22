"""Step 5 · Investigator. One session with the handover prompt; phases come from the prompt, not from limits.toml.

The first user message is the same inputs bundle as insight_investigator_brief (H5).
"""
import json

from smart_human.agent.llm.agent_loop import run_agent
from smart_human.agent.tools.insight import investigator_brief


def context_text(ctx, mode="deep", extra=""):
    bundle = investigator_brief(ctx, {})
    parts = [json.dumps(bundle, ensure_ascii=False, default=str)]
    if extra:
        parts += ["## This session", extra]
    parts.append("Cite profile values as fact: IDs from t2_fact, not from the page.")
    return "\n\n".join(parts)


def run(ctx, mode="deep", extra=""):
    if ctx.llm is None:
        return dict(status="skipped", note="no LLM provider configured")
    if ctx.assets.prompt_is_placeholder("investigator") and getattr(ctx.llm, "name", "") != "mock":
        ctx.trace.event(tool="step:investigator", note="skipped: prompts/investigator.md is a placeholder")
        return dict(status="skipped", note="investigator prompt is a placeholder")
    resume = None
    stored = ctx.get("investigator_transcript.json")
    # Resume only an unfinished session (Cloud Tasks retry). A finished session starts again.
    if stored and stored.get("messages") and stored.get("stopped") not in ("done", "no_more_calls"):
        resume = stored["messages"]
    res = run_agent(ctx, "investigator", context_text(ctx, mode, extra), resume=resume)
    findings = ctx.rows("findings.jsonl")
    ctx.trace.event(tool="step:investigator", stopped=res.stopped, tool_calls=res.tool_calls, findings=len(findings))
    note = f"{res.stopped}, {res.tool_calls} tool calls, {sum(1 for c in res.calls if c['name'] == 't6_propose_finding')} proposals"
    return dict(status="done", note=f"{len(findings)} findings · {note}", findings=len(findings))
