"""H5–H12 tests that the handover lists, on TEST01."""
import json
import re

from smart_human.agent.core.assets import Assets
from smart_human.agent.llm.agent_loop import run_agent
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.tools.t3_calc.registry import CALCS
from smart_human.agent.tools.t4_reference import source_type, verify_support
from smart_human.agent.tools.t6_propose import FINDING
from tests.agent.conftest import call
from tests.agent.test_service import USER, built, post  # noqa: F401  (built is a pytest fixture)
from tests.agent.test_t4 import ref_ctx

EXAMPLE = dict(area="bank_bounces", subject="Example Bank", kind="fix", person="holder", depth="D2",
               title="Your loan EMI has bounced in each of the last three months",
               claims=[dict(text="The ₹4,350 EMI bounced in June, July and August.", type="derived",
                            support=["count:7", "sms:ab12cd34ef56"], as_of="2026-08-06", strength="is"),
                       dict(text="Each bounce added ₹472 in charges.", type="data",
                            support=["sms:ab12cd34ef56"], as_of="2026-08-06", strength="is")],
               action="Keep ₹4,350 in the account a day before the EMI date, or ask the lender to move the EMI date to after your salary day.",
               produced_by="phase1")


def test_limits_investigator(ctx):
    lim = ctx.limits("investigator")
    assert lim["max_tool_calls"] == 250
    assert float(lim.get("max_usd") or lim.get("max_cost_usd")) == 8.0


def test_prompt_renders_our_tool_names():
    text, meta = Assets().prompt("investigator")
    assert "`t1_facets`" in text and "`raw_facets`" not in text
    assert "`insight_finish`" in text
    names = set(re.findall(r"`([a-z][a-z0-9_]*)`", text))
    tools = set(Assets().json("roles.toml")["investigator"]["tools"])
    calcs = set(CALCS)
    skip = {"has_signal", "partial", "unmapped", "total_matched", "msg_type", "sender_type", "area", "entity",
            "counterparty", "query_ids", "no_d4_reason", "no_opportunity_reason", "howto", "fact", "calc", "ref",
            "count", "chk", "txn", "nothing_found", "not_enough_data", "expert_questions", "money_at_stake",
            "page_only", "finding_ids", "must_read", "sources", "next_offset", "use_existing", "as_of",
            "not_supported", "ask_user", "evidence_ids", "all_areas", "finding_id"}
    for n in names:
        if n in skip or n.startswith("phase"):
            continue
        if "_" in n or n in tools or n in calcs:
            assert n in tools or n in calcs or n in skip, n


def test_brief_sizes_and_group(ctx):
    brief = call(ctx, "insight_investigator_brief")
    slim = {k: brief[k] for k in ("run_context", "area_map", "checker_findings")}
    assert len(json.dumps(slim, default=str).encode()) < 24 * 1024
    assert len(json.dumps(brief, default=str).encode()) < 64 * 1024
    assert brief.get("must_read")
    cred = call(ctx, "insight_investigator_brief", group="credit")
    areas = {e["area"] for e in cred["area_map"]["areas"]}
    assert "unmapped" in areas
    assert all(e.get("group") in ("credit", None) or e["area"] == "unmapped" for e in cred["area_map"]["areas"])


def test_area_brief_credit_group(ctx):
    from smart_human.agent.core.assets import AREAS
    want = {a["id"] for a in ctx.assets.json(AREAS)["areas"] if a["group"] == "credit"}
    brief = call(ctx, "insight_area_brief", group="credit")
    got = {a["area"] for a in brief["areas"]} | set(brief.get("no_data_areas") or [])
    assert got == want or got <= want | {"unmapped"}


def test_example_finding_schema_and_t6(ctx):
    for k in ("area", "subject", "person", "depth", "title", "claims", "produced_by"):
        assert k in EXAMPLE
    # schema accepts the prompt shape: action string, produced_by string, kind free
    assert "kind" in FINDING
    bills = [i["id"] for i in call(ctx, "t1_search", text_any=["house id"], limit=50)["items"]]
    cnt = call(ctx, "t1_count", definition="house tax bills", text_any=["house id"])
    f = dict(EXAMPLE, area="govt_tax", subject="Lucknow Nagar Nigam",
             claims=[dict(text="There were 12 house tax bills; the amount went from ₹5,008 to ₹5,354.", type="data",
                          support=[bills[0], bills[-1], cnt["count_id"]], as_of=ctx.run.data_cutoff)])
    r = call(ctx, "t6_propose_finding", **f)
    assert r["status"] == "proposed", r
    stored = ctx.rows("findings.jsonl")[-1]
    assert stored["produced_by"]["phase"] == "1" and isinstance(stored["action"], dict)


