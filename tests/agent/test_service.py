"""The HTTP tool service for agent-platform (PLATFORM_BUILD_SPEC.md §2-§4, §7): trigger, routes, headers, idempotency,
parallel writers, a whole plan run through the tools, the T1 index across processes, and the OpenAPI rules.
Made-up data only (TEST01)."""
import io
import json
import threading

import pytest

from smart_human.agent.api_spec import build, check
from smart_human.agent.core.store import LocalStore
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.service import active, dispatch
from smart_human.agent.service.contexts import Service
from smart_human.agent.service.routes import BY_TOOL, ROUTES
from smart_human.agent.tools import build_registry
from smart_human.agent.trigger import TriggerError, build_context, request_body
from tests.agent.conftest import config

USER = "TEST01"
_n = [0]


def new_key():
    _n[0] += 1
    return f"idem-{_n[0]}"


def post(svc, tool, body=None, user=USER, idem="auto", headers=None):
    h = {"gs-user-id": user} if user else {}
    if BY_TOOL[tool].side_effect and idem == "auto":
        h["idempotency-key"] = new_key()
    elif idem not in ("auto", None):
        h["idempotency-key"] = idem
    h.update(headers or {})
    status, obj = dispatch.handle(svc, "POST", BY_TOOL[tool].path, h, json.dumps(body or {}).encode())
    assert status == 200, (tool, status, obj)
    return obj


@pytest.fixture
def built(tmp_path, test01):
    cfg = config(tmp_path)
    out = build_context(USER, f"facts_v1:{test01}", cfg, [USER], llm=MockProvider({}))
    assert out["status"] == "built", out
    return cfg, out["context_id"]


@pytest.fixture
def svc(built):
    cfg, _ = built
    return Service(cfg, allowed_users={USER}, llm=MockProvider({}))


def finding(svc, title="House tax bills every month", subject="Lucknow Nagar Nigam"):
    bills = [i["id"] for i in post(svc, "t1_search", dict(text_any=["house id"], limit=50))["items"]]
    cnt = post(svc, "t1_count", dict(definition="house tax bills", text_any=["house id"]))
    cutoff = post(svc, "insight_context")["data_cutoff"]
    return dict(area="govt_tax", subject=subject, kind="check", action="1. Open the latest house tax bill. 2. Pay it before the due date.", person="holder", depth="D1", title=title,
                claims=[dict(text="There were 12 house tax bills; the amount went from ₹5,008 to ₹5,354.", type="data",
                             support=[bills[0], bills[-1], cnt["count_id"]], as_of=cutoff)],
                produced_by=dict(phase="areas"))


# ------------------------------------------------------------------------------------------------ trigger
def test_trigger_builds_one_context_per_user(built, test01):
    cfg, cid = built
    runs = LocalStore(cfg.runs)
    ptr = active.read(runs, USER)
    assert ptr["context_id"] == cid and ptr["status"] == "ready" and ptr["source"] == f"facts_v1:{test01}"
    run = runs.get_json(f"{USER}/{cid}/run.json")
    assert run["ended_at"] == "" and run["status"] == "running"          # left open: the platform closes it
    again = build_context(USER, f"facts_v1:{test01}", cfg, [USER], llm=MockProvider({}))
    assert again == dict(status="exists", context_id=cid, context_status="ready")
    with pytest.raises(TriggerError):
        build_context("SOMEONE", f"facts_v1:{test01}", cfg, [USER])
    body = request_body(cid, "smart-human-insights", "batch")
    assert body["requestId"] == f"{cid}:run" and body["inputs"] == {"context_id": cid} and body["delivery"] == "async"


# ------------------------------------------------------------------------------------------------ HTTP rules
def test_http_rules(svc):
    path = BY_TOOL["t1_facets"].path
    assert dispatch.handle(svc, "POST", path, {}, b"{}")[0] == 400                               # no gs-user-id
    assert dispatch.handle(svc, "POST", path, {"gs-user-id": USER}, b"[1]")[0] == 400            # not an object
    assert dispatch.handle(svc, "POST", path, {"gs-user-id": USER}, b"{bad")[0] == 400
    assert dispatch.handle(svc, "GET", path, {"gs-user-id": USER}, b"")[0] == 405
    assert dispatch.handle(svc, "POST", "/v1/insight/nope", {"gs-user-id": USER}, b"{}")[0] == 404
    assert dispatch.handle(svc, "GET", "/healthz", {}, b"")[0] == 200
    assert post(svc, "t1_facets", user="SOMEONE")["error"] == "user_not_allowed"
    assert post(svc, "t1_facets", {"context_id": "r-nope"})["error"] == "no_context"
    assert post(svc, "t1_get", {})["error"] == "missing_input"                                  # a model mistake: 200
    empty = next(e["area"] for e in svc.context(USER).get("area_map.json")["areas"] if not e.get("evidence_count"))
    assert post(svc, "record_coverage", dict(area=empty, status="skipped"), idem=None)["error"] == "missing_idempotency_key"


