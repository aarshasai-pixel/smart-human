"""Investigator worker (handover H11 option A): Cloud Tasks calls this once per context.

  POST /v1/insight-worker/investigate   body {context_id, user}
  GET  /healthz

Runs s05_investigator with our agent_loop, then coverage / dedupe / safety, then one insight_audit_finding
request per proposed finding, then insight_review.
A retried task resumes from investigator_transcript.json.
"""
import json
import threading

_lock = threading.Lock()
_svc = []


def service():
    with _lock:
        if not _svc:
            from smart_human.agent.context import AgentConfig
            from smart_human.agent.service.contexts import Service
            from smart_human.config import settings
            s = settings()
            from smart_human.agent.sources.stage import allowed_users
            _svc.append(Service(AgentConfig.from_settings(s), allowed_users=allowed_users(s)))
        return _svc[0]


def configure(svc):
    with _lock:
        _svc[:] = [svc]


def reply(start_response, status, obj):
    body = json.dumps(obj, ensure_ascii=False, default=str).encode()
    start_response(f"{status} OK" if status == 200 else f"{status} Error",
                   [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
    return [body]


def run_investigate(svc, user, context_id):
    from smart_human.agent.service import active
    from smart_human.agent.steps import s05_investigator
    from smart_human.agent.tools import insight
    from smart_human.agent.trigger import request_body, send_request
    ctx = svc.context(user, context_id)
    ctx.trace.step = "investigator"
    s05_investigator.run(ctx)
    from smart_human.agent.dossier.prepare import investigator_mode
    if investigator_mode(ctx) == "cards":
        from smart_human.agent.steps import s06_coverage, s07_dedupe, s08_tier0, s12_ordering
        s06_coverage.run(ctx)
        s07_dedupe.run(ctx)
        s08_tier0.run(ctx)
        s12_ordering.run(ctx)
    else:
        insight.coverage_check(ctx, {})
        insight.dedupe_tier0(ctx, {})
        insight.safety_order(ctx, {})
    summary = dict(context_id=ctx.run.run_id, findings=len(ctx.rows("findings.jsonl")),
                   coverage=len(ctx.rows("coverage.jsonl")), tool_calls=sum(1 for e in ctx.trace.read() if e.get("tool")))
    ctx.put("investigate_summary.json", summary)
    api = getattr(svc.cfg, "extra", {}).get("platform_api") or ""
    if not api:
        from smart_human.config import settings
        api = getattr(settings(), "agent_platform_api", "") or ""
    fake = (svc.cfg.extra or {}).get("review_requests")
    sent = []
    # "ready" first: an audit that finishes at once checks this before asking for the review
    active.set_status(ctx.runs, user, ctx.run.run_id, "ready")
    proposed = [f for f in ctx.rows("findings.jsonl") if f.get("status") == "proposed"]
    if investigator_mode(ctx) == "cards":
        from smart_human.agent.steps.s_cards_package import send_ids
        allow = set(send_ids(ctx))
        proposed = [f for f in proposed if f["finding_id"] in allow]
    for f in proposed:
        fid = f["finding_id"]
        body = request_body(ctx.run.run_id, "smart-human-insights", "batch", intent="insight_audit_finding",
                            suffix="audit-" + fid.replace(":", "-").replace("/", "-"))
        body["inputs"] = dict(context_id=ctx.run.run_id, finding_id=fid)
        if fake is not None:
            fake.append(body)
            sent.append(dict(queued=True, intent="insight_audit_finding", finding_id=fid))
        elif api:
            sent.append(send_request(api, user, body))
    if not proposed:
        # Nothing to audit: close now. Otherwise the last audit verdict asks for the review (insight.review_when_audited).
        body = request_body(ctx.run.run_id, "smart-human-insights", "batch", intent="insight_review", suffix="review")
        body["inputs"] = dict(context_id=ctx.run.run_id, summary=summary)
        if fake is not None:
            fake.append(body)
            sent.append(dict(queued=True, intent="insight_review"))
        elif api:
            sent.append(send_request(api, user, body))
    else:
        prior = ctx.get("audits_queued.json") or {}
        passes = int(prior.get("passes") or 0) + 1
        ctx.put("audits_queued.json", dict(finding_ids=[f["finding_id"] for f in proposed], passes=passes))
        leftover = [f for f in ctx.rows("findings.jsonl")
                    if f.get("status") == "proposed" and not f.get("verification")]
        # Second worker pass after audits were queued: hold findings that still have no verdict so review can close.
        if passes >= 2 and leftover:
            insight.settle_unaudited(ctx)
    return dict(status="ok", context_id=ctx.run.run_id, summary=summary, review=sent)


def app(environ, start_response):
    path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD", "")
    if path == "/healthz":
        return reply(start_response, 200, dict(ok=True))
    if path == "/v1/insight-worker/advance" and method == "POST":
        try:
            n = int(environ.get("CONTENT_LENGTH") or 0)
            body = json.loads(environ["wsgi.input"].read(n) or b"{}")
            user, cid = body["user"], body["context_id"]
        except Exception as e:  # noqa: BLE001
            return reply(start_response, 400, dict(error=f"bad task body: {e}"[:300]))
        try:
            from smart_human.agent.tools.cards_platform import advance
            ctx = service().context(user, cid)
            out = advance(ctx, body.get("stage") or "", body.get("round") or "")
        except Exception as e:  # noqa: BLE001
            return reply(start_response, 503, dict(error=f"{type(e).__name__}: {e}"[:300], retry=True))
        return reply(start_response, 200, out)
    if path != "/v1/insight-worker/investigate" or method != "POST":
        return reply(start_response, 404, dict(error="POST /v1/insight-worker/investigate"))
    try:
        n = int(environ.get("CONTENT_LENGTH") or 0)
        body = json.loads(environ["wsgi.input"].read(n) or b"{}")
        user, cid = body["user"], body["context_id"]
    except Exception as e:  # noqa: BLE001
        return reply(start_response, 400, dict(error=f"bad task body: {e}"[:300]))
    try:
        out = run_investigate(service(), user, cid)
    except Exception as e:  # noqa: BLE001
        return reply(start_response, 503, dict(error=f"{type(e).__name__}: {e}"[:300], retry=True))
    return reply(start_response, 200, out)