def test_money_amount_must_be_in_calc(ctx):
    calc = call(ctx, "t3_calc", name="sum_evidence", inputs=json.dumps(dict(filter=dict(payee_type="hospital"))))
    bills = [i["id"] for i in call(ctx, "t1_search", text_any=["house id"], limit=5)["items"]]
    cnt = call(ctx, "t1_count", definition="house tax", text_any=["house id"])
    f = dict(area="govt_tax", subject="Lucknow Nagar Nigam", person="holder", depth="D1", title="t",
             claims=[dict(text="There were 12 house tax bills.", type="data", support=[bills[0], cnt["count_id"]],
                          as_of=ctx.run.data_cutoff)],
             produced_by="phase1", money_at_stake=dict(amount=calc["result"]["total"] + 50, source=calc["calc_id"]))
    r = call(ctx, "t6_propose_finding", **f)
    assert r["status"] == "rejected" and 4 in r["checks_failed"]


def test_action_string_unknown_howto(ctx):
    bills = [i["id"] for i in call(ctx, "t1_search", text_any=["house id"], limit=5)["items"]]
    cnt = call(ctx, "t1_count", definition="house tax", text_any=["house id"])
    f = dict(area="govt_tax", subject="Lucknow Nagar Nigam", person="holder", depth="D1", title="t",
             claims=[dict(text="There were 12 house tax bills.", type="data", support=[bills[0], cnt["count_id"]],
                          as_of=ctx.run.data_cutoff)],
             produced_by="phase1", action="Do the thing howto:does_not_exist")
    r = call(ctx, "t6_propose_finding", **f)
    assert 8 in r["checks_failed"]


def test_source_types(ctx):
    assert source_type(ctx, "rbi.org.in", None) == "government"
    assert source_type(ctx, "x.gov.in", None) == "government"


def test_institution_fixture(make_ctx, tmp_path):
    p = tmp_path / "keys.jsonl"
    rows = [dict(key_kind="name", key="Example Bank", inst_id="exb", status="certain"),
            dict(key_kind="brand", key="ExBank", inst_id="exb", status="certain"),
            dict(key_kind="email_domain", key="exbank.test", inst_id="exb", status="certain"),
            dict(key_kind="name", key="Uncertain Co", inst_id="unc", status="uncertain"),
            dict(key_kind="email_domain", key="unc.test", inst_id="unc", status="uncertain")]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    ctx = make_ctx()
    ctx.cfg.institution_keys = str(p)
    ctx.state.pop("_inst_index", None)
    assert source_type(ctx, "mail.exbank.test", "Example Bank") == "institution"
    assert source_type(ctx, "mail.exbank.test", "Other Co") == "aggregator"
    assert source_type(ctx, "unc.test", "Uncertain Co") == "aggregator"


def test_verify_support_json_and_free_text(make_ctx):
    ctx = ref_ctx(make_ctx, "yes")
    r = call(ctx, "t4_lookup", question="What is the PMJJBY premium and cover?", kind="rule")
    text, _ = ctx.assets.prompt("verify_support")
    assert "{claim}" in text and "{quote}" in text
    v = verify_support(ctx, [r["ref_id"] + "#s1"], "PMJJBY costs ₹436 a year")
    assert v[r["ref_id"] + "#s1"]["verdict"] == "yes"
    ctx.llm.script["verify_support"] = [[{"text": "not json at all"}]]
    ctx.llm.pos = {}
    ctx.shared.put_json  # cache may hold previous; use a different claim
    v = verify_support(ctx, [r["ref_id"] + "#s1"], "something else entirely")
    assert v[r["ref_id"] + "#s1"]["verdict"] == "unchecked"


def test_cost_limit_stops_loop(make_ctx):
    ctx = make_ctx()

    class Costly(MockProvider):
        def generate(self, *a, **k):
            r = super().generate(*a, **k)
            r.cost = 9.0
            return r
    ctx.llm = Costly({"investigator": [[{"calls": [{"name": "t1_facets", "args": {"by": "source"}}]}, {"text": "x"}]]})
    res = run_agent(ctx, "investigator", "go")
    assert res.stopped == "limit:cost"


def _read_some(ctx, area):
    """Read three of the area's items in full and dismiss them: what nothing_found now asks for."""
    found = call(ctx, "t1_search", area=area, limit=3)["items"]
    if found:
        call(ctx, "t1_get", ids=[i["id"] for i in found])
    return [dict(id=i["id"], reason="informational") for i in found]