def test_wsgi_app(svc):
    from smart_human.api import agent as app_mod
    app_mod.configure(svc)
    seen = {}

    def start(status, headers):
        seen["status"] = status

    body = json.dumps({}).encode()
    env = {"PATH_INFO": BY_TOOL["insight_context"].path, "REQUEST_METHOD": "POST", "CONTENT_LENGTH": str(len(body)),
           "wsgi.input": io.BytesIO(body), "HTTP_GS_USER_ID": USER}
    out = json.loads(b"".join(app_mod.app(env, start)))
    assert seen["status"].startswith("200") and out["status"] == "ready" and out["context_id"]


def test_idempotency_key_returns_the_first_answer(svc):
    k = new_key()
    empty = next(e["area"] for e in svc.context(USER).get("area_map.json")["areas"] if not e.get("evidence_count"))
    a = post(svc, "record_coverage", dict(area=empty, status="skipped", note="first"), idem=k)
    b = post(svc, "record_coverage", dict(area=empty, status="not_enough_data", note="second"), idem=k)
    assert a == b and a["status"] == "skipped"
    rows = [r for r in svc.context(USER).rows("coverage.jsonl") if r["area"] == empty]
    assert len(rows) == 1 and rows[0]["note"] == "first"


# ------------------------------------------------------------------------------------------------ every tool answers
def test_every_route_answers(svc):
    reg = build_registry()
    assert {r.tool for r in ROUTES} <= set(reg.specs) and len(ROUTES) == 38
    ids = [i["id"] for i in post(svc, "t1_search", dict(limit=3))["items"]]
    outline = post(svc, "insight_load_profile")
    section = next((s["section"] for s in outline.get("sections") or [] if s["status"] not in ("not_built", "no_data")), "")
    f = post(svc, "t6_propose_finding", finding(svc))
    assert f["status"] == "proposed", f
    calc = post(svc, "t3_calc_list")
    args = {
        "insight_area_brief": dict(group="credit"), "t1_get": dict(ids=ids), "t1_count": dict(definition="all items"),
        "t2_profile_page": dict(section="9"), "insight_investigator_brief": {},
        "insight_finish": dict(no_d4_reason="test", no_opportunity_reason="test"),
        "t1_timeline": dict(bucket="month"), "t2_section": dict(section=section), "t2_fact": dict(fact_ids=[f"fact:{section}"]),
        "t3_calc": dict(name="nope", inputs="{}"), "t3_get": dict(calc_id="calc:x/1"), "t4_lookup": dict(question="", kind="rule"),
        "t4_get_ref": dict(ref_id="ref:x"), "t5_find": dict(words="autopay"), "t5_get": dict(ids=["howto:x"]),
        "t5_propose": dict(entry="{}"), "t6_propose_finding": finding(svc, title="Another title"),
        "record_coverage": dict(area="govt_tax", status="findings", finding_ids=[f["finding_id"]]),
        "get_finding": dict(finding_id=f["finding_id"]),
        "submit_verdict": dict(finding_id=f["finding_id"], verdict="pass", reason="numbers and IDs checked"),
        "submit_message": dict(text="hello", finding_ids=[f["finding_id"]]),
        "insight_audit_settle": dict(finding_id=f["finding_id"]),
    }
    assert calc.get("calculators") or calc.get("error") is None
    for r in ROUTES:
        out = post(svc, r.tool, args.get(r.tool, {}))
        assert isinstance(out, dict)
        assert out.get("error") not in ("tool_failed", "unknown_tool", "context_load_failed"), (r.tool, out)


# ------------------------------------------------------------------------------------------------ parallel writers
def test_parallel_processes_lose_no_finding(built, svc):
    cfg, _ = built
    procs = [Service(cfg, allowed_users={USER}, llm=MockProvider({})) for _ in range(3)]   # three "processes"
    base = finding(svc)
    errors, got = [], []

    def worker(p, i):
        try:
            kind = ["check", "fix", "save", "act", "avoid", "recover"][i]   # six different issues (check 11 drops repeats)
            got.append(post(p, "t6_propose_finding", dict(base, kind=kind, title=f"House tax bills, view {i}")))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(procs[i % 3], i)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and all(g["status"] == "proposed" for g in got), got
    ids = {g["finding_id"] for g in got}
    assert len(ids) == 6
    stored = {f["finding_id"] for f in svc.context(USER).rows("findings.jsonl")}
    assert ids <= stored


