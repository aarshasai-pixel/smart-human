"""Shared tool descriptions: one asset, loaded by the registry, the seed and the OpenAPI spec."""
from smart_human.agent.api_spec import build
from smart_human.agent.platform_seed import plan
from smart_human.agent.service.routes import ROUTES
from smart_human.agent.tools import build_registry
from smart_human.agent.tools.descriptions import load
from smart_human.agent.tools.base import clean_enum
from smart_human.agent.tools.t1_raw import FILTERS


def test_every_registry_tool_has_a_shared_description():
    desc = load()
    reg = build_registry()
    assert set(desc) == set(reg.specs)
    for name, spec in reg.specs.items():
        assert spec.description == desc[name]
        assert len(spec.description) > 80
        assert "In:" in spec.description, name
        assert "Out:" in spec.description or "Out," in spec.description, name
        for req in spec.params.get("required") or []:
            assert req in spec.description, (name, req)


def test_seed_and_local_declarations_use_the_same_text():
    desc = load()
    rows, _ = plan("gemini-3.1-flash-lite", None)
    tools = {row["toolId"]: row for entity, _, row in rows if entity == "tools"}
    assert set(tools) == {r.tool for r in ROUTES}
    reg = build_registry()
    decls = {d["name"]: d["description"] for d in reg.declarations([n for n, s in reg.specs.items() if s.llm])}
    for tool_id, row in tools.items():
        assert row["description"] == desc[tool_id]
        if tool_id in decls:
            assert decls[tool_id] == desc[tool_id]


def test_openapi_descriptions_match_the_shared_asset():
    desc = load()
    doc = build("0.5.0")
    for item in doc["paths"].values():
        op = item["post"]
        tool = op["x-agent-platform"]["toolId"]
        assert op["description"] == desc[tool]


def test_clean_enum_strips_json_junk():
    assert clean_enum('fix"}}};', ("pass", "fix", "hold", "remove")) == "fix"
    assert clean_enum("counter_evidence,result:", ("counter_evidence", "who")) == "counter_evidence"
    assert clean_enum("sender", ("source", "sender", "sender_type")) == "sender"


def test_parameter_schemas_cover_handler_inputs():
    """Required schema fields exist, T1 filters match the shared FILTERS map, and T6 finding fields are listed."""
    reg = build_registry()
    t1 = ("t1_facets", "t1_search", "t1_get", "t1_count", "t1_timeline")
    for name in t1:
        props = set(reg.specs[name].params.get("properties") or {})
        if name != "t1_get":
            assert set(FILTERS) <= props, name
    t6 = set(reg.specs["t6_propose_finding"].params["properties"])
    assert {"area", "subject", "person", "depth", "title", "claims", "produced_by", "finding_id"} <= t6
    for name, spec in reg.specs.items():
        props = spec.params.get("properties") or {}
        for req in spec.params.get("required") or []:
            assert req in props, (name, req)
