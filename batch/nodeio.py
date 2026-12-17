"""Running one node script for one user, and turning the files it wrote into node rows.
Shared by the facts job (run_facts.py) and the profile service (build_profile.py)."""
import json
import os
import signal
import subprocess
import time
from datetime import datetime, timezone

import workspace as W


def now():
    return datetime.now(timezone.utc).isoformat()


def run_script(argv, ws, timeout, log_name):
    """Runs a script in the scratch folder; it and anything it started are killed after timeout seconds.
    Returns (status 'ok' or 'failed', seconds, last output line, error or None)."""
    t0 = time.time()
    timed_out = False
    try:
        p = subprocess.Popen(argv, cwd=ws, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            so, se = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            so, se = p.communicate()
        code = p.returncode
    except Exception as e:  # noqa: BLE001  (could not start the script)
        so, se, code = "", repr(e), -1
    so, se = so or "", se or ""
    lines = [l for l in (so + se).splitlines() if l.strip()]
    secs = round(time.time() - t0, 1)
    with open(os.path.join(ws, log_name), "w") as fh:
        fh.write(so + se)
    if timed_out:
        return "failed", secs, f"timed out after {timeout}s", f"timed out after {timeout}s\n" + "\n".join(lines[-3:])
    if code:
        return "failed", secs, (lines[-1:] or [""])[0], "\n".join(lines[-3:])
    return "ok", secs, (lines[-1:] or [""])[0], None


def file_rows(batch_id, stage, uid, ws, before, out, blobs):
    """Writes a row (one JSON line) for every part of every file the stage added or changed, and one for every file
    it removed. Text goes in the row (a .jsonl file one row per line); other files go to the blob store. Returns the
    {logical path: sha256} of the user's files after the stage."""
    after = W.snapshot(ws, uid)
    for path in sorted(after):
        if before.get(path) == after[path]:
            continue
        full = os.path.join(ws, W.to_rel(uid, path))
        base = dict(batch_id=batch_id, user_id=uid, stage=stage, path=path, deleted=False, sha256=after[path], created_at=now())
        parts = W.text_parts(full, path)
        if parts is None:
            uri = blobs.upload(full, f"{batch_id}/{uid}/{stage}/{path}")
            out.write(json.dumps(dict(base, part_no=0, content=None, blob_uri=uri)) + "\n")
            continue
        for i, c in enumerate(parts):
            out.write(json.dumps(dict(base, part_no=i, content=c, blob_uri=None), ensure_ascii=False) + "\n")
    for path in sorted(set(before) - set(after)):
        out.write(json.dumps(dict(batch_id=batch_id, user_id=uid, stage=stage, path=path, part_no=0, content=None, blob_uri=None,
                                  deleted=True, sha256=None, created_at=now())) + "\n")
    return after
