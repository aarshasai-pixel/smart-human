"""Facts API (function 1 of 2): collect a batch of users' raw data and turn it into facts; each user's facts, once
complete, are handed to the profile API (function 2, profile_api.py) through Cloud Tasks.

  POST /v1/facts
       {"user_ids": ["..."] (or "user_id"), "as_of"?: "YYYY-MM-DD" (default today, IST), "batch_id"?: "...",
        "llm"?: true, "max_usd"?: 5, "received"?: "YYYY-MM-DD",
        "emails"?: "gs://bucket/prefix/{user_id}/", "unlocked"?: "gs://...{user_id}/",
        "sms_start"?: "YYYY-MM-DD HH:MM:SS", "sms_end"?: "..."}
       -> 202 {"batch_id", "status": "queued", "status_url"}     (the same batch_id again -> 200 with its record)
  GET  /v1/facts/<batch_id>   the request's status and progress per stage (from batch_runs), and how many users'
                              facts have been handed to the profile API (facts_ready)
  GET  /healthz

Facts take minutes per user (template learning with the LLM is about 25 minutes), longer than a request or a Cloud
Tasks call may last. So the API only records the request (Firestore collection SH_FACTS_RUNS, default
smartHumanFactsRuns, one document per batch_id, status queued -> running -> done | failed) and answers at once. Worker
threads in this service (SH_FACTS_SLOTS per process, default 1) claim queued requests in a Firestore transaction and
run the facts job (run_facts.py --collect) for each: raw data is collected (SMS from BigQuery, GoodScore app APIs, the
email export), every node reads and writes BigQuery, and each user's facts go to the profile API as a Cloud Tasks
task (SH_ENQUEUE=tasks, SH_TASKS_QUEUE, SH_PROFILE_URL, SH_TASKS_SA; see tasks.py).
A worker refreshes its claim every minute. If the pod dies, the claim goes stale after SH_FACTS_STALE seconds (600)
and another worker takes the request over; the facts job resumes where it stopped. A job that exits non-zero is
queued again, up to SH_FACTS_ATTEMPTS (3) attempts.

Auth (auth.py): an OIDC token for SH_FACTS_AUDIENCE from one of SH_FACTS_CALLERS; SH_AUTH=none turns it off.
Run: gunicorn --chdir batch -b :8080 -w 1 --threads 4 facts_api:app     or     python3 batch/facts_api.py --port 8080
The facts job's own settings come from the environment: SH_BACKEND, SH_BLOBS, SH_WORK, SH_PARALLEL, SH_GROUP, ...
"""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth  # noqa: E402
from stages import FACT_STAGES, FACTS_LAST  # noqa: E402
from store import BigQueryStore, SqliteStore, retry  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
IST = timezone(timedelta(hours=5, minutes=30))
UID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
BATCH = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TS = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
STALE = int(os.environ.get("SH_FACTS_STALE", "600"))
ATTEMPTS = int(os.environ.get("SH_FACTS_ATTEMPTS", "3"))
MAX_USERS = int(os.environ.get("SH_FACTS_MAX_USERS", "1000"))


def iso(t=None):
    return datetime.fromtimestamp(t or time.time(), timezone.utc).isoformat()


