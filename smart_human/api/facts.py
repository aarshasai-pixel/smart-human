"""Facts API (service 1 of 2): collect a batch of users' raw data and turn it into facts; each user's facts, once
complete, are handed to the profile API (service 2, api/profile.py) through Cloud Tasks.

  POST /v1/facts
       {"user_ids": ["..."] (or "user_id"), "as_of"?: "YYYY-MM-DD" (default today, IST), "batch_id"?: "...",
        "llm"?: true, "max_usd"?: 5, "received"?: "YYYY-MM-DD",
        "emails"?: "gs://bucket/prefix/{user_id}/", "unlocked"?: "gs://...{user_id}/",
        "sms_start"?: "YYYY-MM-DD HH:MM:SS", "sms_end"?: "...",
        "sms_table"?: "project.dataset.table", "emails_table"?: "project.dataset.table", "attachments"?: "gs://...{user_id}/",
        "api_table"?: "project.dataset.table"}   (sources for this request instead of the config's; see sources/raw_pull.py)
       -> 202 {"batch_id", "status": "queued", "status_url"}     (the same batch_id again -> 200 with its record)
  GET  /v1/facts/<batch_id>   the request's status and progress per stage (from batch_runs), and how many users'
                              facts have been handed to the profile API (facts_ready)
  GET  /healthz

Facts take minutes per user (template learning with the LLM is about 25 minutes), longer than a request or a Cloud
Tasks call may last. So the API only records the request (Firestore collection config.FACTS_REQUESTS_COLLECTION, one document per
batch_id, status queued -> running -> done | failed) and answers at once. Worker threads in this service
(config [facts] slots per process) claim queued requests in a Firestore transaction and run the facts job
(jobs/facts_job.py) for each in its own process: raw data is collected (SMS from BigQuery, GoodScore app APIs, the
email export), every node reads and writes BigQuery, and each user's facts go to the profile API as a Cloud Tasks
task (storage/tasks.py).
A worker refreshes its claim every minute. If the pod dies, the claim goes stale after config.FACTS_STALE_S seconds
and another worker takes the request over; the facts job resumes where it stopped. A job that fails is queued again,
up to config.FACTS_ATTEMPTS attempts.

Who may call: Cloud Run IAM (roles/run.invoker on the service) checks the caller before a request reaches it.
Run: python -m smart_human.api.serve with APP_SERVICE=facts                (the image's command)
     python -m smart_human.api.facts --port 8080                         (local)
"""
import json
import os
import re
import socket
import threading
import time
import traceback
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from smart_human.config import (FACTS_ATTEMPTS, FACTS_MAX_USERS, FACTS_POLL_S, FACTS_REQUESTS_COLLECTION, FACTS_STALE_S,
                                 settings)
from smart_human.jobs.facts_job import FactsRequest, run_request
from smart_human.pipeline import runner
from smart_human.pipeline.registry import FACT_STAGES, FACTS_LAST
from smart_human.storage.store import open_store, retry

IST = timezone(timedelta(hours=5, minutes=30))
UID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
BATCH = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TABLE = re.compile(r"^[A-Za-z0-9-]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$")
TS = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def iso(t=None):
    return datetime.fromtimestamp(t or time.time(), timezone.utc).isoformat()


# ---------------------------------------------------------------- request records
class FirestoreRuns:
    def __init__(self, collection, stale, project=None):
        from google.cloud import firestore
        self.fs = firestore
        self.db = firestore.Client(project=project or None)
        self.col = self.db.collection(collection)
        self.stale = stale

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
                  if now - (s.to_dict().get("heartbeat") or 0) > self.stale]
        cands.sort(key=lambda s: s.to_dict().get("created_at") or "")
        for snap in cands:
            @self.fs.transactional
            def take(tx, ref):
                cur = ref.get(transaction=tx).to_dict()
                if not (cur["status"] == "queued" or (cur["status"] == "running" and time.time() - (cur.get("heartbeat") or 0) > self.stale)):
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

    def __init__(self, path, stale):
        self.path, self.lock, self.stale = path, threading.Lock(), stale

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
                if cur["status"] == "queued" or (cur["status"] == "running" and now - (cur.get("heartbeat") or 0) > self.stale):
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
            s = settings()
            spec = s.facts_runs_store
            _deps["runs"] = (LocalRuns(spec[len("file:"):], FACTS_STALE_S) if spec.startswith("file:")
                             else FirestoreRuns(FACTS_REQUESTS_COLLECTION, FACTS_STALE_S, s.project))
            _deps["store"] = open_store(s)
        return _deps