# ------------------------------------------------------------------------------------------------ the plan, as tool calls
def test_plan_run_through_the_tools(built, svc):
    cfg, cid = built
    ctx_out = post(svc, "insight_context", dict(context_id=cid))
    assert ctx_out["context_id"] == cid and ctx_out["status"] == "ready" and len(json.dumps(ctx_out)) < 4096
    prof = post(svc, "insight_load_profile")
    assert "file" not in (prof.get("profile") or {})
    brief = post(svc, "insight_area_brief", dict(group="credit"))
    assert brief["group"] == "credit" and "areas" in brief
    assert post(svc, "insight_area_brief", dict(group="nope"))["error"] == "unknown_group"
    f = post(svc, "t6_propose_finding", finding(svc))
    post(svc, "record_coverage", dict(area="govt_tax", status="findings", finding_ids=[f["finding_id"]]))
    cov = post(svc, "insight_coverage")
    assert "govt_tax" not in cov["missing"]
    assert cov["findings"] == 1
    assert post(svc, "insight_dedupe_tier0")["findings"] == 1
    listed = post(svc, "list_findings", dict(status="proposed"))
    assert [x["finding_id"] for x in listed["findings"]] == [f["finding_id"]]
    stored = post(svc, "get_finding", dict(finding_id=f["finding_id"]))
    claims = [dict(index=i, result="supported", severity="none", reason="checked", checked_ids=list(c.get("support") or []))
              for i, c in enumerate(stored.get("claims") or [])]
    ids = [i for c in claims for i in c["checked_ids"]]
    v = post(svc, "submit_verdict", dict(finding_id=f["finding_id"], verdict="pass", reason="checked", claims=claims,
                                         finding_checks=[], checked_ids=ids))
    assert v["status"] == "passed"
    assert post(svc, "get_finding", dict(finding_id=f["finding_id"]))["verification"]["verdict"] == "pass"
    assert post(svc, "insight_safety_order")["passed"] == 1
    closed = post(svc, "insight_close")
    assert closed["status"] == "in_review" and closed["findings_ready"] == 1
    assert active.read(LocalStore(cfg.runs), USER)["status"] == "in_review"
    run = LocalStore(cfg.runs).get_json(f"{USER}/{cid}/run.json")
    assert run["ended_at"] and any(d["item"] == f["finding_id"] for d in run["didnt_finish"])   # A8: waits for review
    sent = post(svc, "insight_send")
    assert sent["status"] == "blocked" and sent["sent"] == 0                                    # placeholders in use
    left = set(sent["placeholders"])
    assert {"prompts/auditor.md", "prompts/writer.md", "limits_local.toml", "institution_keys_v1.jsonl"} <= left
    assert "howto_v1.json" in left
    assert "label_crosswalk_v1.json" in left and "area_rules_sources_v1.json" in left


# ------------------------------------------------------------------------------------------------ another instance
def test_index_reaches_another_instance(tmp_path, test01, monkeypatch):
    """A store that is not a local folder (GCS): the trigger copies the T1 index into it; a service with its own work
    folder fetches it."""
    def no_local_dir(self, key):
        raise NotImplementedError

    monkeypatch.setattr(LocalStore, "local_dir", no_local_dir)
    cfg = config(tmp_path, work=str(tmp_path / "work_trigger"))
    out = build_context(USER, f"facts_v1:{test01}", cfg, [USER], llm=MockProvider({}))
    assert LocalStore(cfg.runs).exists(f"{USER}/{out['context_id']}/t1/t1_index.sqlite")
    other = Service(config(tmp_path, work=str(tmp_path / "work_service")), allowed_users={USER}, llm=MockProvider({}))
    res = post(other, "t1_search", dict(limit=2))
    assert res["total_matched"] > 0 and len(res["items"]) == 2


# ------------------------------------------------------------------------------------------------ the package spec
def test_openapi_spec_meets_the_platform_rules():
    doc = build("0.1.0")
    assert check(doc) == []
    ops = {op["operationId"]: (path, op) for path, item in doc["paths"].items() for op in item.values()}
    assert len(ops) == 38 and doc["info"]["version"] == "0.1.0" and "x-legacy-service" not in doc
    path, op = ops["t1Search"]
    assert path == "/v1/insight/raw/search" and "context_id" in op["requestBody"]["content"]["application/json"]["schema"]["properties"]
    assert op["x-agent-platform"] == dict(toolId="t1_search", sideEffect=False, cacheable=True, timeoutMs=10000, planOnly=False)
    assert ops["insightClose"][1]["x-agent-platform"]["planOnly"] is True
    names = [p["name"] for p in ops["t6ProposeFinding"][1]["parameters"]]
    assert names == ["gs-user-id", "idempotency-key"]
    for _, (p, o) in ops.items():
        assert '"description": ""' not in json.dumps(o)


def test_record_coverage_sees_query_ids_across_two_services(built):
    """H1: T1 on instance 1, nothing_found on instance 2, sharded traces."""
    cfg, _ = built
    a = Service(cfg, allowed_users={USER}, llm=MockProvider({}))
    b = Service(cfg, allowed_users={USER}, llm=MockProvider({}))
    fac = post(a, "t1_facets", dict(area="govt_tax", by="msg_type", _step="investigator"))
    q = fac["query_id"]
    found = post(a, "t1_search", dict(area="govt_tax", limit=3, _step="investigator"))["items"]
    post(a, "t1_get", dict(ids=[i["id"] for i in found], _step="investigator"))      # read in full on instance 1
    dismissed = [dict(id=i["id"], reason="informational") for i in found]
    out = post(b, "record_coverage", dict(area="govt_tax", status="nothing_found", query_ids=[q], dismissed=dismissed,
                                          _step="investigator"))
    assert out.get("error") is None and out.get("recorded") is True
