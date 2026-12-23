"""The whole run on TEST01 with the scripted investigator: T1, T3 and T6 through the agent loop; findings stored; every
placeholder in use listed; A8 at close; the lock; resuming."""
import json
import os

import pytest

from smart_human.agent.core.errors import HardFail
from smart_human.agent.core.lock import FileLock
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.orchestrator import run_user
from smart_human.agent.run import main
from tests.agent.conftest import HERE
from tests.agent.conftest import config as base_config

SCRIPT = os.path.join(HERE, "fixtures", "mock_investigator.json")


def config(tmp_path, **kw):
    """The scripted investigator is one conversation: run the single-session mode."""
    cfg = base_config(tmp_path, **kw)
    cfg.extra["investigator_mode"] = "single"
    return cfg


def test_end_to_end_mock(tmp_path, test01):
    cfg = config(tmp_path)
    ctx = run_user("TEST01", f"facts_v1:{test01}", cfg, llm=MockProvider(json.load(open(SCRIPT))))
    r = ctx.run
    assert r.status == "done"
    steps = {s["step"]: s for s in r.steps}
    assert [s["n"] for s in sorted(r.steps, key=lambda s: s["n"])] == list(range(16))
    assert steps["investigator"]["status"] == "done"
    found = ctx.rows("findings.jsonl")
    assert [f["area"] for f in found] == ["govt_tax", "due_soon"]
    assert found[1]["money_at_stake"]["source"].startswith("calc:")
    tools = [e["tool"] for e in ctx.trace.read() if e["step"] == "investigator"]
    for t in ("t1_search", "t1_count", "t3_calc", "t6_propose_finding", "record_coverage"):
        assert t in tools
    assert not [e for e in ctx.trace.read() if e["step"] == "investigator" and e["error"]]
    assert len(ctx.rows("coverage.jsonl")) == 2
    ph = [p["file"] for p in r.placeholders]
    assert "prompts/investigator.md" not in ph and "limits.toml" not in ph and "area_rules_v1.json" not in ph
    assert "prompts/auditor.md" in ph and "limits_local.toml" in ph
    assert steps["outbox"]["status"] == "blocked"
    assert {d["item"] for d in r.didnt_finish} == {f["finding_id"] for f in found}     # A8: nothing dropped silently
    assert not os.path.exists(os.path.join(cfg.runs, "_locks", "TEST01.lock"))


def test_lock_blocks_a_second_run(tmp_path, test01):
    cfg = config(tmp_path)
    FileLock(os.path.join(cfg.runs, "_locks")).acquire("TEST01", "other-run")
    with pytest.raises(HardFail):
        run_user("TEST01", f"facts_v1:{test01}", cfg)


def test_unreadable_data_is_a_hard_fail(tmp_path):
    cfg = config(tmp_path)
    ctx = run_user("NOBODY", f"facts_v1:{tmp_path / 'missing'}", cfg)
    assert ctx.run.status == "failed" and ctx.run.didnt_finish[0]["item"] == "run"


def test_resume_from_a_step(tmp_path, test01):
    cfg = config(tmp_path)
    first = run_user("TEST01", f"facts_v1:{test01}", cfg, llm=MockProvider({}))
    again = run_user("TEST01", f"facts_v1:{test01}", cfg, llm=MockProvider(json.load(open(SCRIPT))), from_step="investigator",
                     resume_run_id=first.run.run_id)
    assert again.run.run_id == first.run.run_id and len(again.rows("findings.jsonl")) == 2


def test_gemini_privacy_guard(tmp_path, copy_user):
    """A real provider never sees a user who is not made up, unless allow_real_users is on."""
    d = copy_user("real")
    os.remove(os.path.join(d, "_fixture.json"))

    class FakeGemini(MockProvider):
        name = "gemini"
    ctx = run_user("REAL1", f"facts_v1:{d}", config(tmp_path), llm=FakeGemini(json.load(open(SCRIPT))))
    assert ctx.rows("findings.jsonl") == []
    assert not ctx.llm.calls


def test_cli(tmp_path, test01, capsys):
    rc = main(["--user", "TEST01", "--source", f"facts_v1:{test01}", "--llm", "mock", "--script", SCRIPT, "--runs", str(tmp_path / "r"),
               "--shared", str(tmp_path / "s"), "--memory", str(tmp_path / "m"), "--investigator-mode", "single"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["findings"] == 2 and "prompts/auditor.md" in out["placeholders"]
