"""The agent loop (BUILD_PLAN §5): how an LLM step uses the tools.

    res = run_agent(ctx, "investigator", user_text)     # role from assets/roles.toml, prompt from prompts/<role>.md

send the prompt + the role's tool declarations -> run every function call the model makes through the registry (only the
role's tools) -> send the results back -> repeat, until the model stops calling tools, calls its done tool (submit_*),
or a limit is hit (tool calls, tokens, cost, seconds: assets/limits.toml). Every turn and tool call is traced.

Privacy guard: unless [agent] allow_real_users is on, a real provider runs only for made-up (fixture) users.
"""
import json
import time
from dataclasses import dataclass, field

from smart_human.agent.core.errors import is_error
from smart_human.agent.llm.base import total_tokens

DEFAULT_LIMITS = dict(max_tool_calls=50, max_tokens=500_000, max_cost_usd=1.0, max_seconds=600)


@dataclass
class AgentResult:
    role: str
    stopped: str = ""             # done | no_more_calls | limit:<what> | privacy_guard | not_configured | error:<...>
    text: str = ""
    submitted: dict = None        # the done tool's arguments
    tool_calls: int = 0
    tokens: int = 0
    cost: float = 0.0
    messages: list = field(default_factory=list)
    calls: list = field(default_factory=list)   # [{name, args, error}]


def roles(ctx):
    r = ctx.state.get("_roles")
    if r is None:
        r = ctx.assets.json("roles.toml")
        ctx.state["_roles"] = r
    return r


def privacy_ok(ctx):
    if ctx.llm is None or getattr(ctx.llm, "name", "") == "mock":
        return True
    return bool(ctx.cfg.allow_real_users) or bool(getattr(ctx.source, "is_fixture", False))


def _cost_limit(lim):
    if lim.get("max_usd") not in (None, ""):
        return float(lim["max_usd"])
    return float(lim.get("max_cost_usd") or DEFAULT_LIMITS["max_cost_usd"])


def _msg_chars(msgs):
    return len(json.dumps(msgs, ensure_ascii=False, default=str))


def _trim(msgs, cfg):
    if not cfg:
        return msgs
    start = int(cfg.get("start_chars") or 0)
    hard = int(cfg.get("hard_cap_chars") or 0)
    cut = int(cfg.get("cut_chars") or 0)
    keep = int(cfg.get("keep_recent_results") or 6)
    n = _msg_chars(msgs)
    if n < start and n < hard:
        return msgs
    # drop oldest tool results first, keeping the newest `keep`
    tool_idxs = [i for i, m in enumerate(msgs) if m.get("role") == "tool"]
    drop = set(tool_idxs[:-keep] if keep else tool_idxs)
    removed = 0
    out = []
    for i, m in enumerate(msgs):
        if i in drop and removed < max(cut, n - start if start else cut):
            removed += len(json.dumps(m, ensure_ascii=False, default=str))
            # Keep one stub per original result. Gemini rejects a turn whose functionResponse
            # count does not match the functionCall count of the model turn before it.
            stubs = []
            for r in (m.get("results") or []):
                stub = dict(name=(r.get("name") if isinstance(r, dict) else None) or "trimmed",
                            result=dict(trimmed=True, note="older tool result removed"))
                if isinstance(r, dict) and r.get("id"):
                    stub["id"] = r["id"]
                stubs.append(stub)
            out.append(dict(role="tool", results=stubs or [dict(name="trimmed", result=dict(trimmed=True, note="older tool result removed"))]))
        else:
            out.append(m)
    return out


