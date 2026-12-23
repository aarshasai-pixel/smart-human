"""Sharded GCS reads must not re-download every object on every tool call."""
from smart_human.agent.core.store import LocalStore
from smart_human.agent.core.trace import Trace
from smart_human.agent.steps import s15_close


class CountingStore(LocalStore):
    def __init__(self, root):
        super().__init__(root)
        self.gets = 0

    def get_json(self, key, default=None):
        self.gets += 1
        return super().get_json(key, default)


def test_trace_read_downloads_each_shard_once(tmp_path):
    store = CountingStore(str(tmp_path))
    tr = Trace(store, "u/r/trace.jsonl", "r", sharded=True)
    tr.event(tool="t1_get", output_ids=["sms:1"])
    tr.event(tool="t1_search", output_ids=["q:1"])
    reader = Trace(store, "u/r/trace.jsonl", "r", sharded=True)
    first = reader.read()
    after_first = store.gets
    second = reader.read()
    assert [e["tool"] for e in first] == [e["tool"] for e in second] == ["t1_get", "t1_search"]
    assert after_first >= 2 and store.gets == after_first


def test_session_end_does_not_double_count_cost(tmp_path, test01):
    from tests.agent.conftest import build_ctx
    ctx = build_ctx(tmp_path, test01, steps=(0,))
    ctx.trace.step = "investigator"
    ctx.trace.event(tool="llm:investigator", cost=0.3, tokens=10)
    ctx.trace.event(tool="session:end", session_cost=0.3, session="credit")
    s15_close.run(ctx)
    costs = ctx.get("costs.json")
    assert abs(costs["investigator"]["cost"] - 0.3) < 1e-9
