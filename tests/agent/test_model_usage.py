from smart_human.agent.llm.base import total_tokens
from smart_human.agent.run import model_usage


def test_cached_tokens_are_not_counted_twice():
    assert total_tokens(dict(input=1000, cached=800, output=50, thoughts=200)) == 1250
    assert total_tokens(None) == 0


def test_model_usage_by_step():
    ev = [dict(step="investigator", tool="llm:investigator", tokens=1250, cost=0.001,
               detail=dict(usage=dict(input=1000, cached=800, output=50, thoughts=200))),
          dict(step="investigator", tool="llm:investigator", tokens=10, cost=0.0, detail=dict(usage=dict(input=10))),
          dict(step="investigator", tool="llm:investigator", error="boom"),
          dict(step="investigator", tool="t2_read", tokens=0),
          dict(step="writer", tool="llm:writer", tokens=5, cost=0.0002, detail=dict(usage=dict(input=3, output=2)))]
    u = model_usage(ev)
    assert u["by_step"]["investigator llm:investigator"]["calls"] == 2
    assert u["by_step"]["investigator llm:investigator"]["cached"] == 800
    assert u["total"] == dict(calls=3, input=1013, cached=800, output=52, thoughts=200, tokens=1265, cost=0.0012)
