"""Single JSON calls and explicit context caches on the mock provider."""
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.llm.vertex_gemini import parse_json


def test_parse_json_object_and_fence():
    assert parse_json('{"a": 1}') == {"a": 1}
    assert parse_json("```json\n{\"a\": 2}\n```") == {"a": 2}
    assert parse_json("not json") is None


def test_mock_creates_uses_and_deletes_both_caches():
    llm = MockProvider({
        "understand": {"summary": "ok", "tensions": []},
        "investigate_card": {"action": "final", "answer": "no"},
    })
    assert llm.create_cache("profile", "rules", "dossier text", ttl=60)
    assert llm.create_cache("cards", "card rules", "brief and state", ttl=60)
    a = llm.call_json("understand", "rules", "variable part", require=("summary",), cache="profile")
    b = llm.call_json("investigate_card", "card rules", "one card", require=("action",), cache="cards")
    assert a["summary"] == "ok" and b["answer"] == "no"
    used = [c.get("cache") for c in llm.calls if c.get("json")]
    assert used == ["profile", "cards"]
    llm.delete_caches()
    assert llm.caches == {}
    steps = [e["step"] for e in llm.cache_log]
    assert steps.count("cache_create") == 2 and steps.count("cache_delete") == 2
    assert llm.cache_store_cost >= 0
    assert llm.cost == llm.cache_store_cost


def test_forced_cache_failure_still_answers():
    llm = MockProvider({"cache_fail": True, "understand": {"summary": "still works"}})
    assert llm.create_cache("profile", "rules", "dossier") is False
    out = llm.call_json("understand", "rules", "go", require=("summary",), cache="profile")
    assert out["summary"] == "still works"
    llm.delete_caches()
    assert llm.caches == {}


def test_json_retry_on_missing_key():
    n = {"i": 0}

    def spec(user):
        n["i"] += 1
        if n["i"] == 1:
            return {"reasoning": "incomplete"}
        return {"summary": "fixed"}

    llm = MockProvider({"understand": spec})
    out = llm.call_json("understand", "rules", "go", require=("summary",), retries=1)
    assert out["summary"] == "fixed" and n["i"] == 2
