"""Blob stores for runs, shared libraries and memory: a local folder or a GCS prefix, behind one small interface.

    store = open_store(".local/agent/runs")        # or "gs://bucket/prefix"
    store.put_json("13WF/R1/run.json", {...}); store.get_json(...); store.append_jsonl(...); store.list("13WF/")

Layout (00_SYSTEM §8):
  runs:   <user>/<run_id>/{run.json, prep_report.json, current_state.json, area_map.json, findings.jsonl, coverage.jsonl,
          verification.jsonl, review.jsonl, send_plan.json, outbox.jsonl, trace.jsonl, counts/, calc/, profile_snapshot.json}
  shared: refs/, ref_cache/, page_cache/, lookup_log.jsonl, howto_proposals.jsonl, verify_cache/
  memory: <user>/{answers,messages_sent,open_questions,follow_ups,feedback}.jsonl
No personal data in git or logs (P13): stores live outside the repo (config [agent]).
"""
import json
import os
import threading
import uuid


class Store:
    def get_text(self, key):
        raise NotImplementedError

    def put_text(self, key, text):
        raise NotImplementedError

    def exists(self, key):
        raise NotImplementedError

    def list(self, prefix):
        raise NotImplementedError

    def get_bytes(self, key):
        raise NotImplementedError

    def put_bytes(self, key, data):
        raise NotImplementedError

    def delete(self, key):
        raise NotImplementedError

    def append_text(self, key, text):
        cur = self.get_text(key) if self.exists(key) else ""
        self.put_text(key, cur + text)

    # json helpers
    def get_json(self, key, default=None):
        return json.loads(self.get_text(key)) if self.exists(key) else default

    def put_json(self, key, obj):
        self.put_text(key, json.dumps(obj, indent=1, ensure_ascii=False, default=str))

    def append_jsonl(self, key, obj):
        self.append_text(key, json.dumps(obj, ensure_ascii=False, default=str) + "\n")

    def read_jsonl(self, key):
        if not self.exists(key):
            return []
        return [json.loads(l) for l in self.get_text(key).splitlines() if l.strip()]

    def write_jsonl(self, key, rows):
        self.put_text(key, "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows))


class LocalStore(Store):
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self._lock = threading.Lock()

    def path(self, key):
        p = os.path.abspath(os.path.join(self.root, key))
        if not p.startswith(self.root):
            raise ValueError(f"key outside the store: {key}")
        return p

    def get_text(self, key):
        with open(self.path(key), encoding="utf-8") as fh:
            return fh.read()

    def put_text(self, key, text):
        p = self.path(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f"{p}.{uuid.uuid4().hex[:8]}.tmp"  # unique: two threads may write one key at once
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, p)

    def append_text(self, key, text):
        p = self.path(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with self._lock, open(p, "a", encoding="utf-8") as fh:
            fh.write(text)

    def exists(self, key):
        return os.path.exists(self.path(key))

    def get_bytes(self, key):
        with open(self.path(key), "rb") as fh:
            return fh.read()

    def put_bytes(self, key, data):
        p = self.path(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f"{p}.{uuid.uuid4().hex[:8]}.tmp"  # unique: two threads may write one key at once
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, p)

    def delete(self, key):
        try:
            os.remove(self.path(key))
        except FileNotFoundError:
            pass

    def list(self, prefix):
        base = self.path(prefix)
        if not os.path.isdir(base):
            return []
        out = []
        for d, _, files in os.walk(base):
            for f in files:
                if not f.endswith(".tmp"):
                    out.append(os.path.relpath(os.path.join(d, f), self.root))
        return sorted(out)

    def local_dir(self, key):
        """A real folder for this key (for files that need a path, like the T1 SQLite index)."""
        p = self.path(key)
        os.makedirs(p, exist_ok=True)
        return p


class GcsStore(Store):
    """gs://bucket/prefix. Appends rewrite the object, so they are safe for one writer only: the CLI run holds the user lock
    (A9); the HTTP service, where calls run in parallel, writes one object per row instead (RunContext.sharded)."""

    def __init__(self, uri):
        from google.cloud import storage  # imported here: local runs and tests do not need it
        bucket, _, prefix = uri[len("gs://"):].partition("/")
        self.bucket = storage.Client().bucket(bucket)
        self.prefix = prefix.strip("/")
        self._lock = threading.Lock()

    def _name(self, key):
        return f"{self.prefix}/{key}" if self.prefix else key

    def get_text(self, key):
        return self.bucket.blob(self._name(key)).download_as_text()

    def put_text(self, key, text):
        self.bucket.blob(self._name(key)).upload_from_string(text, content_type="text/plain; charset=utf-8")

    def append_text(self, key, text):
        with self._lock:
            super().append_text(key, text)

    def exists(self, key):
        return self.bucket.blob(self._name(key)).exists()

    def get_json(self, key, default=None):
        from google.api_core.exceptions import NotFound
        try:
            return json.loads(self.get_text(key))
        except NotFound:
            return default

    def read_jsonl(self, key):
        from google.api_core.exceptions import NotFound
        try:
            text = self.get_text(key)
        except NotFound:
            return []
        return [json.loads(l) for l in text.splitlines() if l.strip()]

    def get_bytes(self, key):
        return self.bucket.blob(self._name(key)).download_as_bytes()

    def put_bytes(self, key, data):
        self.bucket.blob(self._name(key)).upload_from_string(data, content_type="application/octet-stream")

    def delete(self, key):
        from google.api_core.exceptions import NotFound
        try:
            self.bucket.blob(self._name(key)).delete()
        except NotFound:
            pass

    def list(self, prefix):
        n = len(self.prefix) + 1 if self.prefix else 0
        return sorted(b.name[n:] for b in self.bucket.list_blobs(prefix=self._name(prefix)))

    def local_dir(self, key):
        raise NotImplementedError("use a local work folder for files that need a path")


def open_store(uri):
    return GcsStore(uri) if str(uri).startswith("gs://") else LocalStore(uri)
