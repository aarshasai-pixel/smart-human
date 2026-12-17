"""Hands a user from the facts job to the profile service.

The task body (JSON, POST to the profile service's /v1/profile):
  {"user_id", "batch_id", "as_of", "source": "smart_human", "contract": "smart-human-facts-v1",
   "manifest_sha": hash over the facts files, "files": {logical path: sha256}}
The profile service reads those files from BigQuery, checks each sha256, and builds the profile.

  tasks      Cloud Tasks (production): SH_TASKS_QUEUE = projects/<p>/locations/<l>/queues/<q>,
             SH_PROFILE_URL = the service's https URL ending in /v1/profile,
             SH_TASKS_SA = service account whose OIDC token the queue attaches (the service checks it),
             SH_PROFILE_AUDIENCE = token audience (default: SH_PROFILE_URL),
             SH_TASKS_DELAY = seconds the queue waits before the first call (default 0).
             The task is named from the batch, user and manifest, so queuing it twice (a rerun) is a no-op.
  <url>      an http(s):// URL: calls the service directly and waits (local runs and tests).
  none       queues nothing (build profiles later, e.g. with build_profile.py).
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.request

from store import retry


def task_id(body):
    """Cloud Tasks id: a hash first (spreads names, which keeps the queue fast), then the user for reading."""
    h = hashlib.sha256(f"{body['batch_id']}|{body['user_id']}|{body['manifest_sha']}".encode()).hexdigest()[:24]
    return h + "-" + re.sub(r"[^A-Za-z0-9_-]", "_", body["user_id"])[:100]


class NoTasks:
    def enqueue(self, body):
        pass


class HttpTasks:
    def __init__(self, url):
        self.url = url

    def enqueue(self, body):
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers={"content-type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=1800) as r:
            print(f"profile  {body['user_id']}  {r.status} {r.read().decode()[:200]}", flush=True)


class CloudTasks:
    def __init__(self):
        from google.cloud import tasks_v2
        self.queue = os.environ.get("SH_TASKS_QUEUE", "")
        self.url = os.environ.get("SH_PROFILE_URL", "")
        self.sa = os.environ.get("SH_TASKS_SA", "")
        missing = [k for k, v in (("SH_TASKS_QUEUE", self.queue), ("SH_PROFILE_URL", self.url), ("SH_TASKS_SA", self.sa)) if not v]
        if missing:
            sys.exit("--enqueue tasks needs " + ", ".join(missing) + " (or use --enqueue none / an http(s):// URL)")
        self.audience = os.environ.get("SH_PROFILE_AUDIENCE", self.url)
        self.delay = float(os.environ.get("SH_TASKS_DELAY", "0") or 0)
        self.client = tasks_v2.CloudTasksClient()
        self.tasks_v2 = tasks_v2

    def enqueue(self, body):
        from google.api_core import exceptions as X
        from google.protobuf import duration_pb2, timestamp_pb2
        task = {
            "name": f"{self.queue}/tasks/{task_id(body)}",
            "http_request": {"http_method": self.tasks_v2.HttpMethod.POST, "url": self.url,
                             "headers": {"Content-Type": "application/json"}, "body": json.dumps(body).encode(),
                             "oidc_token": {"service_account_email": self.sa, "audience": self.audience}},
            "dispatch_deadline": duration_pb2.Duration(seconds=1800),
        }
        if self.delay > 0:
            at = timestamp_pb2.Timestamp()
            at.FromNanoseconds(time.time_ns() + int(self.delay * 1e9))
            task["schedule_time"] = at

        def go():
            try:
                self.client.create_task(parent=self.queue, task=task)
            except X.AlreadyExists:  # queued before (a rerun of the same facts)
                pass
        retry(go, f"queue profile task {body['user_id']}")


def enqueuer(spec):
    if spec == "tasks":
        return CloudTasks()
    if spec.startswith(("http://", "https://")):
        return HttpTasks(spec)
    if spec == "none":
        return NoTasks()
    sys.exit(f"unknown --enqueue {spec!r}: tasks, an http(s):// URL of the profile service, or none")
