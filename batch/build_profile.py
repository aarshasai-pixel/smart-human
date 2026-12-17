"""Facts -> profile for one user: the work behind the profile service (profile_api.py), also runnable by hand.

  python3 batch/build_profile.py --batch-id B --user U --as-of YYYY-MM-DD [--profiles firestore|dir:<folder>|none]
         [--backend bq | --backend sqlite --sqlite runs.db] [--blobs gs://bucket/prefix | <dir>] [--force]

1. If the profile sink already holds a profile of this batch built from these facts (same manifest_sha), stop: done.
2. Read only the facts contract's files (stages.FACTS_FILES) for the user from BigQuery into a scratch folder.
3. If the task named the facts (files: {path: sha256}), check each file; a difference means the facts were rebuilt
   after the task was queued, and the newer task will build the profile: stop, superseded.
4. Run n9_build_profile and n9_render, unchanged. Their files are streamed into node_n9_build_profile and
   node_n9_render; status rows go to batch_runs.
5. Save the profile to the sink (Firestore by default) with the facts' manifest_sha.
Returns {status: ok | already_done | superseded | failed, ...}. A transient error from BigQuery, GCS or Firestore is
raised (the service answers 503 and Cloud Tasks tries again); a script that fails is a final answer ('failed').
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nodeio as IO  # noqa: E402
import workspace as W  # noqa: E402
from stages import PROFILE_STAGES, RANK, is_fact, steps  # noqa: E402


def manifest_sha(files):
    """One hash over the facts files (path and sha256 of each), the facts' identity."""
    return hashlib.sha256(json.dumps(sorted(files.items())).encode()).hexdigest()


def build(store, blobs, sink, batch_id, user_id, as_of, files=None, msha=None, work=None, timeout=1800, force=False):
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
        argvs = {s[0]: s[1] for s in steps(user_id, as_of)}
        attempt = uuid.uuid4().hex[:12]
        before = W.snapshot(ws, user_id)
        for stage in PROFILE_STAGES:
            status, secs, last, error = IO.run_script(argvs[stage], ws, timeout, f".{stage}.log")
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


def make_blobs(spec):
    from store import GcsBlobs, LocalBlobs
    if spec.startswith("gs://"):
        b, _, p = spec[len("gs://"):].partition("/")
        return GcsBlobs(b, p or "smart-human")
    return LocalBlobs(spec or tempfile.gettempdir())


if __name__ == "__main__":
    from sinks import profile_sink
    from store import BigQueryStore, SqliteStore
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch-id", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--profiles", default=os.environ.get("SH_PROFILES", "firestore"))
    ap.add_argument("--backend", default=os.environ.get("SH_BACKEND", "bq"), choices=["bq", "sqlite"])
    ap.add_argument("--sqlite", default="smart_human.db")
    ap.add_argument("--blobs", default=os.environ.get("SH_BLOBS", ""))
    ap.add_argument("--work", default=os.environ.get("SH_WORK"))
    ap.add_argument("--force", action="store_true", help="build even if the sink already has this profile")
    a = ap.parse_args()
    st = BigQueryStore() if a.backend == "bq" else SqliteStore(a.sqlite)
    print(json.dumps(build(st, make_blobs(a.blobs), profile_sink(a.profiles), a.batch_id, a.user, a.as_of, work=a.work, force=a.force)))
