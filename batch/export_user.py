"""Rebuild one user's folders as the batch left them after a stage (for debugging or a local rerun).

  python3 batch/export_user.py --batch-id B --user U --out <folder> [--upto coverage] [--backend bq|sqlite --sqlite runs.db]
Writes <out>/data/smart-human/users/<U>/ and <out>/runs/smart-human/v2/<U>/ exactly as the scripts would see them.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import workspace as W  # noqa: E402
from stages import RANK, STAGES  # noqa: E402
from store import BigQueryStore, GcsBlobs, LocalBlobs, SqliteStore  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--batch-id", required=True)
ap.add_argument("--user", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--upto", default=STAGES[-1], choices=STAGES)
ap.add_argument("--backend", default="bq", choices=["bq", "sqlite"])
ap.add_argument("--sqlite", default="smart_human.db")
ap.add_argument("--blobs", default="")
a = ap.parse_args()
store = BigQueryStore() if a.backend == "bq" else SqliteStore(a.sqlite)
blobs = GcsBlobs(*a.blobs[5:].partition("/")[::2]) if a.blobs.startswith("gs://") else LocalBlobs(a.blobs)
for d in W.roots(a.user).values():
    os.makedirs(os.path.join(a.out, d), exist_ok=True)
w = W.FileWriter(a.out, a.user, blobs)
n = 0
for uid, path, _, content, uri in store.iter_latest(a.batch_id, [a.user], RANK[a.upto] + 1):
    n += path != w.cur
    w.add(path, content, uri)
w.close()
print(f"{n} files -> {a.out}")
