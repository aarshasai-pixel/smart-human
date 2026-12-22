"""Step 13 · Writer (H14). One session per finding with status passed, after review.
The first message is {run_context, language, finding, age_at_send, current_state, recent_messages}.
age_at_send is computed in code from each claim's as_of and the run's send_date (A1, A6).
"""
import json
from datetime import date, timedelta

from smart_human.agent.llm.agent_loop import run_agent
from smart_human.agent.steps.s09_auditor import _didnt, run_context


def language(ctx):
    pref = {}
    try:
        pref = ctx.memory.store.get_json(f"{ctx.memory.user_id}/preferences.json") or {}
    except Exception:
        pref = {}
    lang = pref.get("language") or (pref.get("preferences") or {}).get("language") or "en"
    return lang if lang in ("en", "hi", "hinglish") else "en"


def age_at_send(ctx, finding):
    send = (ctx.run.send_date or ctx.run.data_cutoff or date.today().isoformat())[:10]
    send_d = date.fromisoformat(send)
    out = []
    for i, c in enumerate(finding.get("claims") or []):
        as_of = str(c.get("as_of") or "")[:10]
        days = None
        if as_of:
            try:
                days = (send_d - date.fromisoformat(as_of)).days
            except ValueError:
                days = None
        out.append(dict(index=i, as_of=as_of, days=days))
    return out


def recent_messages(ctx, finding):
    send = (ctx.run.send_date or ctx.run.data_cutoff or date.today().isoformat())[:10]
    since = (date.fromisoformat(send) - timedelta(days=30)).isoformat()
    sent = []
    for m in ctx.memory.read("messages_sent"):
        when = str(m.get("sent_at") or m.get("date") or "")[:10]
        if not when or when >= since:
            sent.append(m)
    others = [f.get("title") for f in ctx.rows("findings.jsonl")
              if f.get("status") == "passed" and f.get("finding_id") != finding.get("finding_id") and f.get("title")]
    return dict(messages_sent=sent, other_titles=others)


def first_message(ctx, finding):
    body = dict(run_context=run_context(ctx), language=language(ctx), finding=finding,
                age_at_send=age_at_send(ctx, finding), current_state=ctx.get("current_state.json") or {},
                recent_messages=recent_messages(ctx, finding))
    return json.dumps(body, ensure_ascii=False, default=str)


def run(ctx):
    if ctx.llm is None:
        return dict(status="skipped", note="no LLM provider configured")
    if ctx.assets.prompt_is_placeholder("writer") and getattr(ctx.llm, "name", "") != "mock":
        ctx.trace.event(tool="step:writer", note="skipped: prompts/writer.md is a placeholder")
        return dict(status="skipped", note="writer prompt is a placeholder")
    passed = [f for f in ctx.rows("findings.jsonl") if f.get("status") == "passed"]
    sessions, wrote = 0, 0
    for finding in passed:
        ctx.state["_submit_message_fails"] = 0
        ctx.trace.step = "writer"
        res = run_agent(ctx, "writer", first_message(ctx, finding))
        sessions += 1
        stored = [m for m in ctx.rows("messages.jsonl") if finding["finding_id"] in (m.get("finding_ids") or [])]
        if stored:
            wrote += 1
        else:
            why = "submit_message refused twice" if res.stopped == "refused_twice" else f"writer session ended without a message ({res.stopped})"
            _didnt(ctx, finding["finding_id"], why)
    ctx.trace.event(tool="step:writer", sessions=sessions, wrote=wrote)
    return dict(status="done", note=f"{sessions} sessions, {wrote} messages stored", sessions=sessions)