# ---------------------------------------------------------------- request records
class FirestoreRuns:
    def __init__(self):
        from google.cloud import firestore
        self.fs = firestore
        self.db = firestore.Client()
        self.col = self.db.collection(os.environ.get("SH_FACTS_RUNS", "smartHumanFactsRuns"))

    def create(self, doc):
        from google.api_core import exceptions as X
        try:
            retry(lambda: self.col.document(doc["batch_id"]).create(doc), "firestore create")
            return True
        except X.AlreadyExists:
            return False

    def get(self, batch_id):
        snap = retry(lambda: self.col.document(batch_id).get(), "firestore get")
        return snap.to_dict() if snap.exists else None

    def claim(self, owner):
        from google.cloud.firestore_v1.base_query import FieldFilter
        now = time.time()
        cands = [s for s in self.col.where(filter=FieldFilter("status", "==", "queued")).limit(50).stream()]
        cands += [s for s in self.col.where(filter=FieldFilter("status", "==", "running")).limit(50).stream()
                  if now - (s.to_dict().get("heartbeat") or 0) > STALE]
        cands.sort(key=lambda s: s.to_dict().get("created_at") or "")
        for snap in cands:
            @self.fs.transactional
            def take(tx, ref):
                cur = ref.get(transaction=tx).to_dict()
                if not (cur["status"] == "queued" or (cur["status"] == "running" and time.time() - (cur.get("heartbeat") or 0) > STALE)):
                    return None
                upd = dict(status="running", owner=owner, heartbeat=time.time(), attempts=(cur.get("attempts") or 0) + 1,
                           started_at=cur.get("started_at") or iso())
                tx.update(ref, upd)
                return dict(cur, **upd)
            got = take(self.db.transaction(), snap.reference)
            if got:
                return got
        return None

    def _if_owner(self, batch_id, owner, upd):
        @self.fs.transactional
        def go(tx, ref):
            cur = ref.get(transaction=tx).to_dict() or {}
            if cur.get("owner") != owner or cur.get("status") != "running":
                return False
            tx.update(ref, upd)
            return True
        return retry(lambda: go(self.db.transaction(), self.col.document(batch_id)), "firestore update")

    def heartbeat(self, batch_id, owner):
        return self._if_owner(batch_id, owner, dict(heartbeat=time.time()))

    def finish(self, batch_id, owner, upd):
        return self._if_owner(batch_id, owner, upd)


class LocalRuns:
    """The same, in one JSON file, for local runs (one process)."""

    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()

    def _all(self):
        return json.load(open(self.path)) if os.path.exists(self.path) else {}

    def _save(self, d):
        json.dump(d, open(self.path + ".tmp", "w"), indent=1)
        os.replace(self.path + ".tmp", self.path)

    def create(self, doc):
        with self.lock:
            d = self._all()
            if doc["batch_id"] in d:
                return False
            d[doc["batch_id"]] = doc
            self._save(d)
            return True

    def get(self, batch_id):
        with self.lock:
            return self._all().get(batch_id)

    def claim(self, owner):
        with self.lock:
            d = self._all()
            now = time.time()
            for k, cur in sorted(d.items(), key=lambda kv: kv[1].get("created_at") or ""):
                if cur["status"] == "queued" or (cur["status"] == "running" and now - (cur.get("heartbeat") or 0) > STALE):
                    cur.update(status="running", owner=owner, heartbeat=now, attempts=(cur.get("attempts") or 0) + 1,
                               started_at=cur.get("started_at") or iso())
                    self._save(d)
                    return dict(cur)
            return None

    def _if_owner(self, batch_id, owner, upd):
        with self.lock:
            d = self._all()
            cur = d.get(batch_id) or {}
            if cur.get("owner") != owner or cur.get("status") != "running":
                return False
            cur.update(upd)
            self._save(d)
            return True

    def heartbeat(self, batch_id, owner):
        return self._if_owner(batch_id, owner, dict(heartbeat=time.time()))

    def finish(self, batch_id, owner, upd):
        return self._if_owner(batch_id, owner, upd)


_lock = threading.Lock()
_deps = {}


def deps():
    with _lock:
        if not _deps:
            spec = os.environ.get("SH_FACTS_RUNS_STORE", "firestore")
            _deps["runs"] = LocalRuns(spec[len("file:"):]) if spec.startswith("file:") else FirestoreRuns()
            bq = os.environ.get("SH_BACKEND", "bq") == "bq"
            _deps["store"] = BigQueryStore() if bq else SqliteStore(os.environ.get("SH_SQLITE", "smart_human.db"))
        return _deps