def test_weak_check_and_finish(ctx):
    bad = call(ctx, "t1_search", text_any=["unrelated-word-xyz"], limit=5)
    junk = call(ctx, "record_coverage", area="govt_tax", status='nothing_found}\u200b', query_ids=[bad["query_id"]])
    assert junk.get("error") != "bad_input" or "status must be one of" not in (junk.get("reason") or "")
    r = call(ctx, "record_coverage", area="govt_tax", status="nothing_found", query_ids=[bad["query_id"]])
    assert r["error"] == "weak_check"
    good = call(ctx, "t1_facets", area="govt_tax", by="msg_type")
    refused = call(ctx, "record_coverage", area="govt_tax", status="not_enough_data")
    assert refused["error"] == "bad_input"
    unread = call(ctx, "record_coverage", area="govt_tax", status="nothing_found", query_ids=[good["query_id"]])
    assert unread["error"] == "not_read" and "t1_get" in unread["reason"]          # closed without reading anything
    ok = call(ctx, "record_coverage", area="govt_tax", status="nothing_found", query_ids=[good["query_id"]],
              dismissed=_read_some(ctx, "govt_tax"))
    assert ok.get("recorded") is True
    fin = call(ctx, "insight_finish")
    assert fin.get("finish_status") == "rejected" or fin.get("status") == "rejected" or (
        isinstance(fin.get("status"), dict) and fin.get("finish_status") == "rejected")
    assert fin.get("findings") == len(ctx.rows("findings.jsonl"))
    # cover remaining has_signal areas and run phase 4 calcs
    am = ctx.get("area_map.json")
    for e in am["areas"]:
        if e.get("status") == "has_signal" or e.get("has_signal"):
            fac = call(ctx, "t1_facets", area=e["area"], by="msg_type")
            call(ctx, "record_coverage", area=e["area"], status="nothing_found", query_ids=[fac["query_id"]],
                 dismissed=_read_some(ctx, e["area"]))
    failed = call(ctx, "t3_calc", name="loan_flow", inputs=json.dumps({"filter": {"is_lender": True}}))
    assert failed.get("error") == "bad_input"
    fin_failed = call(ctx, "insight_finish", no_d4_reason="fixture has no D4", no_opportunity_reason="fixture")
    assert "phase 4" in " ".join((fin_failed.get("gates_failed") or []))
    empty = call(ctx, "record_coverage", area="govt_tax", status="findings")
    assert empty.get("error") == "missing_input"
    call(ctx, "t3_calc", name="loan_flow", inputs=json.dumps({"from": "2026-09", "to": "2026-09"}))
    call(ctx, "t3_calc", name="cash_calendar", inputs=json.dumps({"month": "2026-10"}))
    call(ctx, "t1_search", sources=["bureau"], limit=5)
    page = call(ctx, "t2_profile_page")
    for heading in page.get("truncated") or []:
        opened = call(ctx, "t2_profile_page", section=heading)
        assert not opened.get("error"), opened
    fin = call(ctx, "insight_finish", no_d4_reason="fixture has no D4", no_opportunity_reason="fixture")
    assert fin.get("finish_status") == "finished" or fin.get("status") == "finished" or (
        isinstance(fin.get("status"), dict) and fin.get("finish_status") == "finished")
    g = call(ctx, "insight_finish", scope="group:credit")
    assert "phase 4" not in " ".join((g.get("gates_failed") or []))


def test_status_line_roles(built):
    from smart_human.agent.llm.mock import MockProvider
    from smart_human.agent.service.contexts import Service
    from tests.agent.test_service import USER, post
    cfg, _ = built
    svc = Service(cfg, allowed_users={USER}, llm=MockProvider({}))
    inv = post(svc, "t1_facets", dict(by="source", _step="investigator"))
    assert isinstance(inv.get("status"), dict) and "calls_used" in inv["status"]
    aud = post(svc, "t1_facets", dict(by="source", _step="auditor"))
    assert not isinstance(aud.get("status"), dict)


def test_placeholders_remaining(ctx):
    ph = {p["file"] for p in ctx.assets.placeholders}
    want = {"prompts/auditor.md", "prompts/writer.md", "limits_local.toml", "institution_keys_v1.jsonl",
            "howto_v1.json", "label_crosswalk_v1.json", "area_rules_sources_v1.json", "institution_website_domains"}
    assert want <= ph
    from smart_human.agent.tools.insight import send
    sent = send(ctx, {})
    assert sent.get("status") == "blocked"
    named = set(sent.get("placeholders") or [])
    assert want <= named


