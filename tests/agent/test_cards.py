"""Cards engine on TEST01 with a scripted mock. Invented findings only; sessions mode stays unchanged."""
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.orchestrator import run_user
from smart_human.agent.steps import s05_investigator as s5
from tests.agent.conftest import build_ctx, config as base_config


def _cand(action=""):
    return dict(title="Check the cited profile line", claim="The cited profile line is present.",
                evidence_ids=["f0003"], action=action, steps=[], ask_first="",
                unpriced_reason="no money move on this check", kind="check",
                kill_condition="the line is gone")


def _script(fix_empty=True):
    n = {"card": 0}

    def sweep(user):
        if "nbfc_rate_refinance" in user:
            return {"items": [{"catalogue_id": "nbfc_rate_refinance", "verdict": "applies",
                               "evidence_ids": ["f0003"], "why": "fixture",
                               "candidates": [_cand("1. Read the cited line.")]}]}
        return {"items": []}

    def card(user):
        n["card"] += 1
        if fix_empty and n["card"] == 1:
            cand = _cand("")
            cand["title"] = "Check the cited profile line empty"
            return {"action": "final", "answer": "yes", "candidate": cand}
        cand = _cand("1. Read the cited line.\n2. Keep the latest figure.")
        cand["title"] = f"Check the cited profile line {n['card']}"
        return {"action": "final", "answer": "yes", "candidate": cand}

    return {
        "understand": {"summary": "fixture brief", "tensions": [], "interactions": [], "stands_out": [],
                       "data_blocks": []},
        "sweep": sweep,
        "explore": {"candidates": []},
        "hunch": {"cards": [], "screen": []},
        "investigate_card": card,
        "gap": {"candidates": []},
        "_n": n,
    }


def _cfg(tmp, mode="cards"):
    cfg = base_config(tmp)
    cfg.extra["investigator_mode"] = mode
    return cfg


def test_cards_run_end_to_end_on_test01(tmp_path, test01):
    script = _script()
    ctx = run_user("TEST01", f"facts_v1:{test01}", _cfg(tmp_path), llm=MockProvider(script))
    assert ctx.get("dossier/facts.json")
    assert ctx.get("cards/brief.json")["summary"] == "fixture brief"
    found = [f for f in ctx.rows("findings.jsonl") if f.get("status") == "proposed"]
    assert found, ctx.get("cards/answers.json")
    assert all((f.get("action") or {}).get("text") for f in found)
    assert ctx.get("investigator_sessions.json")["mode"] == "cards"
    assert ctx.llm.caches == {}
    steps = [e["step"] for e in ctx.llm.cache_log]
    assert "cache_create" in steps and "cache_delete" in steps


def test_empty_action_is_rejected_in_the_loop_and_fixed(tmp_path, test01):
    script = _script(fix_empty=True)
    ctx = run_user("TEST01", f"facts_v1:{test01}", _cfg(tmp_path), llm=MockProvider(script))
    loops = []
    # at least one loop saw a T6 rejection and then stored a finding
    answers = ctx.get("cards/answers.json") or {}
    assert any(v.get("finding_id") for v in answers.values())
    found = ctx.rows("findings.jsonl")
    assert found and all((f.get("action") or {}).get("text") for f in found)
    assert script["_n"]["card"] >= 2


def test_retry_resumes_finished_card_loops(tmp_path, test01):
    script = _script(fix_empty=False)
    cfg = _cfg(tmp_path)
    ctx = run_user("TEST01", f"facts_v1:{test01}", cfg, llm=MockProvider(script))
    answers = ctx.get("cards/answers.json") or {}
    assert answers
    first = next(iter(answers))
    loop = ctx.get(f"cards/loops/{first}.json")
    assert loop and loop.get("done")
    n_before = script["_n"]["card"]
    s5.run(ctx)
    assert script["_n"]["card"] == n_before
    assert ctx.get(f"cards/loops/{first}.json")["done"]


def test_sessions_mode_output_unchanged(tmp_path, test01):
    seen = []

    def turn(messages):
        if len(messages) == 1:
            import json
            b = json.loads(messages[0]["text"])
            seen.append(b["session"]["name"])
            scope = b["session"].get("scope")
            return {"calls": [{"name": "insight_finish", "args": {"scope": scope} if scope else {}}]}
        return {"text": "done"}

    ctx = build_ctx(tmp_path, test01, steps=(0, 1, 2, 3, 4), script={"investigator": turn})
    s5.run(ctx)
    out = ctx.get("investigator_sessions.json")
    assert out["mode"] == "sessions"
    assert seen
    assert not ctx.get("cards/brief.json")
