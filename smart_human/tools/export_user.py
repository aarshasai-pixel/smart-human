"""Rebuild one user's folders as the batch left them after a stage (for debugging or a local rerun).

  python -m smart_human.tools.export_user --batch-id B --user U --out <folder> [--upto coverage]
Writes <out>/data/smart-human/users/<U>/ and <out>/runs/smart-human/v2/<U>/ exactly as the nodes saw them.
Reads from the store and blobs the config names (APP_ENV picks config/<env>.toml).
"""
import argparse
import os

from smart_human.config import settings
from smart_human.pipeline.registry import RANK, STAGES
from smart_human.storage import workspace as W
from smart_human.storage.store import open_blobs, open_store

ap = argparse.ArgumentParser()
ap.add_argument("--batch-id", required=True)
ap.add_argument("--user", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--upto", default=STAGES[-1], choices=STAGES)
a = ap.parse_args()
store = open_store(settings())
blobs = open_blobs(settings().blobs)
for d in W.roots(a.user).values():
    os.makedirs(os.path.join(a.out, d), exist_ok=True)
w = W.FileWriter(a.out, a.user, blobs)
n = 0
for uid, path, _, content, uri in store.iter_latest(a.batch_id, [a.user], RANK[a.upto] + 1):
    n += path != w.cur
    w.add(path, content, uri)
w.close()
print(f"{n} files -> {a.out}")
