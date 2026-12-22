"""One run per user at a time (A9). A lock file locally; Firestore (lease + heartbeat) is a placeholder until the staging
store is decided."""
import json
import os
import time

from smart_human.agent.core.errors import HardFail, NotConfigured

STALE_S = 6 * 3600  # a lock older than this is taken over (a crashed run)


class UserLock:
    def acquire(self, user_id, run_id):
        raise NotImplementedError

    def release(self, user_id, run_id):
        raise NotImplementedError

    def check(self, user_id, run_id):
        """Raise HardFail if this run no longer holds the lock."""
        raise NotImplementedError


class FileLock(UserLock):
    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        os.makedirs(self.folder, exist_ok=True)

    def _p(self, user_id):
        return os.path.join(self.folder, f"{user_id}.lock")

    def acquire(self, user_id, run_id):
        p = self._p(user_id)
        if os.path.exists(p):
            try:
                held = json.load(open(p))
            except (OSError, ValueError):
                held = {}
            if time.time() - held.get("at", 0) < STALE_S:
                raise HardFail(f"user {user_id} is locked by run {held.get('run_id')} (A9: one run per user at a time)")
            os.remove(p)
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise HardFail(f"user {user_id} was locked by another run just now")
        with os.fdopen(fd, "w") as fh:
            json.dump(dict(run_id=run_id, at=time.time(), pid=os.getpid()), fh)

    def check(self, user_id, run_id):
        try:
            held = json.load(open(self._p(user_id)))
        except (OSError, ValueError):
            raise HardFail(f"lock for {user_id} lost")
        if held.get("run_id") != run_id:
            raise HardFail(f"lock for {user_id} taken by run {held.get('run_id')}")

    def release(self, user_id, run_id):
        p = self._p(user_id)
        try:
            if json.load(open(p)).get("run_id") == run_id:
                os.remove(p)
        except (OSError, ValueError):
            pass


class FirestoreLock(UserLock):
    """Placeholder: a document per user with run_id, lease expiry and heartbeat, taken in a transaction."""

    def __init__(self, collection):
        raise NotConfigured("firestore lock not built yet: set [agent] lock = \"file\" or build FirestoreLock")


def open_lock(kind, folder):
    if kind == "file":
        return FileLock(folder)
    if kind.startswith("firestore"):
        return FirestoreLock(kind.partition(":")[2] or "smartHumanAgentLocks")
    raise NotConfigured(f"unknown lock backend {kind!r}")
