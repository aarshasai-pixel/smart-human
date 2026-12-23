"""W2-01 run prep acceptance tests, on TEST01 (made-up). 13WF versions are skipped until a dev user is approved."""
import json
import os
import re

import pytest

from tests.agent.conftest import build_ctx, call

NINE_DIGITS = re.compile(r"(?<![\w.])\d{9,}(?![\w])")


def lines(ctx, section=None):
    return [l for l in ctx.get("current_state.json")["lines"] if section is None or l["section"] == section]


def test_clock_and_stale(ctx, expected):
    """Test 2 on TEST01: the cut-off is the newest item across all sources (email, 4 Nov), not the SMS end; SMS is stale."""
    assert ctx.run.data_cutoff == expected["cutoff"]
    fresh = {f["source"]: f for f in ctx.run.source_freshness}
    assert fresh["sms"]["newest"] == expected["sms_end"] and fresh["sms"]["stale"]
    assert not fresh["bureau"]["stale"]
    assert any("SMS ends" in l["text"] and "not evidence" in l["text"] for l in lines(ctx, "data warnings"))


def test_cutoff_capped_at_start(make_ctx):
    ctx = make_ctx(steps=())
    ctx.run.started_at = "2026-10-01T00:00:00+00:00"
    from smart_human.agent.orchestrator import run_step
    from smart_human.agent.steps import registry
    run_step(ctx, registry.by_ref(1))
    assert ctx.run.data_cutoff <= "2026-10-01"
    assert all(i["event_date"] <= "2026-10-01" for i in call(ctx, "t1_search", sort="date_desc", limit=3)["items"])


def test_rerun_is_identical(tmp_path, test01):
    """Test 1: two runs on the same input give the same IDs, CurrentState and prep report."""
    a = build_ctx(tmp_path / "a", test01)
    b = build_ctx(tmp_path / "b", test01)
    strip = lambda r: {k: v for k, v in r.items() if k not in ("started_at", "send_date")}
    assert a.get("current_state.json") == b.get("current_state.json")
    assert strip(a.get("prep_report.json")) == strip(b.get("prep_report.json"))
    ids = lambda c: [r[0] for r in c.t1.db.execute("select id from items order by id")]
    assert ids(a) == ids(b)
    assert a.get("area_map.json") == b.get("area_map.json")   # W2-02 test 5


def test_closed_recently_and_about_to_close(ctx):
    """Test 3: a loan closed with a no-dues letter shows under closed recently; <= 2 EMIs left shows too."""
    closed = lines(ctx, "loans: closed recently")
    assert any("5521" in l["text"] and l["source"].startswith("bureau:") for l in closed)
    assert any(l["source"].startswith("doc:") for l in closed)
    assert len([l for l in closed if l["source"].startswith("doc:")]) == 1    # one line per document, not per page
    assert any("2953" in l["text"] for l in lines(ctx, "loans: about to close"))
    assert all(l["source"] and l["as_of"] for l in lines(ctx))


def test_no_bureau(make_ctx, copy_user):
    """Test 4: no bureau report -> run completes, missing_sources says so, CurrentState shows it, credit areas partial."""
    d = copy_user("nobureau")
    os.remove(os.path.join(d, "n8", "bureau.json"))
    ctx = make_ctx(folder=d)
    assert any(m["reason"] == "no bureau report" for m in ctx.run.missing_sources)
    assert any("no bureau report" in l["text"] for l in lines(ctx, "data warnings"))
    am = {e["area"]: e for e in ctx.get("area_map.json")["areas"]}
    assert am["credit_overdue"]["status"] == "partial" and am["report_error"]["status"] == "partial"


def test_no_profile(make_ctx, copy_user):
    d = copy_user("noprofile")
    os.remove(os.path.join(d, "n9", "profile_v1.1.json"))
    ctx = make_ctx(folder=d)
    assert any(m["reason"] == "page only" for m in ctx.run.missing_sources), "the page is still there"
    outline = call(ctx, "t2_outline")
    assert outline.get("error") == "page_only" and "t2_profile_page" in outline.get("reason", "")
    brief = call(ctx, "insight_investigator_brief")
    assert brief.get("profile_mode") == "page_only" and "t2_profile_page" in (brief.get("profile_how") or "")
    assert ctx.tools.call(ctx, "insight_load_profile", {}, role="investigator").get("page_only")
    os.remove(os.path.join(d, "n9", "profile_v1.1.md"))
    ctx = make_ctx(folder=d)
    assert any(m["reason"] == "no profile" for m in ctx.run.missing_sources)


def test_locked_pdf(ctx):
    """Test 5: a locked PDF is listed by file hash and sender."""
    m = [x for x in ctx.run.missing_sources if x["reason"] == "locked PDF"]
    assert m and m[0]["file_hash"] == "ffee00112233aabb" and m[0]["sender"]


def test_nothing_unmasked(ctx, expected):
    """Test 6: no phone number, 9+ digit number or private name anywhere in the run's outputs."""
    root = ctx.runs.path(ctx.key(""))
    blobs = []
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f.endswith((".json", ".jsonl", ".txt")):
                blobs.append(open(os.path.join(dp, f), encoding="utf-8").read())
    blobs.append(json.dumps([dict(r) for r in ctx.t1.db.execute("select text, subject, counterparty, extra from items")]))
    text = "\n".join(blobs)
    assert not NINE_DIGITS.search(text), NINE_DIGITS.search(text).group(0)
    for n in expected["names"]:
        assert n not in text


@pytest.mark.skip(reason="needs dev user 13WF (made-up data only until approved)")
def test_13wf_cutoff_and_stale():
    """W2-01 test 2 on 13WF. Note: its SMS end (17 Oct) is 18 days before 4 Nov, under the 21-day rule: see the report."""
