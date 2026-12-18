"""Where the finished profile goes after n9_render: Firestore (default), a folder, or nowhere.

Firestore: collection config.PROFILE_COLLECTION (smartHumanProfiles), one document per user:
  {user_id, batch_id, as_of, facts_sha, profile_md, profile_json (string), updated_at}
facts_sha is the manifest of the facts the profile was built from; done() uses it so a repeated task is not rebuilt.
The profile is also in BigQuery (node_n9_build_profile, node_n9_render) with every other node output.
"""
import json
import os
import shutil
from datetime import datetime, timezone

from smart_human.pipeline.registry import run_dir
from smart_human.storage.store import retry

FILES = ("n9/profile_v1.1.md", "n9/profile_v1.1.json")
FIRESTORE_LIMIT = 1_000_000  # a document may hold at most 1 MiB


class NoSink:
    def save(self, uid, batch_id, as_of, ws, facts_sha=None):
        pass

    def done(self, uid, batch_id, facts_sha):
        return False


class DirSink:
    def __init__(self, root):
        self.root = root

    def save(self, uid, batch_id, as_of, ws, facts_sha=None):
        dest = os.path.join(self.root, uid)
        os.makedirs(dest, exist_ok=True)
        for f in FILES:
            src = os.path.join(ws, run_dir(uid), f)
            if os.path.exists(src):
                shutil.copyfile(src, os.path.join(dest, os.path.basename(f)))
        with open(os.path.join(dest, "meta.json"), "w") as fh:
            json.dump(dict(batch_id=batch_id, as_of=as_of, facts_sha=facts_sha), fh)

    def done(self, uid, batch_id, facts_sha):
        p = os.path.join(self.root, uid, "meta.json")
        if not facts_sha or not os.path.exists(p):
            return False
        with open(p) as fh:
            m = json.load(fh)
        return m.get("batch_id") == batch_id and m.get("facts_sha") == facts_sha


class FirestoreSink:
    def __init__(self, collection=None, project=None):
        from google.cloud import firestore
        self.db = firestore.Client(project=project or None)
        self.col = collection or "smartHumanProfiles"

    def save(self, uid, batch_id, as_of, ws, facts_sha=None):
        def read(f):
            with open(os.path.join(ws, run_dir(uid), f), encoding="utf-8") as fh:
                return fh.read()
        md, pj = read(FILES[0]), read(FILES[1])
        room = FIRESTORE_LIMIT - 20_000
        doc = dict(user_id=uid, batch_id=batch_id, as_of=as_of, facts_sha=facts_sha, updated_at=datetime.now(timezone.utc))
        if len(md.encode()) < room:
            doc["profile_md"] = md
        else:
            doc["profile_md_in"] = "bigquery: node_n9_render"  # too large for one document; read it from BigQuery
        if len(md.encode()) + len(pj.encode()) < room:
            doc["profile_json"] = pj
        else:
            doc["profile_json_in"] = "bigquery: node_n9_build_profile"
        retry(lambda: self.db.collection(self.col).document(uid).set(doc), f"firestore {self.col}/{uid}")

    def done(self, uid, batch_id, facts_sha):
        if not facts_sha:
            return False
        snap = retry(lambda: self.db.collection(self.col).document(uid).get(), f"firestore {self.col}/{uid}")
        d = snap.to_dict() if snap.exists else {}
        return d.get("batch_id") == batch_id and d.get("facts_sha") == facts_sha


def profile_sink(spec, project=None):
    """firestore (collection config.PROFILE_COLLECTION in project), dir:<folder>, or none."""
    if spec == "firestore":
        from smart_human.config import PROFILE_COLLECTION
        return FirestoreSink(PROFILE_COLLECTION, project)
    if spec.startswith("dir:"):
        return DirSink(spec[4:])
    if spec == "none":
        return NoSink()
    raise ValueError(f"unknown profile sink {spec!r}: firestore, dir:<folder> or none")
