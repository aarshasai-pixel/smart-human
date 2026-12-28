"""Data adapters: the only place that knows where a user's data comes from (BUILD_PLAN §3).

    src = open_source("facts_v1:/path/to/run/folder", user_id="13WF")     # or facts_v1:gs://bucket/prefix/13WF

Every adapter returns the same normalised rows (sources/base.py); T1, T2, T3 and the steps read only these.
"""
import hashlib
import os
import shutil
import tempfile

from smart_human.agent.sources.base import DataSource


def _cache_has_files(dest):
    """True when a cached GCS copy actually holds files. An empty directory is treated as a miss."""
    for _, _, files in os.walk(dest):
        if files:
            return True
    return False


def local_folder(where):
    """A folder an adapter can read with plain paths. A gs://bucket/prefix is copied once to a local cache (the
    adapters open files by path) and the cache is reused by every process on the machine. The copy is made in a
    temporary folder and moved into place, so a second process never sees a half-copied user."""
    if not str(where).startswith("gs://"):
        return where
    from smart_human.agent.core.store import open_store
    root = os.environ.get("AGENT_SOURCE_CACHE") or os.path.join(tempfile.gettempdir(), "agent_sources")
    dest = os.path.join(root, hashlib.sha1(where.encode()).hexdigest()[:16])
    if os.path.isdir(dest) and _cache_has_files(dest):
        return dest
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    store = open_store(where)
    keys = [k for k in store.list("") if not k.endswith("/")]
    if not keys:
        raise FileNotFoundError(f"no files under {where}")
    os.makedirs(root, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=root, prefix=".copy-")
    try:
        for k in keys:
            path = os.path.join(tmp, k)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(store.get_bytes(k))
        try:
            os.rename(tmp, dest)
        except OSError:   # another process finished first: use its copy
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return dest


def open_source(spec, user_id, mapping=None):
    kind, _, where = spec.partition(":")
    if kind == "facts_v1":
        from smart_human.agent.sources.facts_v1 import FactsV1
        return FactsV1(local_folder(where), user_id, mapping=mapping)
    if kind == "legacy_phase":
        from smart_human.agent.sources.legacy_phase import LegacyPhase
        return LegacyPhase(where, user_id)
    if kind == "stage_v1":   # stage_v1:<user> (or stage_v1:{user}): profile and raw data found from the user ID, config [stage]
        from smart_human.agent.sources.stage import StageV1
        return StageV1(user_id, mapping=mapping)
    raise ValueError(f"unknown source kind {kind!r} (facts_v1 | stage_v1 | legacy_phase)")


__all__ = ["DataSource", "open_source"]
