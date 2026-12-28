"""Start an insight run on agent-platform for one user (docs/agent-v1/PLATFORM_BUILD_SPEC.md §7).

    python -m smart_human.agent.trigger --user TEST01                 build the context only
    python -m smart_human.agent.trigger --user TEST01 --send          build it, then send insight_user_run to the platform

1. check the user (allowed_users; made-up data unless allow_real_users)
2. one context per user (A9): a context that is building, ready or in review is reused unless --force
3. build the context: steps 0-4 of the run (start, run prep W2-01, area discovery W2-02, person, checkers), left open
   (no close: the platform's insight_close ends it); the T1 index is copied into the runs store for the service
4. mark it ready in <runs>/_active/<user>.json
5. --send: POST {platform_api}/v1/requests (standalone, async) with requestId <context_id>:run, so a retried trigger
   cannot start a second task for the same context
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone

from smart_human.agent.context import AgentConfig
from smart_human.agent.core.store import open_store
from smart_human.agent.service import active

BUILD_STEPS = [0, 1, 2, 3, 4]


class TriggerError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_context(user, source_spec, cfg, allowed_users, force=False, llm=None):
    """-> {status: built | exists | failed, context_id, ...}."""
    allowed = set(allowed_users or ()) if isinstance(allowed_users, (list, tuple, set, frozenset, type(None))) else allowed_users
    if user not in allowed:
        raise TriggerError(f"user {user} is not in [agent] allowed_users (made-up data only for now)")
    from smart_human.agent.orchestrator import run_user
    from smart_human.agent.sources import open_source
    if not open_source(source_spec, user).is_fixture and not cfg.allow_real_users:
        raise TriggerError(f"the data of {user} is not a made-up fixture and allow_real_users is off")
    runs = open_store(cfg.runs)
    ptr = active.read(runs, user)
    if ptr and ptr.get("status") in active.BUSY and not force:
        return dict(status="exists", context_id=ptr["context_id"], context_status=ptr["status"])
    ctx = run_user(user, source_spec, cfg, llm=llm, only=BUILD_STEPS, close=False)
    cid = ctx.run.run_id
    if ctx.run.status == "failed":
        active.write(runs, user, dict(context_id=cid, status="failed", source=source_spec, built_at=_now(),
                                      reason=str((ctx.run.didnt_finish or [{}])[-1].get("reason", ""))[:300]))
        return dict(status="failed", context_id=cid, steps=ctx.run.steps)
    ctx.put("source.json", dict(spec=source_spec))
    ctx.publish_t1()
    rep = ctx.get("prep_report.json") or {}
    version = hashlib.sha1(json.dumps([rep.get("data_cutoff"), rep.get("items_per_source")], sort_keys=True).encode()).hexdigest()[:12]
    active.write(runs, user, dict(context_id=cid, status="ready", source=source_spec, data_version=version, built_at=_now()))
    return dict(status="built", context_id=cid, data_cutoff=ctx.run.data_cutoff, data_version=version,
                steps=[dict(step=s["step"], status=s["status"]) for s in ctx.run.steps])


def request_body(context_id, client_id, channel, intent="insight_user_run", suffix="run"):
    return dict(clientId=client_id, requestId=f"{context_id}:{suffix}", clientChannel=channel, intentId=intent,
                delivery="async", inputs=dict(context_id=context_id))


def send_request(api, user, body, timeout=30):
    import requests
    r = requests.post(api.rstrip("/") + "/v1/requests", json=body, headers={"gs-user-id": user}, timeout=timeout)
    return dict(http_status=r.status_code, body=r.text[:500])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build a user's insight context and start insight_user_run on agent-platform.")
    ap.add_argument("--user", required=True)
    ap.add_argument("--source", help="data source spec; default: [agent] source with {user} filled in")
    ap.add_argument("--cutoff", help="YYYY-MM-DD: fix the data cut-off (tests)")
    ap.add_argument("--force", action="store_true", help="build a new context even if one is building, ready or in review")
    ap.add_argument("--send", action="store_true", help="send the platform request after the build")
    ap.add_argument("--intent", default="insight_user_run")
    ap.add_argument("--api", help="agent-platform base URL; default: [agent] platform_api")
    ap.add_argument("--runs")
    ap.add_argument("--shared")
    ap.add_argument("--memory")
    ap.add_argument("--allowed", help="comma-separated user IDs; default: [agent] allowed_users")
    a = ap.parse_args(argv)

    from smart_human.config import settings
    s = settings()
    cfg = AgentConfig.from_settings(s, runs=a.runs, shared=a.shared, memory=a.memory)
    if a.cutoff:
        cfg.extra["cutoff"] = a.cutoff
    from smart_human.agent.sources.stage import allowed_users
    allowed = a.allowed.split(",") if a.allowed else allowed_users(s)
    source = a.source or (s.agent_source or "").replace("{user}", a.user)
    if not source:
        print("no data source: pass --source or set [agent] source", file=sys.stderr)
        return 2
    try:
        out = build_context(a.user, source, cfg, allowed, force=a.force)
    except TriggerError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1))
    if a.send and out["status"] in ("built", "exists"):
        api = a.api or s.agent_platform_api
        if not api:
            print("no platform URL: pass --api or set [agent] platform_api", file=sys.stderr)
            return 2
        intent = a.intent
        if intent == "insight_user_run" and (getattr(s, "agent_investigator_mode", "") or "") == "platform_cards":
            intent = "insight_cards_run"
        body = request_body(out["context_id"], s.agent_platform_client, s.agent_platform_channel, intent)
        res = send_request(api, a.user, body)
        print(json.dumps(dict(request=body, response=res), indent=1))
        return 0 if res["http_status"] in (200, 202) else 1
    return 0 if out["status"] in ("built", "exists") else 1


if __name__ == "__main__":
    sys.exit(main())
