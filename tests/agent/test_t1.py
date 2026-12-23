"""T1 raw evidence query on TEST01 (T1 spec tests, on made-up data)."""
from tests.agent.conftest import call, ids_of


def test_facets_and_true_totals(ctx, expected):
    r = call(ctx, "t1_facets", by="sender_type")
    assert r["query_id"].startswith("q:TEST01:")
    by_sender = call(ctx, "t1_facets", by="sender")
    assert by_sender["by"] == "sender" and by_sender["values"]
    s = call(ctx, "t1_search", text_any=["house id"], limit=5)
    assert s["total_matched"] == expected["govt_tax_bills"]
    assert len(s["items"]) == 5 and s["next_cursor"]


def test_count_with_definition_and_distinct(ctx, expected):
    r = call(ctx, "t1_count", definition="ESIC messages", text_any=["esic"])
    assert r["count"] == expected["esic_messages"]
    m = call(ctx, "t1_count", definition="months with an ESIC message", text_any=["esic"], distinct_by="month")
    assert m["count"] == len(expected["esic_months"])
    assert m["count_id"].startswith("count:")
    assert call(ctx, "t1_count", text_any=["esic"])["error"] == "missing_input"


def test_masked_and_cutoff(ctx):
    items = call(ctx, "t1_search", text_any=["received from"], limit=10)["items"]
    assert items and all("9876543210" not in i["text"] and "Ravi" not in i["text"] for i in items)
    assert all(i["event_date"] <= ctx.run.data_cutoff for i in call(ctx, "t1_search", sort="date_desc", limit=5)["items"])


def test_get_and_unknown(ctx):
    ids = ids_of(ctx, text_any=["e-challan"])
    assert len(ids) == 3
    g = call(ctx, "t1_get", ids=ids + ["sms:TEST01:999999"])
    assert len(g["items"]) == 3 and g["not_found"] == ["sms:TEST01:999999"]


def test_area_filter_after_discovery(ctx, expected):
    r = call(ctx, "t1_count", definition="house tax items", area="govt_tax")
    assert r["count"] == expected["govt_tax_bills"]


def test_timeline(ctx, expected):
    r = call(ctx, "t1_timeline", bucket="month", text_any=["services are barred"])
    assert len(r["rows"]) == expected["wifi_barred_months"]


def test_role_guard(ctx):
    assert call(ctx, "t6_propose_finding", _role="auditor", area="x")["error"] == "not_allowed"


def test_unknown_filter_is_refused(ctx):
    bad = call(ctx, "t1_search", source="bureau", limit=5)
    assert bad["error"] == "bad_input" and "sources" in bad["reason"]
    ok = call(ctx, "t1_search", sources=["bureau"], limit=5)
    assert ok.get("error") is None and ok["total_matched"] >= 1
    texts = " ".join(i.get("text") or "" for i in ok["items"])
    assert "interest rate" in texts
