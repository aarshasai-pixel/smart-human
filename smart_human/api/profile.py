"""Profile service: the HTTP endpoint Cloud Tasks calls once a user's facts are in BigQuery (see tasks.py).

  POST /v1/profile   body: {"user_id", "batch_id", "as_of", "manifest_sha"?, "files"?: {path: sha256}, "source"?, "contract"?}
  GET  /healthz

Answers (Cloud Tasks retries every answer that is not 2xx):
  200 {"status": "ok" | "already_done" | "superseded" | "failed", ...}   final; 'failed' is recorded in batch_runs
  400 the body is not a valid task (retrying cannot help; give the queue a max-attempts limit)
  401 / 403 missing or wrong OIDC token
  503 a transient BigQuery / GCS / Firestore error: try again
Auth (auth.py): off on Cloud Run (SH_AUTH=none; Cloud Run IAM lets only the queue's service account call). Otherwise
the request must carry the OIDC token the queue attaches, issued for settings.profile_audience to settings.tasks_sa.

Run: gunicorn -b :8080 -w 2 --threads 2 --timeout 1800 smart_human.api.profile:app      (see docker/serve.sh)
     python -m smart_human.api.profile --port 8080                                       (local)
Settings (config.py): backend, blobs, profiles, profile_collection, work, profile_timeout (seconds per node).
"""
import json
import threading
import traceback

from smart_human.api import auth
from smart_human.config import settings
from smart_human.jobs.profile_job import build
from smart_human.pipeline.registry import FACTS_CONTRACT
from smart_human.storage.sinks import profile_sink
from smart_human.storage.store import open_blobs, open_store, transient

_lock = threading.Lock()
_deps = {}


def deps():
    """Clients are made once per process, on first use."""
    with _lock:
        if not _deps:
            s = settings()
            _deps["store"] = open_store(s)
            _deps["blobs"] = open_blobs(s.blobs)
            _deps["sink"] = profile_sink(s.profiles, s.profile_collection)
        return _deps


def check_auth(environ):
    s = settings()
    return auth.check(environ, s.auth, s.profile_audience, s.tasks_sa)


def reply(start_response, status, obj):
    body = json.dumps(obj).encode()
    start_response(status, [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
    return [body]


def app(environ, start_response):
    path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD", "")
    if path == "/healthz":
        return reply(start_response, "200 OK", dict(ok=True))
    if path != "/v1/profile" or method != "POST":
        return reply(start_response, "404 Not Found", dict(error="POST /v1/profile"))
    denied = check_auth(environ)
    if denied:
        return reply(start_response, denied[0], dict(error=denied[1]))
    try:
        n = int(environ.get("CONTENT_LENGTH") or 0)
        body = json.loads(environ["wsgi.input"].read(n) or b"{}")
        uid, batch, as_of = body["user_id"], body["batch_id"], body["as_of"]
        files = body.get("files")
        if body.get("contract", FACTS_CONTRACT) != FACTS_CONTRACT:
            raise ValueError(f"unknown facts contract {body.get('contract')!r}")
        if not all(isinstance(v, str) and v for v in (uid, batch, as_of)) or (files is not None and not isinstance(files, dict)):
            raise ValueError("user_id, batch_id and as_of must be strings; files an object")
    except Exception as e:  # noqa: BLE001
        return reply(start_response, "400 Bad Request", dict(error=f"bad task body: {e}"[:300]))
    d = deps()
    try:
        s = settings()
        out = build(d["store"], d["blobs"], d["sink"], batch, uid, as_of, files=files, msha=body.get("manifest_sha"),
                    work=s.work, timeout=s.profile_timeout, settings=s)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        if transient(e):
            return reply(start_response, "503 Service Unavailable", dict(error=f"{type(e).__name__}: {e}"[:300], retry=True))
        return reply(start_response, "500 Internal Server Error", dict(error=f"{type(e).__name__}: {e}"[:300]))
    print(json.dumps(out), flush=True)
    return reply(start_response, "200 OK", out)


if __name__ == "__main__":
    import argparse
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server

    class Threaded(ThreadingMixIn, WSGIServer):
        daemon_threads = True
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=settings().port)
    a = ap.parse_args()
    print(f"profile service on :{a.port}", flush=True)
    make_server("", a.port, app, server_class=Threaded).serve_forever()
