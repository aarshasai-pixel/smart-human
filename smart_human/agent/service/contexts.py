"""Load the context (a stored Run) a tool call works on, in sharded mode, cached per process.

  svc = Service(cfg, allowed_users={"TEST01"})
  ctx = svc.context("TEST01")               # the user's active context
  ctx = svc.context("TEST01", "r2026...")    # a named one

A call is refused (ServiceError -> 200 {error, reason}) when the user is not allowed, has no context, or the active one
is not ready. Privacy (made-up data only): the user must be in allowed_users, and its data must be a fixture unless
allow_real_users is on.
"""
import threading
import uuid
from collections import OrderedDict

from smart_human.agent.core.store import open_store
from smart_human.agent.model import ids
from smart_human.agent.model.objects import Run
from smart_human.agent.service import active

CACHE_SIZE = 4


class ServiceError(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code, self.reason = code, reason

    def payload(self):
        return dict(error=self.code, reason=self.reason)


class Service:
    def __init__(self, cfg, allowed_users=(), llm=None):
        self.cfg = cfg
        # a list, or any object answering `user in allowed` (sources/stage.AllowedUsers adds the stage users)
        self.allowed = set(allowed_users or ()) if isinstance(allowed_users, (list, tuple, set, frozenset, type(None))) else allowed_users
        self.llm = llm                       # tests pass a mock; None opens the provider cfg names
        self.runs = open_store(cfg.runs)
        self._cache = OrderedDict()
        self._lock = threading.Lock()
        self._loading = {}

    def check_user(self, user):
        if user not in self.allowed:
            raise ServiceError("user_not_allowed", "this service serves only the users in [agent] allowed_users (made-up data for now)")

    def _context_id(self, user, context_id):
        ptr = active.read(self.runs, user)
        if context_id:
            if not self.runs.exists(f"{user}/{context_id}/run.json"):
                raise ServiceError("no_context", f"no context {context_id} for this user")
            return context_id, (ptr or {}) if (ptr or {}).get("context_id") == context_id else {}
        if not ptr:
            raise ServiceError("no_context", "this user has no context: build one first (python -m smart_human.agent.trigger)")
        if ptr.get("status") not in active.USABLE:
            raise ServiceError("context_not_ready", f"the user's context {ptr.get('context_id')} is {ptr.get('status')}")
        return ptr["context_id"], ptr

    def context(self, user, context_id=None):
        self.check_user(user)
        cid, ptr = self._context_id(user, context_id)
        key = (user, cid)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            ev = self._loading.get(key)
            mine = ev is None
            if mine:
                ev = self._loading[key] = threading.Event()
        if not mine:  # another thread of this process is loading the same context
            ev.wait(60)
            with self._lock:
                if key in self._cache:
                    return self._cache[key]
            raise ServiceError("context_load_failed", "the context could not be loaded; try again")
        try:
            ctx = self._load(user, cid, ptr)
            with self._lock:
                self._cache[key] = ctx
                while len(self._cache) > CACHE_SIZE:
                    self._cache.popitem(last=False)
            return ctx
        finally:
            with self._lock:
                self._loading.pop(key, None)
            ev.set()

    def _load(self, user, cid, ptr):
        from smart_human.agent.orchestrator import make_context
        rec = self.runs.get_json(f"{user}/{cid}/run.json")
        rec.pop("counters", None)
        run = Run.from_dict(rec)
        src = (self.runs.get_json(f"{user}/{cid}/source.json") or {}).get("spec") or ptr.get("source")
        if not src:
            raise ServiceError("no_context", f"context {cid} does not say where its data is (source.json)")
        ctx = make_context(user, src, self.cfg, run=run, llm=self.llm)
        if not ctx.source.is_fixture and not self.cfg.allow_real_users:
            raise ServiceError("user_not_allowed", "the data of this user is not a made-up fixture and allow_real_users is off")
        ctx.sharded = True
        ctx.trace.sharded = True
        ctx.trace.step = "platform"
        ctx.counter = ids.Counter(run.run_id, user, tag=uuid.uuid4().hex[:6])
        return ctx

    def forget(self, user=None):
        with self._lock:
            for k in [k for k in self._cache if user is None or k[0] == user]:
                del self._cache[k]
