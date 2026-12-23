"""Trace (00_SYSTEM §5.9): one event per step and per tool call, appended to <run>/trace.jsonl.

Inputs are hashed, never stored (P13). Enough to answer "where did this number come from" (output_ids) and "what did this
run cost" (tokens, cost per step).
"""
import hashlib
import json
import time
import uuid
from datetime import datetime, timezone

from smart_human.agent.model.objects import TraceEvent


def input_hash(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


class Trace:
    def __init__(self, store, key, run_id, sharded=False):
        self.store, self.key, self.run_id = store, key, run_id
        self.step = "start"
        self.totals = {}  # step -> {tokens, cost, calls}
        self.sharded = sharded  # one object per event (<key>.d/...) when several processes write at once
        self._shards = {}       # shard key -> event; later reads download only new keys
        self._seq = 0

    def event(self, tool="", inp=None, output_ids=(), tokens=0, cost=0.0, duration=0.0, error="", **detail):
        ids = [str(i) for i in output_ids]
        ids = [i for i in ids if i.startswith("q:")] + [i for i in ids if not i.startswith("q:")]  # query IDs are never cut
        self._seq += 1
        ev = TraceEvent(run_id=self.run_id, step=self.step, tool=tool, input_hash=input_hash(inp) if inp is not None else "",
                        output_ids=ids[:500], tokens=int(tokens or 0), cost=round(float(cost or 0), 6),
                        duration=round(duration, 3), error=str(error or "")[:300],
                        at=datetime.now(timezone.utc).isoformat(timespec="seconds"), seq=self._seq, detail=detail)
        t = self.totals.setdefault(self.step, dict(tokens=0, cost=0.0, calls=0))
        t["tokens"] += ev.tokens
        t["cost"] = round(t["cost"] + ev.cost, 6)
        t["calls"] += 1
        if self.sharded:
            shard = f"{self.key}.d/{ev.seq:08d}-{ev.at.replace(':', '')}-{uuid.uuid4().hex[:10]}.json"
            row = ev.to_dict()
            self.store.put_json(shard, row)
            self._shards[shard] = row
        else:
            self.store.append_jsonl(self.key, ev.to_dict())
        return ev

    def timer(self):
        return time.time()

    def read(self):
        rows = self.store.read_jsonl(self.key)
        shards = self.store.list(f"{self.key}.d/")
        live = set(shards)
        for gone in [k for k in self._shards if k not in live]:
            self._shards.pop(gone, None)
        for k in shards:
            if k not in self._shards:
                ev = self.store.get_json(k)
                if ev:
                    self._shards[k] = ev
        return rows + sorted(self._shards.values(), key=lambda e: (int(e.get("seq") or 0), e.get("at", "")))