# ---------------------------------------------------------------- the worker
def execute(doc, owner):
    """Runs the facts job for one request, refreshing the claim; returns the fields to finish the record with."""
    b = doc["batch_id"]
    folder = os.path.join(os.environ.get("SH_WORK") or "/tmp", "facts-requests", b)
    os.makedirs(folder, exist_ok=True)
    users_file = os.path.join(folder, "users.txt")
    with open(users_file, "w") as fh:
        fh.write("\n".join(doc["user_ids"]) + "\n")
    argv = [sys.executable, os.path.join(HERE, "run_facts.py"), "--batch-id", b, "--users-file", users_file,
            "--as-of", doc["as_of"], "--collect", "--max-usd", str(doc.get("max_usd", 5))]
    for k, flag in (("received", "--received"), ("emails", "--emails"), ("unlocked", "--unlocked"),
                    ("sms_start", "--sms-start"), ("sms_end", "--sms-end")):
        if doc.get(k):
            argv += [flag, doc[k]]
    if doc.get("llm", True):
        argv.append("--llm")
    if os.environ.get("SH_BACKEND", "bq") == "sqlite":
        argv += ["--sqlite", os.environ.get("SH_SQLITE", "smart_human.db")]
    log = os.path.join(folder, f"attempt_{doc.get('attempts', 1)}.log")
    with open(log, "w") as out:
        p = subprocess.Popen(argv, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        lost = False
        while p.poll() is None:
            time.sleep(min(60, max(5, STALE // 10)))
            try:
                if p.poll() is None and not deps()["runs"].heartbeat(b, owner):
                    lost = True  # another worker took the request over (our claim went stale): stop
                    os.killpg(p.pid, 9)
            except Exception:  # noqa: BLE001  (a missed heartbeat is not fatal; the next one may succeed)
                traceback.print_exc()
    lines = [l for l in open(log, errors="replace").read().splitlines() if l.strip()]
    summary = None
    for l in reversed(lines):
        if l.startswith("{") and '"batch_id"' in l:
            summary = l
            break
    if lost:
        return None
    if p.returncode == 0:
        return dict(status="done", finished_at=iso(), heartbeat=time.time(), summary=summary, error=None)
    tail = "\n".join(lines[-5:])[-1500:]
    if (doc.get("attempts") or 1) >= ATTEMPTS:
        return dict(status="failed", finished_at=iso(), heartbeat=time.time(), summary=summary, error=tail)
    return dict(status="queued", owner=None, error=tail)  # try again; the job resumes where it stopped


def worker(slot):
    owner = f"{socket.gethostname()}:{os.getpid()}:{slot}"
    poll = int(os.environ.get("SH_FACTS_POLL", "10"))
    while True:
        try:
            doc = deps()["runs"].claim(owner)
            if not doc:
                time.sleep(poll)
                continue
            print(f"facts    start {doc['batch_id']} ({len(doc['user_ids'])} users, attempt {doc['attempts']})", flush=True)
            upd = execute(doc, owner)
            if upd is not None:
                deps()["runs"].finish(doc["batch_id"], owner, upd)
            print(f"facts    {doc['batch_id']}: {(upd or {}).get('status', 'taken over by another worker')}", flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            time.sleep(30)


_started = []


def start_workers():
    with _lock:
        if not _started and os.environ.get("SH_FACTS_WORKERS", "on") != "off":
            for i in range(int(os.environ.get("SH_FACTS_SLOTS", "1"))):
                threading.Thread(target=worker, args=(i,), daemon=True).start()
            _started.append(True)


# ---------------------------------------------------------------- HTTP
def reply(start_response, status, obj):
    body = json.dumps(obj, default=str).encode()
    start_response(status, [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
    return [body]


def parse(body):
    """The request record from a POST body; raises ValueError on a bad body."""
    uids = body.get("user_ids") or ([body["user_id"]] if body.get("user_id") else [])
    if not isinstance(uids, list) or not uids or len(uids) > MAX_USERS or not all(isinstance(u, str) and UID.match(u) for u in uids):
        raise ValueError(f"user_ids: 1 to {MAX_USERS} ids of letters, digits, _ or -")
    as_of = body.get("as_of") or datetime.now(IST).strftime("%Y-%m-%d")
    if not DAY.match(str(as_of)):
        raise ValueError("as_of: YYYY-MM-DD")
    b = body.get("batch_id") or f"{as_of}-{uuid.uuid4().hex[:8]}"
    if not BATCH.match(str(b)):
        raise ValueError("batch_id: up to 100 letters, digits, _ . or -")
    doc = dict(batch_id=b, user_ids=list(dict.fromkeys(uids)), as_of=as_of, llm=bool(body.get("llm", True)),
               max_usd=float(body.get("max_usd", 5)), status="queued", attempts=0, created_at=iso(), heartbeat=0)
    if not 0 < doc["max_usd"] <= 50:
        raise ValueError("max_usd: more than 0, at most 50")
    for k, pat in (("received", DAY), ("sms_start", TS), ("sms_end", TS)):
        if body.get(k) is not None:
            if not pat.match(str(body[k])):
                raise ValueError(f"{k}: bad format")
            doc[k] = body[k]
    for k in ("emails", "unlocked"):
        v = body.get(k, os.environ.get("SH_" + k.upper()) or None)
        if v is not None:
            if not (isinstance(v, str) and v.startswith("gs://")):
                raise ValueError(f"{k}: a gs:// prefix (may contain {{user_id}})")
            doc[k] = v
    return doc


def progress(batch_id, user_ids):
    """Per stage: users ok / failed / skipped; the users that failed and where; how many were handed to profiles."""
    st = deps()["store"]
    latest = st.latest_status(batch_id)
    stages = []
    for s in FACT_STAGES:
        c = {}
        for u in user_ids:
            v = latest.get((u, s))
            if v:
                c[v] = c.get(v, 0) + 1
        stages.append(dict(stage=s, **c))
    failed = {u: s for s in FACT_STAGES for u in user_ids if latest.get((u, s)) == "failed"}
    return dict(stages=stages, failed_users=dict(list(failed.items())[:200]), failed_count=len(failed),
                facts_complete=sum(1 for u in user_ids if latest.get((u, FACTS_LAST)) == "ok"),
                handed_to_profile=len(st.facts_users(batch_id) & set(user_ids)))


def app(environ, start_response):
    start_workers()
    path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD", "")
    if path == "/healthz":
        return reply(start_response, "200 OK", dict(ok=True))
    denied = auth.check(environ, os.environ.get("SH_FACTS_AUDIENCE"), os.environ.get("SH_FACTS_CALLERS"))
    if denied and path.startswith("/v1/facts"):
        return reply(start_response, denied[0], dict(error=denied[1]))
    try:
        if path == "/v1/facts" and method == "POST":
            try:
                n = int(environ.get("CONTENT_LENGTH") or 0)
                doc = parse(json.loads(environ["wsgi.input"].read(n) or b"{}"))
            except (ValueError, KeyError, TypeError) as e:
                return reply(start_response, "400 Bad Request", dict(error=str(e)[:300]))
            runs = deps()["runs"]
            if runs.create(doc):
                return reply(start_response, "202 Accepted", dict(batch_id=doc["batch_id"], status="queued",
                                                                   status_url=f"/v1/facts/{doc['batch_id']}"))
            cur = runs.get(doc["batch_id"])
            if sorted(cur["user_ids"]) != sorted(doc["user_ids"]):
                return reply(start_response, "409 Conflict", dict(error="batch_id already used for other users"))
            return reply(start_response, "200 OK", dict(batch_id=cur["batch_id"], status=cur["status"],
                                                        status_url=f"/v1/facts/{cur['batch_id']}"))
        if path.startswith("/v1/facts/") and method == "GET":
            b = path[len("/v1/facts/"):]
            cur = deps()["runs"].get(b) if BATCH.match(b) else None
            if not cur:
                return reply(start_response, "404 Not Found", dict(error="no such batch"))
            out = {k: v for k, v in cur.items() if k not in ("heartbeat",)}
            out["users"] = len(cur["user_ids"])
            out.pop("user_ids")
            if cur.get("summary"):
                out["summary"] = json.loads(cur["summary"])
            out["progress"] = progress(b, cur["user_ids"])
            return reply(start_response, "200 OK", out)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return reply(start_response, "503 Service Unavailable", dict(error=f"{type(e).__name__}: {e}"[:300]))
    return reply(start_response, "404 Not Found", dict(error="POST /v1/facts, GET /v1/facts/<batch_id>"))


if __name__ == "__main__":
    import argparse
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server

    class Threaded(ThreadingMixIn, WSGIServer):
        daemon_threads = True
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    a = ap.parse_args()
    start_workers()
    print(f"facts service on :{a.port}", flush=True)
    make_server("", a.port, app, server_class=Threaded).serve_forever()
