"""The user's active context (one per user, A9): <runs>/_active/<user>.json.

  {context_id, status, source, data_version, built_at, updated_at}
  status: building -> ready (the platform task runs on it) -> in_review (closed, waiting for people) -> sent | closed;
          failed when the build failed.
Tools serve the active context when the call names none; a call may name an older context explicitly.
"""
from datetime import datetime, timezone

USABLE = ("ready", "in_review", "investigating")
BUSY = ("building", "ready", "in_review", "investigating")


def _key(user):
    return f"_active/{user}.json"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read(store, user):
    return store.get_json(_key(user))


def write(store, user, rec):
    store.put_json(_key(user), dict(rec, updated_at=_now()))


def set_status(store, user, context_id, status):
    rec = read(store, user)
    if rec and rec.get("context_id") == context_id:
        write(store, user, dict(rec, status=status))
        return True
    return False
