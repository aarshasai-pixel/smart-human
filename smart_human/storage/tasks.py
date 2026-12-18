"""Hands a user from the facts job to the profile service.

The task body (JSON, POST to the profile service's /v1/profile):
  {"user_id", "batch_id", "as_of", "source": "smart_human", "contract": "smart-human-facts-v1",
   "manifest_sha": hash over the facts files, "files": {logical path: sha256}}
The profile service reads those files from BigQuery, checks each sha256, and builds the profile.

  tasks      Cloud Tasks (production), from the config file's [profile_queue]: queue
             (projects/<p>/locations/<l>/queues/<q>), profile_url (the profile service's https URL ending in
             /v1/profile), service_account (whose OIDC token the queue attaches; its audience is the service URL).
             The queue waits config.TASK_DELAY_S seconds before the first call.
             The task is named from the batch, user and manifest, so queuing it twice (a rerun) is a no-op.
  <url>      an http(s):// URL: calls the service directly and waits (local runs and tests).
  none       queues nothing (build profiles later, e.g. with python -m smart_human.tools.run_local).
"""
import hashlib
import json
import re
import time
import urllib.request

from smart_human.config import ConfigError
from smart_human.storage.store import retry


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
    def __init__(self, queue, url, sa, audience=None, delay=0.0):
        from google.cloud import tasks_v2
        self.queue, self.url, self.sa = queue, url, sa
        missing = [k for k, v in (("profile_queue.queue", self.queue), ("profile_queue.profile_url", self.url),
                                               ("profile_queue.service_account", self.sa)) if not v]
        if missing:
            raise ConfigError("enqueue=tasks needs " + ", ".join(missing) + " (or, locally, local.handoff = none / an http(s):// URL)")
        self.audience = audience or self.url
        self.delay = float(delay or 0)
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


def enqueuer(s):
    """The hand-off the settings name (s.enqueue): tasks, an http(s):// URL, or none."""
    from smart_human.config import TASK_DELAY_S
    spec = s.enqueue
    if spec == "tasks":
        return CloudTasks(s.tasks_queue, s.profile_url, s.tasks_sa, s.profile_audience, TASK_DELAY_S)
    if spec.startswith(("http://", "https://")):
        return HttpTasks(spec)
    if spec == "none":
        return NoTasks()
    raise ConfigError(f"unknown local.handoff {spec!r}: tasks, an http(s):// URL of the profile service, or none")
