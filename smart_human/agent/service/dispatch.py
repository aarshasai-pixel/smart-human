"""One HTTP request -> (status, JSON body). The WSGI app (smart_human/api/agent.py) and the tests call handle().

Answers (agent-platform reads them as in PLATFORM_BUILD_SPEC.md §1 F7):
  200 the tool's result; a problem the model can fix is 200 {error, reason} (a 4xx body never reaches the model)
  400 no gs-user-id header, or a body that is not a JSON object: the platform is misconfigured, not the model wrong
  404 / 405 unknown path / not POST
  503 a transient storage fault while loading the context: the platform retries read tools
Side-effect tools need the idempotency-key header the platform sends; the first answer per key is stored in the run
(idem/<sha256 of key>.json) and returned again for the same key.
"""
import hashlib
import json
import time

from smart_human.agent.service.contexts import ServiceError
from smart_human.agent.service.routes import BY_PATH


def _transient(e):
    mod = type(e).__module__
    return mod.startswith("google.api_core") or mod.startswith("google.cloud") or isinstance(e, (ConnectionError, TimeoutError))


CARDS_STAGE_STEPS = (
    "cards_understand", "cards_sweep", "cards_explore", "cards_specialist", "cards_gap",
    "cards_group", "cards_repeats", "cards_consolidate", "cards_prioritize",
)


def _role_from_step(step):
    if not step:
        return None
    s = str(step)
    if s in ("investigator", "g", "cross") or s.startswith("g_") or s.startswith("group:") or s == "area_investigator":
        return "investigator"
    if s in CARDS_STAGE_STEPS:
        return "cards_stage"
    if s == "card_investigator":
        return "card"
    if s == "finding_support":
        return "finding_support"
    if "auditor" in s:
        return "auditor"
    if "writer" in s:
        return "writer"
    return s if s in ("investigator", "auditor", "writer", "cards_stage", "card", "finding_support") else None


def handle(svc, method, path, headers, body_bytes):
    """headers: lower-case names. Returns (status, obj)."""
    if path in ("/healthz", "/v1/insight/healthz"):
        return 200, dict(ok=True)
    route = BY_PATH.get(path)
    if route is None:
        return 404, dict(error="not_found", reason=f"no operation at {path}")
    if method != "POST":
        return 405, dict(error="method_not_allowed", reason="every operation is POST")
    user = (headers.get("gs-user-id") or "").strip()
    if not user:
        return 400, dict(error="missing_user", reason="the gs-user-id header is required")
    try:
        body = json.loads(body_bytes or b"{}")
    except ValueError:
        return 400, dict(error="bad_json", reason="the body is not JSON")
    if not isinstance(body, dict):
        return 400, dict(error="bad_body", reason="the body must be a JSON object")
    context_id = body.pop("context_id", None) or None
    step = body.pop("_step", None)
    try:
        ctx = svc.context(user, context_id)
    except ServiceError as e:
        return 200, e.payload()
    except Exception as e:  # noqa: BLE001 - storage faults while loading: retry; anything else is a bug, also 503 once
        if _transient(e):
            return 503, dict(error="unavailable", reason=f"{type(e).__name__}: storage not reachable, try again")
        return 503, dict(error="context_load_failed", reason=f"{type(e).__name__}: {str(e)[:200]}")
    idem_key = None
    if route.side_effect:
        k = (headers.get("idempotency-key") or "").strip()
        if not k:
            return 200, dict(error="missing_idempotency_key", reason=f"{route.tool} changes the run and needs the idempotency-key header")
        idem_key = ctx.key(f"idem/{hashlib.sha256(k.encode()).hexdigest()}.json")
        done = ctx.runs.get_json(idem_key)
        if done is not None:
            return 200, done["result"]
    t0 = time.time()
    role = _role_from_step(step)
    allowed = None
    if role:
        roles = ctx.assets.json("roles.toml")
        allowed = (roles.get(role) or {}).get("tools")
        if role == "card":
            ctx.state["_session_phase"] = "card"
        elif role in ("cards_stage", "finding_support"):
            ctx.state["_session_phase"] = None
    res = ctx.tools.call(ctx, route.tool, body, role=role, allowed=allowed)
    if role == "investigator" and isinstance(res, dict):
        from smart_human.agent.llm.agent_loop import status_line
        lim = ctx.limits("investigator")
        used = sum(1 for e in ctx.trace.read() if e.get("tool") and not str(e.get("tool")).startswith(("llm:", "step:")))
        max_calls = int(lim.get("max_tool_calls") or 250)
        cost = sum(float(e.get("cost") or 0) for e in ctx.trace.read())
        st = status_line(ctx, role, used, max(0, max_calls - used), max(0.0, float(lim.get("max_usd") or lim.get("max_cost_usd") or 8) - cost))
        if st:
            res = dict(res)
            if "status" in res and not isinstance(res.get("status"), dict):
                res["finish_status"] = res["status"]
            res["status"] = st
    if idem_key and isinstance(res, dict) and not res.get("error"):
        ctx.runs.put_json(idem_key, dict(tool=route.tool, at=round(t0, 3), result=res))
    return 200, res if isinstance(res, dict) else dict(result=res)
