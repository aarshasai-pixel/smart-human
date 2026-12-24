"""RunContext: what every step and tool receives (BUILD_PLAN §2). One per run.

  ctx.run        the Run record (model/objects.py)
  ctx.cfg        AgentConfig ([agent] settings + paths)
  ctx.source     the DataSource adapter
  ctx.assets     the asset loader (records placeholders)
  ctx.runs       the runs store; ctx.put/get/append/rows read and write this run's files (<user>/<run_id>/<name>)
  ctx.shared     the shared store (reference cache, pages, proposals)
  ctx.memory     the user's memory (T2 memory)
  ctx.trace      the trace; ctx.trace.step is the current step
  ctx.counter    run-scoped ID counters
  ctx.t1         the raw index (built by run prep), ctx.t2 the profile reader, ctx.masker the user's masker
  ctx.tools      the tool registry; ctx.call(name, args) runs a tool as code
  ctx.llm        the LLM provider (or None)
  ctx.state      step outputs kept in memory (also stored)

Sharded mode (ctx.sharded, set by the HTTP service): several processes serve one run at once, so append() writes one
object per row under <name>.d/ instead of appending to one file, rows() reads both, and rows of a keyed file (findings)
are stored under their key so a later write replaces them. The CLI run keeps the single files.
"""
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass, field

from smart_human.agent.core.assets import Assets
from smart_human.agent.core.mask import Masker
from smart_human.agent.core.trace import Trace
from smart_human.agent.model import ids

KEYED = {"findings.jsonl": "finding_id", "coverage.jsonl": "area", "candidates.jsonl": "candidate_id"}
T1_FILE = "t1_index.sqlite"


def _safe(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s))


@dataclass
class AgentConfig:
    runs: str = ".local/agent/runs"
    shared: str = ".local/agent/shared"
    memory: str = ".local/agent/memory"
    lock: str = "file"
    llm: str = "mock"
    llm_script: str = ""
    allow_placeholders: bool = True
    howto_include_drafts: bool = False
    allow_real_users: bool = False
    model: str = "gemini-3.1-flash-lite"
    project: str = "goodscore-stage"
    location: str = "global"
    work: str = ".local/agent/work"
    assets_dir: str = ""                 # optional folder of asset overrides (tests, trying files before check-in)
    env: str = "local"
    extra: dict = field(default_factory=dict)
    institution_keys: str = ""
    profile_from_firestore: bool = False
    worker_url: str = ""
    tasks_queue: str = ""
    tasks_sa: str = ""

    @classmethod
    def from_settings(cls, s, **over):
        work = s.work
        try:
            os.makedirs(work, exist_ok=True)
        except OSError:
            # staging.toml uses the image path /scratch; a laptop trigger against staging storage needs a writable folder
            work = os.path.join(tempfile.gettempdir(), "smart-human-work")
            os.makedirs(work, exist_ok=True)
        base = dict(runs=s.agent_runs, shared=s.agent_shared, memory=s.agent_memory, lock=s.agent_lock, llm=s.agent_llm,
                    llm_script=s.agent_llm_script, allow_placeholders=s.allow_placeholders, howto_include_drafts=s.howto_include_drafts,
                    allow_real_users=s.allow_real_users, model=s.model, project=s.project, work=os.path.join(work, "agent"), env=s.env,
                    institution_keys=getattr(s, "institution_keys", "") or "",
                    profile_from_firestore=bool(getattr(s, "profile_from_firestore", False)),
                    worker_url=getattr(s, "agent_worker_url", "") or "",
                    tasks_queue=getattr(s, "agent_tasks_queue", "") or "",
                    tasks_sa=getattr(s, "tasks_sa", "") or "",
                    extra=dict(platform_api=getattr(s, "agent_platform_api", "") or ""))
        extra = dict(base.get("extra") or {})
        extra.setdefault("platform_api", getattr(s, "agent_platform_api", "") or "")
        extra.setdefault("investigator_mode", getattr(s, "agent_investigator_mode", "") or "sessions")
        base["extra"] = extra
        base.update({k: v for k, v in over.items() if v is not None})
        return cls(**base)


