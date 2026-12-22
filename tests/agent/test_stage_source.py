"""Stage users (sources/stage.py): a user ID finds the profile page and the raw tables. Made-up rows only: BigQuery is a
fake, GCS is a local folder."""
import json
import os

import pytest

from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.orchestrator import make_context, run_step
from smart_human.agent.sources import open_source
from smart_human.agent.sources import stage as ST
from smart_human.agent.steps import registry
from smart_human.agent.trigger import TriggerError, build_context
from smart_human.sources import raw_pull as R
from tests.agent.conftest import config

USER = "STAGEU1"
HOLDER = "Asha Verma"          # made-up holder name: must never reach a tool result
CARD = "4111222233334444"      # made-up card number


def page():
    return (f"# Profile v1: user {USER}\n\nMade-up page for tests. Holder {HOLDER}, card {CARD}, phone 9876543210.\n\n"
            "## Persona\nSalaried, made up.\n\n## Loans and cards (credit report)\nOne made-up card.\n\n## Known gaps\nNone.\n")


def credit_report():
    acct = dict(accountName="MADEUP BANK", accountType="Credit Card", accountNumber="XXXX1111", accountStatus="Active",
                openDate="01-02-2024", currentBalance=12000, creditLimit=50000, overdueAmount=0,
                paymentHistory="Nov:2026,000/STD|Oct:2026,000/STD", dateReported="30-11-2026")
    return dict(status=True, data=dict(account=dict(otherAccounts=[acct], closedAccounts=[]), score="742", creditBureau="CIBIL",
                                       enquiryAccounts=[], lastUpdatedAt=dict(_seconds=1795000000, _nanoseconds=0)))


class FakeBQ:
    """Answers the stage queries from made-up rows and counts the calls."""

    def __init__(self):
        self.calls = []

    def __call__(self, project, sql, params, timeout_ms=0):
        self.calls.append(sql)
        if "p.d.sms" in sql:
            rows = [["u", "AD-MADEUP-S", "2026-11-01T10:00:00", None, "sms", "s1",
                     f"Dear {HOLDER}, Rs 2,000 spent on card XX1111 at SHOP. Avl limit Rs 36,000"],
                    ["u", "VM-MADEUP-S", "2026-11-03T09:00:00", None, "sms", "s2", "Your card payment of Rs 12,000 is due on 15-11-2026"]]
            if "COUNT(*)" in sql and "MIN(" not in sql:
                return ["n"], [["2"]]
            if "MIN(" in sql:
                return ["n", "a", "b"], [["2", "2026-11-01T10:00:00", "2026-11-03T09:00:00"]]
            return ["user_id", "sender_id", "sms_txn_timestamp_ist", "sms_read_timestamp_ist", "source", "message_id", "body"], rows
        if "p.d.gmail" in sql:
            if "COUNT(*)" in sql:
                return ["n", "a", "f", "l"], [["1", "0", "2026-11-05", "2026-11-05"]]
            names = ["gmail_message_id", "internal_date", "from_email", "to_email", "subject", "body_text", "snippet", "thread_id", "label_ids"]
            return names, [["m1", "1.7783E9", "Statements <alerts@mail.madeupbank.co.in>", f"{HOLDER} <asha@example.com>",
                            "Card statement", f"Dear {HOLDER}, your made-up statement total is Rs 12,000.", None, "t1", "INBOX"]]
        if "p.d.bundle" in sql:
            if "COUNT(*)" in sql:
                return ["n", "f"], [["1", "1.795E9"]]
            names = ["fetched_at"] + list(R.BUNDLE_FILES)
            vals = {c: None for c in R.BUNDLE_FILES}
            vals["credit_report"] = json.dumps(credit_report())
            vals["prefetched_bill"] = json.dumps(dict(status=True, data=[dict(accountHolderName=HOLDER, amount=12000)]))
            return names, [["1.795E9"] + [vals[c] for c in R.BUNDLE_FILES]]
        raise AssertionError(sql)


@pytest.fixture
def stage(tmp_path, monkeypatch):
    prof = tmp_path / "profiles"
    prof.mkdir()
    (prof / f"007_{USER}_profile.md").write_text(page())
    cfg = ST.StageConfig(project="p", profiles=str(prof), sms_table="p.d.sms", emails_table="p.d.gmail", api_table="p.d.bundle",
                         attachments="", facts=str(tmp_path / "prepared" / "{user}"))
    bq = FakeBQ()
    monkeypatch.setattr(R, "bq_query", bq)
    monkeypatch.setattr(ST.StageConfig, "from_settings", classmethod(lambda cls, s=None: cfg))
    monkeypatch.setenv("AGENT_SOURCE_CACHE", str(tmp_path / "cache"))
    ST._INDEX.clear()
    return cfg, bq