def test_worker_start_and_resume(built, tmp_path):
    from smart_human.agent.service.contexts import Service
    from smart_human.api import agent_worker
    from tests.agent.test_service import USER, post
    cfg, cid = built
    cfg.extra["tasks"] = []
    cfg.extra["review_requests"] = []
    cfg.extra["investigator_mode"] = "single"     # this test drives the one-conversation transcript
    svc = Service(cfg, allowed_users={USER}, llm=MockProvider({}))
    out = post(svc, "insight_investigate_start")
    assert out["job"] == "queued" and cfg.extra["tasks"]
    again = post(svc, "insight_investigate_start")
    assert again.get("error") == "already_investigating"
    agent_worker.configure(svc)
    ctx = svc.context(USER, cid)
    ctx.put("investigator_transcript.json", dict(
        messages=[dict(role="user", text="bundle"), dict(role="model", text="", calls=[dict(name="t1_facets", args=dict(by="source"))])],
        tool_calls=1, cost=0, tokens=0, stopped=None))
    first = agent_worker.run_investigate(svc, USER, cid)
    assert first["status"] == "ok" and cfg.extra["review_requests"]
    stored = svc.context(USER, cid).get("investigator_transcript.json")
    assert stored and stored.get("messages")
    # a retry after the session finished does not wipe the stored transcript
    n = len(svc.context(USER, cid).trace.read())
    agent_worker.run_investigate(svc, USER, cid)
    assert len(svc.context(USER, cid).trace.read()) >= n
    # unfinished transcript is resumed: the next generate sees more than the first user message
    ctx = svc.context(USER, cid)
    ctx.put("investigator_transcript.json", dict(
        messages=[dict(role="user", text="bundle"),
                  dict(role="model", text="", calls=[dict(id="c0", name="t1_facets", args=dict(by="source"))]),
                  dict(role="tool", results=[dict(name="t1_facets", result=dict(ok=True))])],
        tool_calls=1, cost=0, tokens=0, stopped=None))
    llm = MockProvider({})
    svc.llm = llm
    ctx.llm = llm
    from smart_human.agent.steps import s05_investigator
    s05_investigator.run(ctx)
    assert llm.calls and len(llm.calls[0]["messages"]) > 1


def test_investigate_task_is_signed_named_and_idempotent(monkeypatch):
    from google.api_core.exceptions import AlreadyExists
    from google.cloud import tasks_v2
    from smart_human.agent.context import AgentConfig
    from smart_human.agent.worker_tasks import enqueue_investigate, task_id

    created = []

    class FakeClient:
        def create_task(self, parent, task):
            if any(t["name"] == task["name"] for t in created):
                raise AlreadyExists("task exists")
            created.append(dict(task, parent=parent))

    monkeypatch.setattr(tasks_v2, "CloudTasksClient", FakeClient)
    cfg = AgentConfig(
        worker_url="https://smart-human-agent-worker-lvtccjnlha-el.a.run.app/v1/insight-worker/investigate",
        tasks_queue="projects/goodscore-stage/locations/asia-south1/queues/smart-human-insight",
        tasks_sa="102679378158-compute@developer.gserviceaccount.com",
    )
    body = dict(context_id="rTESTCONTEXT", user="TEST01")
    enqueue_investigate(cfg, body)
    enqueue_investigate(cfg, body)
    assert len(created) == 1
    task = created[0]
    assert task["name"] == f"{cfg.tasks_queue}/tasks/{task_id('rTESTCONTEXT')}"
    oidc = task["http_request"]["oidc_token"]
    assert oidc["service_account_email"] == cfg.tasks_sa
    assert oidc["audience"] == "https://smart-human-agent-worker-lvtccjnlha-el.a.run.app"


def test_from_settings_puts_platform_api_where_the_worker_reads_it(monkeypatch):
    from smart_human.agent.context import AgentConfig
    from smart_human.config import Settings

    cfg = AgentConfig.from_settings(Settings.load("staging"))
    assert cfg.extra.get("platform_api") == "https://agent-platform-api.stage.goodscore.io"