# ---------------------------------------------------------------- the worker
def request_of(doc):
    """The facts job's request for a recorded API request."""
    return FactsRequest(batch_id=doc["batch_id"], users=doc["user_ids"], as_of=doc["as_of"], received=doc.get("received"),
                        llm=doc.get("llm", True), max_usd=float(doc.get("max_usd", 5)), collect=True,
                        emails=doc.get("emails") or "", unlocked=doc.get("unlocked") or "",
                        sms_start=doc.get("sms_start"), sms_end=doc.get("sms_end"), sms_table=doc.get("sms_table"),
                        emails_table=doc.get("emails_table"), attachments=doc.get("attachments") or "", api_table=doc.get("api_table"))


def execute(doc, owner):
    """Runs the facts job for one request in its own process, refreshing the claim; returns the fields to finish the
    record with (None when another worker took the request over)."""
    s = settings()
    b = doc["batch_id"]
    folder = os.path.join(s.work, "facts-requests", b)
    os.makedirs(folder, exist_ok=True)
    log = os.path.join(folder, f"attempt_{doc.get('attempts', 1)}.log")
    lost = []

    def heartbeat():
        if not deps()["runs"].heartbeat(b, owner):
            lost.append(True)  # another worker took the request over (our claim went stale): stop
            return False
        return True
    code, _ = runner.run_isolated(run_request, (s.as_dict(), asdict(request_of(doc))), log,
                                  tick=heartbeat, tick_every=min(60, max(5, FACTS_STALE_S // 10)))
    lines = [l for l in open(log, errors="replace").read().splitlines() if l.strip()]
    summary = None
    for l in reversed(lines):
        if l.startswith("{") and '"batch_id"' in l:
            summary = l
            break
    if lost:
        return None
    if code == 0:
        return dict(status="done", finished_at=iso(), heartbeat=time.time(), summary=summary, error=None)
    tail = "\n".join(lines[-5:])[-1500:]
    if (doc.get("attempts") or 1) >= FACTS_ATTEMPTS:
        return dict(status="failed", finished_at=iso(), heartbeat=time.time(), summary=summary, error=tail)
    return dict(status="queued", owner=None, error=tail)  # try again; the job resumes where it stopped


def worker(slot):
    owner = f"{socket.gethostname()}:{os.getpid()}:{slot}"
    poll = FACTS_POLL_S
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
        s = settings()
        if not _started:
            for i in range(s.facts_slots):
                threading.Thread(target=worker, args=(i,), daemon=True).start()
            _started.append(True)


# ---------------------------------------------------------------- HTTP
def reply(start_response, status, obj):
    body = json.dumps(obj, default=str).encode()
    start_response(status, [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
    return [body]


def parse(body):
    """The request record from a POST body; raises ValueError on a bad body."""
    max_users = FACTS_MAX_USERS
    uids = body.get("user_ids") or ([body["user_id"]] if body.get("user_id") else [])
    if not isinstance(uids, list) or not uids or len(uids) > max_users or not all(isinstance(u, str) and UID.match(u) for u in uids):
        raise ValueError(f"user_ids: 1 to {max_users} ids of letters, digits, _ or -")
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
    for k in ("sms_table", "emails_table", "api_table"):   # table names go into the SQL text: only project.dataset.table
        if body.get(k) is not None:
            if not TABLE.match(str(body[k])):
                raise ValueError(f"{k}: project.dataset.table (letters, digits, _ and -)")
            doc[k] = body[k]
    if body.get("attachments") is not None:
        if not (isinstance(body["attachments"], str) and body["attachments"].startswith("gs://")):
            raise ValueError("attachments: a gs:// prefix (may contain {user_id})")
        doc["attachments"] = body["attachments"]
    for k in ("emails", "unlocked"):
        v = body.get(k, getattr(settings(), k) or None)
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
    ap.add_argument("--port", type=int, default=settings().port)
    a = ap.parse_args()
    start_workers()
    print(f"facts service on :{a.port}", flush=True)
    make_server("", a.port, app, server_class=Threaded).serve_forever()