class RunContext:
    def __init__(self, run, cfg, source, runs, shared, memory, tools=None, llm=None, assets=None, counter_state=None,
                 sharded=False):
        self.run, self.cfg, self.source = run, cfg, source
        self.runs, self.shared, self.memory = runs, shared, memory
        self.tools, self.llm = tools, llm
        self.assets = assets or Assets(cfg.assets_dir or None)
        self.sharded = sharded
        self.trace = Trace(runs, self.key("trace.jsonl"), run.run_id, sharded=sharded)
        self.counter = ids.Counter(run.run_id, run.user_id, counter_state, tag=uuid.uuid4().hex[:6] if sharded else "")
        self.state = {}
        self._t1 = self._t2 = self._masker = None
        self._shard_rows = {}  # file name -> {shard key: row}; later rows() downloads only new keys

    # ---------------------------------------------------------------- run files
    def key(self, name):
        return f"{self.run.user_id}/{self.run.run_id}/{name}"

    def put(self, name, obj):
        self.runs.put_json(self.key(name), obj)

    def get(self, name, default=None):
        return self.runs.get_json(self.key(name), default)

    def _shard(self, name, row):
        k = KEYED.get(name)
        if k and row.get(k):
            return self.key(f"{name}.d/{_safe(row[k])}.json")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        return self.key(f"{name}.d/{stamp}-{uuid.uuid4().hex[:8]}.json")

    def append(self, name, row):
        if self.sharded:
            key = self._shard(name, row)
            self.runs.put_json(key, row)
            self._shard_rows.setdefault(name, {})[key] = row
        else:
            self.runs.append_jsonl(self.key(name), row)

    def _sharded_rows(self, name):
        cache = self._shard_rows.setdefault(name, {})
        shards = self.runs.list(self.key(f"{name}.d/"))
        live = set(shards)
        for gone in [k for k in cache if k not in live]:
            cache.pop(gone, None)
        out = []
        for k in shards:
            if k not in cache:
                row = self.runs.get_json(k)
                if row:
                    cache[k] = row
            if cache.get(k):
                out.append(cache[k])
        return shards, out

    def rows(self, name):
        out = self.runs.read_jsonl(self.key(name))
        shards, shard_rows = self._sharded_rows(name)
        out += shard_rows
        k = KEYED.get(name)
        if k and name != "coverage.jsonl" and shards:  # a keyed row stored twice: the later copy wins, first position kept
            seen = {}
            for r in out:
                seen[r.get(k) or id(r)] = r
            out = list(seen.values())
        return out

    def write_rows(self, name, rows):
        if self.sharded and name in KEYED:
            keep = set()
            cache = {}
            for r in rows:
                key = self._shard(name, r)
                self.runs.put_json(key, r)
                keep.add(key)
                cache[key] = r
            for key in self.runs.list(self.key(f"{name}.d/")):
                if key not in keep:
                    self.runs.delete(key)
            if self.runs.exists(self.key(name)):
                self.runs.delete(self.key(name))
            self._shard_rows[name] = cache
            return
        old = self.runs.list(self.key(f"{name}.d/"))
        self.runs.write_jsonl(self.key(name), rows)
        for key in old:
            self.runs.delete(key)

    def replace_row(self, name, row):
        """Store a changed row of a keyed file (a finding with a new status) in place of the old one."""
        k = KEYED[name]
        if self.sharded:
            key = self._shard(name, row)
            self.runs.put_json(key, row)
            self._shard_rows.setdefault(name, {})[key] = row
            return
        rows = self.rows(name)
        self.write_rows(name, [row if r.get(k) == row.get(k) else r for r in rows])

    def save_run(self):
        # merge: a process of the HTTP service loads only some assets, and must not drop the ones the build recorded
        known = {p["file"] for p in self.run.placeholders or []}
        self.run.placeholders = list(self.run.placeholders or []) + [p for p in self.assets.placeholders if p["file"] not in known]
        self.put("run.json", dict(self.run.to_dict(), counters=self.counter.state()))

    @property
    def workdir(self):
        """A local folder for files that need a path (the T1 index)."""
        if hasattr(self.runs, "local_dir"):
            try:
                return self.runs.local_dir(self.key("work"))
            except NotImplementedError:
                pass
        p = os.path.join(self.cfg.work, self.run.user_id, self.run.run_id)
        os.makedirs(p, exist_ok=True)
        return p

    # ---------------------------------------------------------------- services
    @property
    def masker(self):
        if self._masker is None:
            self._masker = Masker(self.source.party_names() if self.source else [])
        return self._masker

    def _store_has_workdir(self):
        try:
            self.runs.local_dir(self.key("work"))
            return True
        except (NotImplementedError, AttributeError):
            return False

    @property
    def t1(self):
        if self._t1 is None:
            from smart_human.agent.tools.t1_raw.index import open_index
            p = os.path.join(self.workdir, T1_FILE)
            if not os.path.exists(p) and not self._store_has_workdir() and self.runs.exists(self.key(f"t1/{T1_FILE}")):
                tmp = p + f".{uuid.uuid4().hex[:6]}.part"  # another process of this run may fetch it at the same time
                with open(tmp, "wb") as fh:
                    fh.write(self.runs.get_bytes(self.key(f"t1/{T1_FILE}")))
                os.replace(tmp, p)
            if os.path.exists(p):
                self._t1 = open_index(self.workdir)
        return self._t1

    def set_t1(self, index):
        self._t1 = index

    def publish_t1(self):
        """Copy the T1 index into the runs store when the store is not a local folder (GCS), so any process of the HTTP
        service can open it. A no-op for a local store: the index already lives in the run folder."""
        if self._store_has_workdir():
            return False
        p = os.path.join(self.workdir, T1_FILE)
        if self._t1 is not None:
            self._t1.db.commit()
        with open(p, "rb") as fh:
            self.runs.put_bytes(self.key(f"t1/{T1_FILE}"), fh.read())
        return True

    @property
    def t2(self):
        if self._t2 is None and self.source is not None:
            from smart_human.agent.tools.t2_profile.profile import ProfileReader
            prof, meta = self.source.profile()
            if prof is None:
                return None
            self._t2 = ProfileReader(prof, meta, self.assets.json("profile_keys_v1.json"),
                                     self.assets.json("profile_warnings_v1.json"), self.masker)
        return self._t2

    def call(self, name, args=None):
        """Run a tool as code (role None)."""
        return self.tools.call(self, name, args or {})

    def limits(self, section):
        local = {}
        try:
            local = dict(self.assets.json("limits_local.toml").get(section, {}) or {})
        except Exception:
            local = {}
        hand = dict(self.assets.json("limits.toml").get(section, {}) or {})
        out = dict(local)
        out.update(hand)
        if "max_usd" in out and "max_cost_usd" not in out:
            out["max_cost_usd"] = out["max_usd"]
        if "max_cost_usd" in out and "max_usd" not in out:
            out["max_usd"] = out["max_cost_usd"]
        return out