def test_review_waits_for_the_last_audit_verdict(built):
    from smart_human.agent.service import active
    from smart_human.agent.service.contexts import Service
    from smart_human.agent.tools.insight import _coverage_by_area, review_when_audited
    from tests.agent.test_service import USER
    cfg, cid = built
    cfg.extra["review_requests"] = []
    svc = Service(cfg, allowed_users={USER}, llm=MockProvider({}))
    ctx = svc.context(USER, cid)
    active.set_status(ctx.runs, USER, cid, "ready")
    ctx.append("findings.jsonl", dict(finding_id="find:t/1", area="credit_overdue", status="proposed"))
    ctx.append("findings.jsonl", dict(finding_id="find:t/2", area="telecom", status="proposed"))
    assert review_when_audited(ctx) is None and not cfg.extra["review_requests"]
    ctx.replace_row("findings.jsonl", dict(finding_id="find:t/1", area="credit_overdue", status="proposed", verification=dict(verdict="fix")))
    assert review_when_audited(ctx) is None
    ctx.replace_row("findings.jsonl", dict(finding_id="find:t/2", area="telecom", status="passed", verification=dict(verdict="pass")))
    assert review_when_audited(ctx)["intent"] == "insight_review"
    assert cfg.extra["review_requests"][0]["requestId"] == f"{cid}:review"
    # a finding closes its area even with no coverage row; a removed one does not
    cov = _coverage_by_area(ctx)
    assert cov["telecom"]["status"] == "finding" and cov["credit_overdue"]["status"] == "finding"
    ctx.replace_row("findings.jsonl", dict(finding_id="find:t/2", area="telecom", status="removed"))
    assert "telecom" not in _coverage_by_area(ctx)
    # once the run is in review, a later verdict does not ask again
    active.set_status(ctx.runs, USER, cid, "in_review")
    cfg.extra["review_requests"].clear()
    assert review_when_audited(ctx) is None


def test_empty_partial_areas_are_closed_by_code(built):
    from smart_human.agent.service.contexts import Service
    from smart_human.agent.tools.insight import _coverage_by_area
    from tests.agent.test_service import USER
    cfg, cid = built
    ctx = Service(cfg, allowed_users={USER}, llm=MockProvider({})).context(USER, cid)
    am = ctx.get("area_map.json")
    am["areas"].append(dict(area="zz_empty", status="partial", evidence_count=0))
    am["areas"].append(dict(area="zz_items", status="partial", evidence_count=3))
    ctx.put("area_map.json", am)
    cov = _coverage_by_area(ctx)
    assert cov["zz_empty"]["status"] == "not_enough_data"
    assert "zz_items" not in cov


def test_hunches_map_onto_our_areas():
    from smart_human.agent.core.assets import AREAS, Assets
    a = Assets()
    ours = {x["id"] for x in a.json(AREAS)["areas"]}
    rows = a.json("hunches_v1.json")["hunches"]
    assert len(rows) == 231 and all(h["area"] in ours for h in rows)
    assert all(h.get("question") and h.get("kills") is not None for h in rows)
    assert "hunches_v1.json" in [p["file"] for p in a.placeholders]   # proposed until reviewed: sending stays blocked


def test_review_sheet_flags_the_known_pricing_errors(tmp_path):
    from smart_human.agent.eval_review import sheet
    run = tmp_path / "run"
    (run / "calc").mkdir(parents=True)
    (run / "run.json").write_text(json.dumps(dict(run_id="rX", data_cutoff="2026-11-04", send_date="2026-12-22")))
    (run / "calc" / "1.json").write_text(json.dumps(dict(calculator="sum_evidence")))
    (run / "calc" / "2.json").write_text(json.dumps(dict(calculator="rate_cut_saving")))
    rows = [dict(finding_id="find:a/1", kind="switch", money_at_stake=dict(amount=9, period="year", source="calc:rX/1"),
                 claims=[dict(text="Spent at a pharmacy.", as_of="2026-05-01")]),
            dict(finding_id="find:a/2", kind="switch", money_at_stake=dict(amount=9, period="year", source="calc:rX/2"),
                 claims=[dict(text="As of 2 Nov the rate is 9.35%.", as_of="2026-11-02")]),
            dict(finding_id="find:a/3", kind="avoid", money_at_stake=dict(amount=9, period="once", source="sms:abc"))]
    (run / "findings.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    text, counts = sheet(str(run))
    assert counts == {"money_x12": 1, "spend_as_saving": 1, "stale_today": 1, "no_calc": 1}
    assert "find:a/2 |" in text


def test_close_counts_a_finding_as_area_coverage(tmp_path, test01):
    from smart_human.agent.tools.insight import close
    from tests.agent.conftest import build_ctx
    from tests.agent.test_h14_runtime import _propose
    ctx = build_ctx(tmp_path, test01, steps=(0, 1, 2, 3, 4))
    _propose(ctx)
    close(ctx, {})
    uncovered = [d["item"] for d in ctx.run.didnt_finish if str(d.get("item") or "").startswith("area:")]
    assert "area:govt_tax" not in uncovered
