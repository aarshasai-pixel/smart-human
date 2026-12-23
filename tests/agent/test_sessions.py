"""The investigator in sessions (one conversation per area group, then unmapped, then closing); profile lines cited as
page:<key>#L<n>; nothing_found only after reading items; credit-report and app items tagged as the holder's."""
import json

from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.steps import s05_investigator as s5
from smart_human.agent.tools.resolve import resolve
from tests.agent.conftest import call
from tests.agent.test_t6 import house_tax, propose


def test_plan_groups_then_unmapped_then_closing(ctx):
    p = s5.plan(ctx)
    names = [n for n, _, _ in p]
    assert names[0] == "credit" and names[-1] == "closing" and names[-2] == "unmapped"
    assert len(names) == len(set(names))
    for name, scope, areas in p[:-1]:
        assert scope == f"group:{name}" and areas
    groups = [n for n in names if n not in ("unmapped", "closing")]
    am = ctx.get("area_map.json")
    with_signal = {e["area"] for e in am["areas"] if s5._has_signal(e) and e["area"] != "unmapped"}
    assert {a for _, _, areas in p[:-2] for a in areas} == with_signal       # every area with signal is in one group
    assert len(groups) == len({e.get("group") for e in am["areas"] if e["area"] in with_signal})


def test_session_bundle_has_numbered_profile_and_its_areas(ctx):
    name, scope, areas = s5.plan(ctx)[0]
    b = json.loads(s5.session_text(ctx, name, scope, areas))
    assert b["session"]["scope"] == scope and f'scope="{scope}"' in b["session"]["finish"]
    assert b["session"]["phase"] == "propose"
    assert {e["area"] for e in b["areas"]} == set(areas)
    assert {e["area"] for e in b["all_areas"]} == {e["area"] for e in ctx.get("area_map.json")["areas"]}
    assert b["profile"]["sections"], "credit session gets the profile sections that match its keywords"
    first = b["profile"]["sections"][0]
    assert first["text"].startswith("L1| ")
    assert any(e.get("tool") == "session:profile" for e in ctx.trace.read())
    closing = json.loads(s5.session_text(ctx, "closing", "", None))
    assert closing["session"]["name"] == "closing" and closing["area_summary"]


def _finisher(seen):
    """A model that reads its bundle and calls insight_finish for its scope, then stops."""
    def turn(messages):
        if len(messages) == 1:
            b = json.loads(messages[0]["text"])
            seen.append(b["session"]["name"])
            scope = b["session"].get("scope")
            return {"calls": [{"name": "insight_finish", "args": {"scope": scope} if scope else {}}]}
        return {"text": "done"}
    return turn


def test_sessions_run_each_group_and_resume(tmp_path, test01):
    from tests.agent.conftest import build_ctx
    seen = []
    ctx = build_ctx(tmp_path, test01, steps=(0, 1, 2, 3, 4), script={"investigator": _finisher(seen)})
    s5.run(ctx)
    out = ctx.get("investigator_sessions.json")
    assert out["mode"] == "sessions"
    names = [n for n, _, _ in s5.plan(ctx)]
    assert [r["session"] for r in out["sessions"]] == names
    assert seen == names
    for n in names:
        assert ctx.get(f"investigator/{n}.json")["messages"]
    starts = [e for e in ctx.trace.read() if e.get("tool") == "session:start"]
    assert [e["detail"]["session"] for e in starts] == names
    # a retried task skips the sessions that finished and resumes the one that was cut off
    assert all(r["stopped"] in s5.DONE for r in out["sessions"])
    t = ctx.get(f"investigator/{names[2]}.json")
    t["stopped"] = "limit:seconds"
    ctx.put(f"investigator/{names[2]}.json", t)
    seen.clear()
    s5.run(ctx)
    rows = ctx.get("investigator_sessions.json")["sessions"]
    assert [r.get("skipped") is None for r in rows] == [i == 2 for i in range(len(names))]
    assert seen == []                                                  # resumed from its transcript, not restarted
    assert len(ctx.get(f"investigator/{names[2]}.json")["messages"]) > len(t["messages"])


def test_single_mode_still_available(tmp_path, test01):
    from tests.agent.conftest import build_ctx
    ctx = build_ctx(tmp_path, test01, steps=(0, 1, 2, 3, 4), script={"investigator": [[{"text": "done"}]]})
    ctx.cfg.extra["investigator_mode"] = "single"
    s5.run(ctx)
    assert ctx.get("investigator_sessions.json")["mode"] == "single"
    assert ctx.get("investigator_transcript.json")


def test_profile_page_lines_are_numbered_and_resolve(ctx):
    p = call(ctx, "t2_profile_page", section="1")
    assert p["cite_as"] == "page:1#L<n>" and p["page"].startswith("L1| ")
    r = resolve(ctx, "page:1#L1")
    assert r["exists"] and r["record"]["section"] == "1" and r["text"].startswith("## 1")
    assert not resolve(ctx, "page:1#L9999")["exists"]
    outline = call(ctx, "t2_profile_page")
    assert outline.get("sections") and all("key" in s for s in outline["sections"])


def test_finding_can_cite_a_profile_line(ctx):
    call(ctx, "t2_profile_page", section="1")
    f = house_tax(ctx)
    f["claims"].append(dict(text="The profile has a coverage table.", type="data", support=["page:1#L3"], as_of=ctx.run.data_cutoff))
    r = propose(ctx, f)
    assert r["status"] == "proposed", r
    bad = house_tax(ctx, kind="fix", title="Another view")
    bad["claims"].append(dict(text="The profile has a coverage table.", type="data", support=["page:1#L9999"], as_of=ctx.run.data_cutoff))
    assert 2 in propose(ctx, bad)["checks_failed"]


def test_nothing_found_needs_items_read_with_reasons(ctx):
    fac = call(ctx, "t1_facets", area="govt_tax", by="msg_type")
    found = call(ctx, "t1_search", area="govt_tax", limit=3)["items"]
    ids = [i["id"] for i in found]
    r = call(ctx, "record_coverage", area="govt_tax", status="nothing_found", query_ids=[fac["query_id"]],
             dismissed=[dict(id=i, reason="informational") for i in ids])
    assert r["error"] == "not_read"                                   # listed, but never opened with t1_get
    call(ctx, "t1_get", ids=ids)
    r = call(ctx, "record_coverage", area="govt_tax", status="nothing_found", query_ids=[fac["query_id"]],
             dismissed=[dict(id=i, reason="looks fine") for i in ids])
    assert r["error"] == "not_read" and "reason" in r["reason"]        # reason not in the list
    r = call(ctx, "record_coverage", area="govt_tax", status="nothing_found", query_ids=[fac["query_id"]],
             dismissed=[dict(id=i, reason="informational") for i in ids])
    assert r.get("recorded") is True
    row = [c for c in ctx.rows("coverage.jsonl") if c["area"] == "govt_tax"][-1]
    assert [d["id"] for d in row["dismissed"]] == ids


def test_credit_report_and_app_items_are_the_holders(ctx):
    rows = list(ctx.t1.db.execute("select id, person from items where id like 'bureau:%' or id like 'app:%'"))
    assert rows and all(p == "holder" for _, p in rows)
