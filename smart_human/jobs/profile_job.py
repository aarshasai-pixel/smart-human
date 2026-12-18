"""Facts -> profile for one user: the work behind the profile service (api/profile.py).

    build(store, blobs, sink, batch_id, user_id, as_of, files=..., msha=..., work=..., timeout=1800)

1. If the profile sink already holds a profile of this batch built from these facts (same manifest_sha), stop: done.
2. Read only the facts contract's files (registry.FACTS_FILES) for the user from BigQuery into a scratch folder.
3. If the task named the facts (files: {path: sha256}), check each file; a difference means the facts were rebuilt
   after the task was queued, and the newer task will build the profile: stop, superseded.
4. Run the nodes n9_build_profile and n9_render, each in its own process. Their files are streamed into
   node_n9_build_profile and node_n9_render; status rows go to batch_runs.
5. Save the profile to the sink (Firestore by default) with the facts' manifest_sha.
Returns {status: ok | already_done | superseded | failed, ...}. A transient error from BigQuery, GCS or Firestore is
raised (the service answers 503 and Cloud Tasks tries again); a node that fails is a final answer ('failed').
"""
import hashlib
import json
import os
import shutil
import tempfile
import uuid

from smart_human.pipeline import runner
from smart_human.pipeline.context import NodeContext
from smart_human.pipeline.registry import PROFILE_STAGES, RANK, is_fact
from smart_human.storage import rows as IO
from smart_human.storage import workspace as W


def manifest_sha(files):
    """One hash over the facts files (path and sha256 of each), the facts' identity."""
    return hashlib.sha256(json.dumps(sorted(files.items())).encode()).hexdigest()


def build(store, blobs, sink, batch_id, user_id, as_of, files=None, msha=None, work=None, timeout=1800, force=False,
          settings=None):
    if files and not msha:
        msha = manifest_sha(files)
    if not force and msha and sink.done(user_id, batch_id, msha):
        return dict(status="already_done", user_id=user_id, batch_id=batch_id, manifest_sha=msha)
    if work:
        os.makedirs(work, exist_ok=True)
    base = tempfile.mkdtemp(prefix="profile-", dir=work)  # one folder per request: two deliveries never share one
    try:
        ws = W.new_workspace(base, user_id)
        w = W.FileWriter(ws, user_id, blobs)
        for _, path, _, content, uri in store.iter_latest(batch_id, [user_id], RANK[PROFILE_STAGES[0]], facts_only=True):
            w.add(path, content, uri)
        w.close()
        got = {p: s for p, s in W.snapshot(ws, user_id).items() if is_fact(p)}
        if not got:
            return dict(status="failed", user_id=user_id, batch_id=batch_id, reason="no facts in BigQuery for this batch and user")
        if files is not None and got != files:
            changed = sorted(p for p in set(got) | set(files) if got.get(p) != files.get(p))
            return dict(status="superseded", user_id=user_id, batch_id=batch_id, reason="facts changed after the task was queued",
                        changed=changed[:20])
        msha = msha or manifest_sha(got)
        ctx = NodeContext(user_id=user_id, as_of=as_of, received=as_of)
        attempt = uuid.uuid4().hex[:12]
        before = W.snapshot(ws, user_id)
        for stage in PROFILE_STAGES:
            status, secs, last, error = runner.run_node(stage, ctx, ws, timeout, f".{stage}.log", settings)
            run = dict(batch_id=batch_id, user_id=user_id, stage=stage, status=status, secs=secs, last=(last or "")[:300],
                       error=error[:2000] if error else None, created_at=IO.now())
            if status != "ok":
                store.insert_runs([run])
                return dict(status="failed", user_id=user_id, batch_id=batch_id, stage=stage, reason=(error or last or "")[-500:])
            rows_path = os.path.join(base, f"{stage}.ndjson")
            with open(rows_path, "w", encoding="utf-8") as out:
                before = IO.file_rows(batch_id, stage, user_id, ws, before, out, blobs)
            with open(rows_path, encoding="utf-8") as fh:
                rows = [json.loads(l) for l in fh]
            store.insert_rows(f"node_{stage}", rows, [f"{batch_id}|{user_id}|{stage}|{r['path']}|{r['part_no']}|{attempt}" for r in rows])
            store.insert_runs([run])
        sink.save(user_id, batch_id, as_of, ws, facts_sha=msha)
        return dict(status="ok", user_id=user_id, batch_id=batch_id, manifest_sha=msha, facts_files=len(got))
    finally:
        shutil.rmtree(base, ignore_errors=True)