def status_line(ctx, role, calls_used, calls_left, usd_left):
    if role != "investigator":
        return None
    am = ctx.get("area_map.json") or {}
    cov = {r["area"] for r in ctx.rows("coverage.jsonl")}
    finds = {f.get("area") for f in ctx.rows("findings.jsonl")}
    cands = {c.get("area") for c in ctx.rows("candidates.jsonl") if c.get("status") in ("open", "deepening", "proposed")}
    scope = ctx.state.get("_session_areas")   # a session works a set of areas; None means the whole map
    open_areas = [e["area"] for e in am.get("areas") or []
                  if (e.get("status") == "has_signal" or e.get("has_signal")) and e["area"] not in cov and e["area"] not in finds
                  and e["area"] not in cands
                  and (scope is None or e["area"] in scope)]
    last_close = ctx.state.get("_last_close_calls", 0)
    since = max(0, calls_used - last_close)
    nudges = ctx.assets.json("limits.toml").get("nudges") or {}
    line = dict(calls_used=calls_used, calls_left=calls_left, usd_left=round(usd_left, 2),
                open_areas=open_areas, calls_since_last_close=since)
    if since >= int(nudges.get("calls_without_closing") or 15):
        line["nudge"] = "propose a finding or mark an area" if ctx.state.get("_session_phase") == "propose" else "propose or mark an area"
    if calls_left <= int(nudges.get("wrap_up_calls_left") or 30):
        line["nudge"] = "start wrapping up"
    return line


