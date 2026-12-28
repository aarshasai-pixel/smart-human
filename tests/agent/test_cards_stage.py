"""cards_input / cards_submit: shapes, error codes, re-ask, specialist_groups."""
from smart_human.agent.dossier.prepare import write_run
from smart_human.agent.orchestrator import run_step
from smart_human.agent.steps import registry
from smart_human.agent.tools.cards_stage import cards_input, cards_submit, expected_ids, specialist_groups, sweep_parts
from tests.agent.conftest import build_ctx


def _ctx(tmp_path, test01):
    ctx = build_ctx(tmp_path, test01, steps=())
    ctx.cfg.extra["investigator_mode"] = "cards"
    for n in (0, 1, 2, 3, 4):
        run_step(ctx, registry.by_ref(n))
    write_run(ctx)
    return ctx


def test_cards_input_understand_and_unknown_part(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    got = cards_input(ctx, dict(stage="understand"))
    assert got["stage"] == "understand" and "# INPUT" in got["text"]
    bad = cards_input(ctx, dict(stage="sweep", part="nope"))
    assert bad["error"] == "unknown_part" and "b1" in bad["reason"]
    early = cards_input(ctx, dict(stage="sweep", part="b1"))
    assert early["error"] == "not_ready"


def test_cards_submit_error_codes_and_idempotent(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    assert cards_submit(ctx, dict(stage="nope", result={}))["error"] == "bad_stage"
    cards_input(ctx, dict(stage="understand"))
    assert cards_submit(ctx, dict(stage="understand", result="x"))["error"] == "bad_shape"
    assert cards_submit(ctx, dict(stage="understand", result={}))["error"] == "bad_shape"
    ok = cards_submit(ctx, dict(stage="understand", result={"summary": "brief", "tensions": []}))
    assert ok["ok"] and ok["missing"] == []
    again = cards_submit(ctx, dict(stage="understand", result={"summary": "brief", "tensions": []}))
    assert again == ok
    cards_input(ctx, dict(stage="sweep", part="b1"))
    coerced = cards_submit(ctx, dict(stage="sweep", part="b2", result={"items": []}))
    assert coerced["ok"] and coerced["stored"] == "cards/sweep/b1.json"
    unknown = cards_submit(ctx, dict(stage="sweep", part="b1",
                                     result={"items": [{"catalogue_id": "x", "verdict": "does_not_apply",
                                                        "evidence_ids": ["f9999"]}]}))
    assert unknown["error"] == "unknown_ids"


def test_reask_sweep_missing_then_didnt_finish(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    cards_submit(ctx, dict(stage="understand", result={"summary": "brief"}))
    part = sweep_parts(ctx)[0]
    cards_input(ctx, dict(stage="sweep", part=part))
    expect = expected_ids(ctx, "sweep", part)
    first = cards_submit(ctx, dict(stage="sweep", part=part, result={"items": [
        dict(catalogue_id=expect[0], verdict="does_not_apply", evidence_ids=[], why="skip rest")]}))
    assert first["ok"] and set(first["missing"]) == set(expect[1:])
    second = cards_submit(ctx, dict(stage="sweep", part=part, result={"items": [
        dict(catalogue_id=expect[1], verdict="does_not_apply", evidence_ids=[], why="one more")]}))
    assert second["ok"]
    still = set(expect[2:])
    assert set(second["missing"]) == still
    finished = {d["item"] for d in ctx.run.didnt_finish}
    assert still <= finished
    third = cards_submit(ctx, dict(stage="sweep", part=part, result={"items": []}))
    assert third["error"] == "already_submitted"


def test_specialist_groups_cover_hunches(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    groups = set(specialist_groups(ctx))
    hunches = (ctx.assets.json("hunches_v1.json") or {}).get("hunches") or []
    missing = sorted({(h.get("library_group") or "synthesis") for h in hunches
                      if not h.get("merged_into") and h.get("source") != "v2_catalogue"} - groups)
    assert missing == []


def test_cards_submit_uses_loaded_stage_when_model_sends_the_wrong_one(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    cards_submit(ctx, dict(stage="understand", result={"summary": "brief"}))
    cards_input(ctx, dict(stage="sweep", part="b1"))
    ctx.state.pop("_cards_part", None)
    got = cards_submit(ctx, dict(stage="card", part="b1", result={"items": []}))
    assert got["ok"] and got["stored"] == "cards/sweep/b1.json"


def test_cards_submit_unwraps_json_wrapper(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    cards_input(ctx, dict(stage="understand"))
    wrapped = cards_submit(ctx, dict(result={"_": "{\"summary\": \"brief from wrapper\"}"}))
    assert wrapped["ok"] and wrapped["missing"] == []


def test_cards_submit_splits_joined_fact_ids(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    cards_input(ctx, dict(stage="understand"))
    got = cards_submit(ctx, dict(result={"summary": "brief", "data_blocks": [
        {"evidence_ids": ["f0003, f0003", "f0003-f0003"]}]}))
    assert got.get("ok"), got
    stored = ctx.get("cards/understand/one.json")["result"]
    assert stored["data_blocks"][0]["evidence_ids"] == ["f0003", "f0003", "f0003"]
