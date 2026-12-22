"""T2 profile and memory read on TEST01."""
from tests.agent.conftest import call


def test_outline_statuses(ctx):
    o = call(ctx, "t2_outline")
    secs = {s["section"]: s for s in o["sections"]}
    assert o["profile"]["contract"] == "v1.1"
    assert "loans" in secs


def test_section_too_large_and_paging(ctx):
    r = call(ctx, "t2_section", section="loans", path="loans", limit=5)
    assert r.get("error") == "too_large" or len(r.get("content") or r.get("items") or []) <= 5


def test_masking_in_profile(ctx):
    import json
    o = json.dumps(call(ctx, "t2_section", section="holder_details"))
    assert "Ravi Kumar" not in o and "Sunita Devi" not in o


def test_changes_first_run_and_current_state(ctx):
    assert call(ctx, "t2_changes")["first_run"] is True
    cs = call(ctx, "t2_current_state")
    assert any("closed" in l["text"] for l in cs["lines"])


def test_memory_empty_for_new_user(ctx):
    m = call(ctx, "t2_memory")
    assert all(v == [] for v in m.values())