def run_agent(ctx, role, user_text, system=None, resume=None, transcript_key="investigator_transcript.json", limits=None):
    """transcript_key: where an investigator session's transcript is kept (one per session). limits: overrides for this
    session (max_tool_calls, max_seconds, max_usd ...), merged over the role's limits."""
    tkey = transcript_key
    cfg = roles(ctx).get(role)
    res = AgentResult(role=role)
    if cfg is None:
        res.stopped = f"error:no role {role} in roles.toml"
        return res
    if ctx.llm is None:
        res.stopped = "not_configured"
        return res
    if not privacy_ok(ctx):
        res.stopped = "privacy_guard"
        ctx.trace.event(tool=f"llm:{role}", error="privacy guard: real users may not be sent to the LLM ([agent] allow_real_users)")
        return res
    if system is None:
        system, _ = ctx.assets.prompt(cfg.get("prompt", role))
    allowed = list(cfg.get("tools", []))
    decl = ctx.tools.declarations(allowed) if allowed else None
    lim = dict(DEFAULT_LIMITS, **ctx.limits(role))
    if limits:
        lim.update({k: v for k, v in limits.items() if v is not None})
        if "max_usd" in limits:
            lim["max_cost_usd"] = limits["max_usd"]
    done_tool = cfg.get("done_tool") or ""
    msgs = list(resume) if resume else [dict(role="user", text=user_text)]
    t0 = time.time()
    max_out = int(lim.get("max_output_tokens") or 8192)
    thinking = lim.get("effort") or cfg.get("thinking") or None
    cost_lim = _cost_limit(lim)
    extended = False
    trim_cfg = (ctx.assets.json("limits.toml").get("context_trim") or {}) if role == "investigator" else {}
    while True:
        msgs = _trim(msgs, trim_cfg)
        for what, over in (("tool_calls", res.tool_calls >= lim["max_tool_calls"]), ("tokens", res.tokens >= lim["max_tokens"]),
                           ("cost", res.cost >= cost_lim), ("seconds", time.time() - t0 >= lim["max_seconds"])):
            if over:
                res.stopped = f"limit:{what}"
                res.messages = msgs
                if role == "investigator":
                    ctx.put(tkey, dict(messages=msgs, tool_calls=res.tool_calls, cost=res.cost, tokens=res.tokens, stopped=res.stopped))
                return res
        t1 = time.time()
        try:
            r = ctx.llm.generate(role, system, msgs, tools=decl, model=cfg.get("model") or None, thinking=thinking,
                                 max_tokens=max_out)
        except Exception as e:
            res.stopped = f"error:{type(e).__name__}: {e}"[:300]
            ctx.trace.event(tool=f"llm:{role}", error=res.stopped, duration=time.time() - t1)
            res.messages = msgs
            if role == "investigator":
                ctx.put(tkey, dict(messages=msgs, tool_calls=res.tool_calls, cost=res.cost, tokens=res.tokens, stopped=res.stopped))
            return res
        toks = total_tokens(r.usage)
        res.tokens += toks
        res.cost += r.cost or 0.0
        ctx.trace.event(tool=f"llm:{role}", tokens=toks, usage=dict(r.usage or {}), model=getattr(r, "model", None), cost=r.cost,
                        duration=time.time() - t1, calls=[c["name"] for c in r.calls])
        msgs.append(dict(role="model", text=r.text, calls=r.calls, raw=r.raw))
        if r.text:
            res.text = r.text
        if not r.calls:
            # A text reply is not a finished investigation. Keep going until insight_finish succeeds or the continue budget is spent.
            if role == "investigator" and not ctx.state.get("_finish_ok"):
                n = int(ctx.state.get("_continue_rounds") or 0) + 1
                max_r = int((ctx.assets.json("limits.toml").get("reprompts") or {}).get("coverage_gaps") or 1)
                if n <= max_r and res.tool_calls < int(lim["max_tool_calls"]):
                    ctx.state["_continue_rounds"] = n
                    if r.text:
                        msgs.append(dict(role="model", text=r.text, calls=[], raw=r.raw))
                    phase = ctx.state.get("_session_phase")
                    if phase == "propose":
                        nxt = ("You stopped without a successful insight_finish. Continue: search every "
                               "open area, propose each finding in the standard structure with evidence, and call insight_finish again. "
                               "Do not mark an area with items as not_enough_data.")
                    elif phase == "investigate":
                        nxt = ("You stopped without a successful insight_finish. Continue this finding: read the evidence, "
                               "then t6_propose_finding with its finding_id or drop_finding, and call insight_finish again.")
                    elif phase == "deep":
                        nxt = ("You stopped without a successful insight_finish. Continue this candidate: read the evidence, "
                               "then t6_propose_finding or drop_candidate, and call insight_finish again.")
                    else:
                        nxt = ("You stopped without a successful insight_finish. Continue the investigation: search every "
                               "open area, propose supported findings, and call insight_finish again. Do not mark an area "
                               "with items as not_enough_data.")
                    msgs.append(dict(role="user", text=nxt))
                    if role == "investigator":
                        ctx.put(tkey, dict(messages=msgs, tool_calls=res.tool_calls, cost=res.cost,
                                                                    tokens=res.tokens, stopped=None))
                    continue
            res.stopped = "no_more_calls"
            if role == "investigator":
                ctx.put(tkey, dict(messages=msgs, tool_calls=res.tool_calls, cost=res.cost, tokens=res.tokens, stopped=res.stopped))
            break
        results, done = [], False
        for c in r.calls:
            out = ctx.tools.call(ctx, c["name"], c.get("args") or {}, role=role, allowed=allowed)
            res.tool_calls += 1
            if isinstance(out, dict) and role == "investigator":
                st = status_line(ctx, role, res.tool_calls, max(0, int(lim["max_tool_calls"]) - res.tool_calls),
                                 max(0.0, cost_lim - res.cost))
                if st:
                    out = dict(out)
                    if "status" in out and not isinstance(out.get("status"), dict):
                        out["finish_status"] = out["status"]
                    out["status"] = st
            res.calls.append(dict(name=c["name"], args=c.get("args"), error=out.get("error") if isinstance(out, dict) else None))
            results.append(dict(id=c.get("id"), name=c["name"], result=out))
            if c["name"] in ("record_coverage", "t6_propose_finding", "insight_finish", "record_candidate", "drop_candidate", "drop_finding"):
                ctx.state["_last_close_calls"] = res.tool_calls
            finish_st = (out.get("finish_status") or out.get("status")) if isinstance(out, dict) else None
            if c["name"] == done_tool and isinstance(out, dict) and finish_st == "rejected" and not extended:
                extra = int(lim.get("extension_after_gate_reject") or 0)
                if extra:
                    lim["max_tool_calls"] = int(lim["max_tool_calls"]) + extra
                    extended = True
            elif c["name"] == done_tool and not is_error(out) and (not isinstance(out, dict) or finish_st != "rejected"):
                res.submitted, done = dict(c.get("args") or {}), True
            elif role == "writer" and c["name"] == "submit_message" and is_error(out):
                n = int(ctx.state.get("_submit_message_fails") or 0) + 1
                ctx.state["_submit_message_fails"] = n
                if n >= 2:
                    res.stopped = "refused_twice"
                    done = True
        msgs.append(dict(role="tool", results=results))
        if done:
            res.stopped = "done"
        if role == "investigator":
            ctx.put(tkey, dict(messages=msgs, tool_calls=res.tool_calls, cost=res.cost, tokens=res.tokens, stopped=res.stopped or None))
        if done:
            break
    res.messages = msgs
    return res
