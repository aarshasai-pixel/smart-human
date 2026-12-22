"""The insight agent's tool service: the HTTP endpoints agent-platform calls (docs/agent-v1/PLATFORM_BUILD_SPEC.md §2).

  POST /v1/insight/<group>/<op>   one tool per path (smart_human/agent/service/routes.py); JSON body = the tool's
                                  parameters + optional context_id; header gs-user-id (required), idempotency-key
                                  (side-effect tools)
  GET  /healthz

Answers: 200 with the tool's result, or 200 {error, reason} for anything the model can fix; 400 for a missing
gs-user-id or a body that is not a JSON object; 503 for a transient storage fault (smart_human/agent/service/dispatch.py).
Who may call: only agent-platform's activity worker. The platform sends no credentials, only gs-user-id, so deploy this
service where nothing else can reach it (internal ingress). Users: only [agent] allowed_users, made-up data only.

Run: python -m smart_human.api.serve with APP_SERVICE=agent           (the image's command)
     python -m smart_human.api.agent --port 8090                       (local, threaded)
"""
import json
import threading

from smart_human.agent.service import dispatch

_lock = threading.Lock()
_svc = []


def service():
    """The Service, made once per process from the settings (tests call configure() instead)."""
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
    reason = {200: "OK", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed", 503: "Service Unavailable"}.get(status, "")
    start_response(f"{status} {reason}", [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
    return [body]


def app(environ, start_response):
    path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD", "")
    headers = {k[5:].replace("_", "-").lower(): v for k, v in environ.items() if k.startswith("HTTP_")}
    if path == "/healthz":
        return reply(start_response, 200, dict(ok=True))
    try:
        n = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        n = 0
    body = environ["wsgi.input"].read(n) if n > 0 else b""
    status, obj = dispatch.handle(service(), method, path, headers, body)
    return reply(start_response, status, obj)


def main(argv=None):
    import argparse
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server

    class Threaded(ThreadingMixIn, WSGIServer):
        daemon_threads = True

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=8090)
    a = ap.parse_args(argv)
    with make_server("127.0.0.1", a.port, app, server_class=Threaded) as srv:
        print(f"insight tool service on http://127.0.0.1:{a.port}", flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
