"""Enqueue the investigator Cloud Task (option A). Local tests put a list on cfg.extra['tasks'].

When tasks_queue is set, the task is a Cloud Task signed with an OIDC token (same pattern as
smart_human/storage/tasks.py). The task name is a hash of context_id, so a retried
insight_investigate_start does not enqueue the investigator twice. When the queue is empty and
worker_url is http(s), the worker is posted directly.
"""
import hashlib
import json
import urllib.request
from urllib.parse import urlsplit


def task_id(context_id):
    return hashlib.sha1(str(context_id).encode()).hexdigest()


def worker_audience(url):
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def enqueue_investigate(cfg, body):
    url = getattr(cfg, "worker_url", "") or ""
    queue = getattr(cfg, "tasks_queue", "") or ""
    http = url.startswith("http://") or url.startswith("https://")
    if not queue and http:
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5)
        return
    if not queue or not url:
        # local: nothing to enqueue; the test fake queue is used instead
        return
    from google.api_core import exceptions as X
    from google.cloud import tasks_v2
    from google.protobuf import duration_pb2
    sa = getattr(cfg, "tasks_sa", "") or ""
    client = tasks_v2.CloudTasksClient()
    cid = body.get("context_id") or ""
    task = {
        "name": f"{queue}/tasks/{task_id(cid)}",
        "http_request": {"http_method": tasks_v2.HttpMethod.POST, "url": url,
                         "headers": {"Content-Type": "application/json"}, "body": json.dumps(body).encode(),
                         "oidc_token": {"service_account_email": sa, "audience": worker_audience(url)}},
        "dispatch_deadline": duration_pb2.Duration(seconds=1800),
    }
    try:
        client.create_task(parent=queue, task=task)
    except X.AlreadyExists:
        pass


def enqueue_advance(cfg, body, delay_seconds):
    """One delayed Cloud Task per stage, named so a retry does not drop a second stage as AlreadyExists."""
    url = _advance_url(cfg)
    queue = getattr(cfg, "tasks_queue", "") or ""
    http = url.startswith("http://") or url.startswith("https://")
    if not queue and http:
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5)
        return
    if not queue or not url:
        return
    from datetime import datetime, timedelta, timezone
    from google.api_core import exceptions as X
    from google.cloud import tasks_v2
    from google.protobuf import duration_pb2, timestamp_pb2
    sa = getattr(cfg, "tasks_sa", "") or ""
    client = tasks_v2.CloudTasksClient()
    cid = body.get("context_id") or ""
    stage = body.get("stage") or "stage"
    rnd = body.get("round") or "one"
    when = datetime.now(timezone.utc) + timedelta(seconds=int(delay_seconds or 0))
    ts = timestamp_pb2.Timestamp()
    ts.FromDatetime(when)
    task = {
        "name": f"{queue}/tasks/{task_id(cid + '-advance-' + stage + '-' + rnd)}",
        "http_request": {"http_method": tasks_v2.HttpMethod.POST, "url": url,
                         "headers": {"Content-Type": "application/json"}, "body": json.dumps(body).encode(),
                         "oidc_token": {"service_account_email": sa, "audience": worker_audience(url)}},
        "schedule_time": ts,
        "dispatch_deadline": duration_pb2.Duration(seconds=1800),
    }
    try:
        client.create_task(parent=queue, task=task)
    except X.AlreadyExists:
        pass


def _advance_url(cfg):
    url = getattr(cfg, "worker_url", "") or ""
    if url.endswith("/investigate"):
        return url[: -len("/investigate")] + "/advance"
    return (url.rstrip("/") + "/advance") if url else ""
