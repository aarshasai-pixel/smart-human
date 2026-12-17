"""Profile service: the HTTP endpoint Cloud Tasks calls once a user's facts are in BigQuery (see tasks.py).

  POST /v1/profile   body: {"user_id", "batch_id", "as_of", "manifest_sha"?, "files"?: {path: sha256}, "source"?, "contract"?}
  GET  /healthz

Answers (Cloud Tasks retries every answer that is not 2xx):
  200 {"status": "ok" | "already_done" | "superseded" | "failed", ...}   final; 'failed' is recorded in batch_runs
  400 the body is not a valid task (retrying cannot help; give the queue a max-attempts limit)
  401 / 403 missing or wrong OIDC token
  503 a transient BigQuery / GCS / Firestore error: try again
Auth (auth.py; SH_AUTH, default oidc): the request must carry the OIDC token the queue attaches, issued for
SH_PROFILE_AUDIENCE to the service account SH_TASKS_SA. SH_AUTH=none turns the check off (local runs, or Cloud Run IAM).

Run: gunicorn --chdir batch -b :8080 -w 2 --threads 2 --timeout 1800 profile_api:app      (the image's default)
     python3 batch/profile_api.py --port 8080                                              (local)
Settings: SH_BACKEND (bq), SH_BLOBS (gs://bucket/prefix), SH_PROFILES (firestore), SH_WORK (scratch), SH_PROFILE_TIMEOUT
(seconds per script, 1800), and the BigQuery / Firestore settings in store.py and sinks.py.
"""
import json
import os
import sys
import threading
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth  # noqa: E402
from build_profile import build, make_blobs  # noqa: E402
from sinks import profile_sink  # noqa: E402
from stages import FACTS_CONTRACT  # noqa: E402
from store import BigQueryStore, SqliteStore, transient  # noqa: E402

_lock = threading.Lock()
_deps = {}


def deps():
    """Clients are made once per process, on first use."""
    with _lock:
        if not _deps:
            backend = os.environ.get("SH_BACKEND", "bq")
            _deps["store"] = BigQueryStore() if backend == "bq" else SqliteStore(os.environ.get("SH_SQLITE", "smart_human.db"))
            _deps["blobs"] = make_blobs(os.environ.get("SH_BLOBS", ""))
            _deps["sink"] = profile_sink(os.environ.get("SH_PROFILES", "firestore"))
        return _deps


def check_auth(environ):
    return auth.check(environ, os.environ.get("SH_PROFILE_AUDIENCE") or os.environ.get("SH_PROFILE_URL"), os.environ.get("SH_TASKS_SA"))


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
        out = build(d["store"], d["blobs"], d["sink"], batch, uid, as_of, files=files, msha=body.get("manifest_sha"),
                    work=os.environ.get("SH_WORK"), timeout=int(os.environ.get("SH_PROFILE_TIMEOUT", "1800")))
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
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    a = ap.parse_args()
    print(f"profile service on :{a.port}", flush=True)
    make_server("", a.port, app, server_class=Threaded).serve_forever()
