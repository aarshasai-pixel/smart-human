"""Turning the files a node wrote into node rows. Shared by the facts job and the profile job."""
import json
import os
from datetime import datetime, timezone

from smart_human.storage import workspace as W


def now():
    return datetime.now(timezone.utc).isoformat()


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