def test_opening_pulls_nothing_and_the_guard_refuses_first(tmp_path, stage):
    cfg, bq = stage
    src = open_source(f"stage_v1:{USER}", USER)
    assert src.is_fixture is False and bq.calls == []
    with pytest.raises(TriggerError, match="not a made-up fixture"):
        build_context(USER, f"stage_v1:{USER}", config(tmp_path), [USER])
    assert bq.calls == [], "a refused user's data is never pulled"


def test_tables_mode_builds_a_facts_folder(stage):
    cfg, bq = stage
    src = ST.StageV1(USER, cfg)
    items = src.items()
    by = {s: [i for i in items if i["source"] == s] for s in ("sms", "email", "bureau")}
    assert len(by["sms"]) == 2 and len(by["email"]) == 1 and by["bureau"], "SMS, email and the credit report become items"
    assert by["email"][0]["sender"] == "madeupbank.co.in"
    rep = src.stage_report()
    assert rep["mode"] == "tables" and rep["messages"] == dict(sms=2, email=1)
    assert rep["sources"]["api"]["bureau_accounts"] == 1 and rep["sources"]["profile"]["found"]
    assert rep["names_for_masking"] >= 1 and HOLDER not in json.dumps(rep)
    assert not os.path.exists(os.path.join(src.folder, "_raw")), "the raw pull is not kept"
    n = len(bq.calls)
    ST.StageV1(USER, cfg).items()
    assert len(bq.calls) == n, "built once per machine, then read from the cache"


def test_stage_user_runs_prep_with_masking(tmp_path, stage):
    ctx = make_context(USER, f"stage_v1:{USER}", config(tmp_path), llm=MockProvider({}))
    for n in (0, 1, 2):
        run_step(ctx, registry.by_ref(n))
    assert ctx.run.data_cutoff
    out = ctx.tools.call(ctx, "insight_load_profile", {}, role="investigator")
    assert out["page_only"] and "Persona" in out["page_sections"] and out["data_sources"]["mode"] == "tables"
    page_out = ctx.tools.call(ctx, "t2_profile_page", {}, role="investigator")
    found = ctx.tools.call(ctx, "t1_search", {"text_any": ["spent"]}, role="investigator")
    blob = json.dumps([out, page_out, found])
    assert HOLDER not in blob and CARD not in blob and "9876543210" not in blob, "names, card and phone are masked"
    assert "[person" in blob and found["total_matched"] >= 1
    assert any("profile page only" in m["text"] for m in ctx.run.missing_sources)


def test_prepared_folder_is_used_first(tmp_path, stage, test01):
    cfg, bq = stage
    import shutil
    shutil.copytree(test01, tmp_path / "prepared" / "TEST01")
    src = open_source("stage_v1:TEST01", "TEST01")
    assert src.prepared and src.is_fixture is True and src.items() and bq.calls == []


def test_allowed_users_adds_stage_users_only_when_on(stage):
    cfg, _ = stage
    assert USER not in ST.AllowedUsers(["TEST01"], cfg, stage_users=False)
    on = ST.AllowedUsers(["TEST01"], cfg, stage_users=True)
    assert USER in on and "TEST01" in on and "NOBODY" not in on


def test_locate_reports_counts_only(stage):
    cfg, _ = stage
    loc = ST.locate(USER, cfg)
    assert loc["mode"] == "tables" and loc["profile"]["found"] and loc["sms"]["rows"] == 2
    assert loc["emails"]["rows"] == 1 and loc["api"]["rows"] == 1 and HOLDER not in json.dumps(loc, default=str)


def test_profile_file_names():
    m = ST.PROFILE_NAME.search("smart-human/md/profiles/001_H2xMf1iJo9DOFyraFCGT_profile.md")
    assert m and m.group(1) == "H2xMf1iJo9DOFyraFCGT"
    assert ST._dlt_core("AD-HDFCBK-S") == "HDFCBK" and ST._domain("a@alerts.hdfcbank.net") == "hdfcbank.net"


def test_publish_makes_the_folder_prepared_and_never_overwrites(stage):
    cfg, bq = stage
    src = ST.StageV1(USER, cfg)
    out = ST.publish(USER, cfg, src.folder)
    assert out["files"] >= 4 and ST.prepared_folder(cfg, USER)
    n = len(bq.calls)
    again = ST.StageV1(USER, cfg)
    assert again.prepared and len(again.items()) == len(src.items()) and len(bq.calls) == n
    with pytest.raises(ValueError, match="not overwritten"):
        ST.publish(USER, cfg, src.folder)
