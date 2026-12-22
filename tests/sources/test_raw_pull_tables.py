"""The two table readers in sources/raw_pull.py, on made-up rows (no BigQuery, no GCS)."""
import json
import os

from smart_human.sources import raw_pull as R


def fake_bq(rows_by_table):
    def q(project, sql, params, timeout_ms=0):
        for table, (names, rows) in rows_by_table.items():
            if f"`{table}`" in sql:
                return names, rows
        raise AssertionError(sql)
    return q


def pull(tmp_path, **kw):
    return R.Pull(user="TESTU", received="2026-12-22", users=str(tmp_path / "users"), sms_table="p.d.sms", bq_project="p",
                  sms_start="2026-01-01 00:00:00", sms_end="2027-01-01 00:00:00", no_sms=True, **kw)


def test_emails_table_with_attachments(tmp_path, monkeypatch):
    att = tmp_path / "att"
    (att / "m1").mkdir(parents=True)
    (att / "m1" / "statement.pdf").write_bytes(b"%PDF-1.4 made up")
    (att / "orphan").mkdir()
    names = ["gmail_message_id", "internal_date", "from_email", "to_email", "subject", "body_text", "snippet", "thread_id", "label_ids"]
    rows = [["m1", "1.7734556E9", "Bank <alerts@bank.example>", "Test User <test.user@example.com>", "Your statement",
             "Your statement for March is attached. Made-up text long enough.", None, "t1", "INBOX"],
            ["m2", "1.7735556E9", "shop@shop.example", "test.user@example.com", "Order", None, "short", "t2", "INBOX"],
            ["m2", "1.7735556E9", "shop@shop.example", "test.user@example.com", "Order", None, "short", "t2", "INBOX"],
            ["m3", None, "x@x.example", "test.user@example.com", "No date", "body", None, "t3", None]]
    monkeypatch.setattr(R, "bq_query", fake_bq({"p.d.gmail": (names, rows)}))
    out = tmp_path / "users" / "TESTU"
    out.mkdir(parents=True)
    a = pull(tmp_path, emails_table="p.d.gmail", attachments=str(att), no_api=True)
    rep, atts = R.read_emails_table(a, str(out))
    assert rep["rows"] == 2 and rep["adds_up"] and rep["dropped"] == {"no_or_repeated_id": 1, "no_date": 1}
    assert rep["mailbox_known"] and rep["little_text_kept"] == 1
    em = [json.loads(l) for l in open(out / "emails.jsonl")]
    assert em[0]["attachments"] == ["statement.pdf"] and em[0]["ts_iso"].endswith("+05:30")
    assert em[0]["delivered_to"][0]["address"] == "test.user@example.com"
    assert atts["parts_in_emails"] == 1 and atts["folders_without_email"] == 1
    assert (out / "attachments" / "m1" / "statement.pdf").exists()


def test_api_bundle_writes_the_same_files_and_never_calls_apis(tmp_path, monkeypatch):
    names = ["fetched_at"] + list(R.BUNDLE_FILES)
    vals = {c: None for c in R.BUNDLE_FILES}
    vals["credit_report"] = json.dumps({"status": True, "data": {"made_up": 1}})
    vals["prefetched_bill"] = json.dumps({"status": False, "data": None})
    monkeypatch.setattr(R, "bq_query", fake_bq({"p.d.bundle": (names, [["1.77E9"] + [vals[c] for c in R.BUNDLE_FILES]])}))
    monkeypatch.setattr(R, "http", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no API call with api_table")))
    a = pull(tmp_path, api_table="p.d.bundle")
    R.collect(a)
    d = tmp_path / "users" / "TESTU" / "chat_api_2026-12-22"
    assert (d / "credit_report.json").exists() and not (d / "bills.json").exists()
    rep = json.load(open(tmp_path / "users" / "TESTU" / "import_report.json"))
    assert rep["sources"]["apis"] == "p.d.bundle" and rep["apis"]["ok"] == ["credit_report"] and rep["apis"]["failed"] == ["prefetched_bill"]


def test_api_bundle_without_a_row_is_reported_not_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "bq_query", fake_bq({"p.d.bundle": (["fetched_at"], [])}))
    a = pull(tmp_path, api_table="p.d.bundle")
    line = R.collect(a)
    rep = json.load(open(tmp_path / "users" / "TESTU" / "import_report.json"))
    assert rep["apis"]["row"] is False and "errors" not in rep and "TESTU" in line


def test_facts_api_rejects_a_table_name_that_is_not_one(monkeypatch):
    from smart_human.api import facts
    assert facts.TABLE.match("goodscore-stage.goodscore_poc.gmail_messages")
    assert not facts.TABLE.match("x`; drop table y; --")
    assert not facts.TABLE.match("dataset.table")
