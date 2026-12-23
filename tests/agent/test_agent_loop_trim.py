"""Context trim must keep one function response per function call (Gemini 400 otherwise)."""
from smart_human.agent.llm.agent_loop import _trim
from smart_human.agent.llm.vertex_gemini import GeminiProvider


def test_trim_keeps_one_stub_per_parallel_tool_result():
    msgs = [dict(role="user", text="start")]
    for turn in range(8):
        n = 3 if turn == 0 else 1
        calls = [dict(id=f"c{turn}_{j}", name="t1_facets", args={"by": "source"}) for j in range(n)]
        results = [dict(id=c["id"], name=c["name"], result=dict(ok=True, pad="x" * 4000)) for c in calls]
        msgs.append(dict(role="model", text="", calls=calls, raw=None))
        msgs.append(dict(role="tool", results=results))
    trimmed = _trim(msgs, dict(start_chars=1000, hard_cap_chars=2000, cut_chars=500, keep_recent_results=2))
    assert any(
        m.get("role") == "tool" and any((r.get("result") or {}).get("trimmed") for r in (m.get("results") or []))
        for m in trimmed
    )
    contents = GeminiProvider.contents(trimmed)
    for i, turn in enumerate(contents):
        calls = [p for p in (turn.get("parts") or []) if p.get("functionCall")]
        if not calls:
            continue
        nxt = contents[i + 1] if i + 1 < len(contents) else {}
        responses = [p for p in (nxt.get("parts") or []) if p.get("functionResponse")]
        assert len(responses) == len(calls), (i, len(calls), len(responses))


def test_contents_never_sends_an_empty_parts_list():
    msgs = [dict(role="user", text="start"),
            dict(role="model", text="", calls=[], raw=dict(role="model", parts=[])),
            dict(role="user", text="continue")]
    contents = GeminiProvider.contents(msgs)
    assert all(turn.get("parts") for turn in contents)
    assert contents[1]["parts"] == [{"text": ""}]
