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


def test_cut_page_finishes_when_sections_are_shortened():
    """A page over PAGE_BUDGET used to loop forever: a cut section stayed longer than 41 lines."""
    from smart_human.agent.tools.t2_profile import PAGE_BUDGET, cut_page
    lines = ["# Profile"]
    for i in range(8):
        lines.append(f"## Section {i}")
        lines.extend(f"line {j} " + ("x" * 80) for j in range(80))
    text = "\n".join(lines)
    assert len(text.encode("utf-8")) > PAGE_BUDGET
    body, truncated = cut_page(text)
    assert truncated
    assert body.count("lines cut") == len(truncated)
    assert "t2_profile_page" in body
    assert len(body.encode("utf-8")) <= PAGE_BUDGET


def test_profile_page_section_is_paged(ctx):
    first = call(ctx, "t2_profile_page", section="1")
    assert first.get("error") is None
    assert len(first.get("page") or "") <= 12000
    if first.get("next_offset"):
        nxt = call(ctx, "t2_profile_page", section="1", offset=int(first["next_offset"]))
        assert nxt.get("error") is None and nxt.get("page") is not None
