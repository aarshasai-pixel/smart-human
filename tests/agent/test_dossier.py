"""Dossier parser, derived numbers, rule-check leads, and T6 dossier ids. Invented fixtures only."""
import json
import os

from smart_human.agent.core.assets import Assets
from smart_human.agent.dossier.md_facts import load_md
from smart_human.agent.dossier.prepare import build_from_markdown, counts
from smart_human.agent.dossier.query_guard import query_allowed, query_problem
from smart_human.agent.orchestrator import run_step
from smart_human.agent.steps import registry
from smart_human.agent.tools.resolve import resolve
from tests.agent.conftest import build_ctx, call
from tests.agent.fixtures.make_staging_users import make_all
from tests.agent.fixtures.make_test_user import make

HERE = os.path.dirname(os.path.abspath(__file__))
SNAP = os.path.join(HERE, "snapshots", "dossier_counts.json")


def _page(folder):
    p = os.path.join(folder, "n9", "profile_v1.1.md")
    return p if os.path.exists(p) else None


def test_parser_counts_match_snapshot(tmp_path):
    make_all(str(tmp_path / "users"))
    assets = Assets()
    got = {}
    for user in ("TEST01", "TEST02", "TEST03", "TEST04", "TEST05"):
        folder = str(tmp_path / "users" / user)
        page = _page(folder)
        if not page:
            got[user] = dict(facts=0, derived=0, with_page_ref=0, sections={})
            continue
        facts, derived, state, dossier, meta, v1 = build_from_markdown(open(page, encoding="utf-8").read(), assets,
                                                                      today="2026-11-04", md_path=page)
        c = counts(facts, derived)
        got[user] = dict(facts=c["facts"], derived=c["derived"], with_page_ref=c["with_page_ref"],
                         sections=c["sections"])
        assert c["facts"] > 0
        assert all(n > 0 for n in c["sections"].values())
        assert dossier.startswith("# Profile dossier")
        # same input, same files
        facts2, derived2, _, dossier2, _, _ = build_from_markdown(open(page, encoding="utf-8").read(), assets,
                                                                 today="2026-11-04", md_path=page)
        assert counts(facts2, derived2) == c
        assert dossier2 == dossier
    snap = json.load(open(SNAP, encoding="utf-8"))
    assert got == snap


def test_bracketed_page_refs_kept(tmp_path):
    p = tmp_path / "profile.md"
    p.write_text(
        "# Reference profile\n\n"
        "## Headline\n\n"
        "| item | value [fact] | as of |\n"
        "|---|---|---|\n"
        "| score | 700 [F0012] | 2026-10-01 |\n\n"
        "## 5. Loans and cards\n\n"
        "| fact | item | field | value | unit | as of (period) | source | trust | note |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| F0020 | Loan A ..1111 | outstanding | 1000 | INR | 2026-10-01 | bureau | proven | |\n",
        encoding="utf-8")
    facts = load_md(str(p))
    refs = [r["ref"] for r in facts.rows if r.get("ref")]
    assert any("F0012" in (r or "") for r in refs)
    assert any("F0020" in (r or "") for r in refs)
    assert any(r["fid"].startswith("f") for r in facts.rows)


def test_query_guard():
    assert query_allowed("typical home loan rate public bank")
    assert not query_allowed("balance 250000 refinance")
    assert query_problem("home loan rate") is None
    assert query_problem("policy no 123") == "an identifier" or not query_allowed("policy no 123")


def test_cards_prep_writes_dossier(tmp_path, test01):
    ctx2 = build_ctx(tmp_path / "cards", test01, steps=())
    ctx2.cfg.extra["investigator_mode"] = "cards"
    run_step(ctx2, registry.by_ref(0))
    run_step(ctx2, registry.by_ref(1))
    assert ctx2.get("dossier/facts.json")["facts"]
    assert ctx2.runs.exists(ctx2.key("dossier/dossier.md"))
    run_step(ctx2, registry.by_ref(2))
    run_step(ctx2, registry.by_ref(4))
    leads = ctx2.get("checker_findings.json")
    assert isinstance(leads, list)
    # sessions prep does not write a dossier
    ctx3 = build_ctx(tmp_path / "sess", test01, steps=(0, 1))
    assert ctx3.get("dossier/facts.json") is None


def test_check2_dossier_ids(tmp_path, test01):
    ctx = build_ctx(tmp_path, test01, steps=())
    ctx.cfg.extra["investigator_mode"] = "cards"
    for n in (0, 1, 2, 3):
        run_step(ctx, registry.by_ref(n))
    facts = ctx.get("dossier/facts.json")["facts"]
    derived = ctx.get("dossier/derived.json")["derived"]
    fid = facts[0]["fid"]
    assert resolve(ctx, fid)["exists"]
    if derived:
        did = derived[0]["did"]
        r = resolve(ctx, did)
        assert r["exists"] and r["record"]["formula"] and r["record"]["sources"]
    assert resolve(ctx, "r_bank_home_loan_rate")["exists"]
    assert resolve(ctx, "r_bank_home_loan_rate")["record"]["illustrative"] is True
    ctx.put("dossier/web.json", {"values": [{"id": "w001", "value": 8.5, "text": "public rate"}]})
    assert resolve(ctx, "w001")["exists"]
    assert not resolve(ctx, "f9999")["exists"]
    assert not resolve(ctx, "d999")["exists"]
    assert not resolve(ctx, "w999")["exists"]
    assert not resolve(ctx, "r_not_a_real_ref")["exists"]

    as_of = ctx.run.data_cutoff
    base = dict(area="unmapped", subject="general", kind="check",
                action="1. Check the cited figure.", person="holder", depth="D1",
                title="A dossier fact is readable", produced_by=dict(phase="cards"),
                claims=[dict(text="The profile records a coverage line.", type="data",
                             support=[fid], as_of=as_of)])
    ok = call(ctx, "t6_propose_finding", **base)
    assert ok["status"] == "proposed", ok
    bad = dict(base, title="Unknown dossier id",
               claims=[dict(text="Missing fact.", type="data", support=["f9999"], as_of=as_of)])
    r = call(ctx, "t6_propose_finding", **bad)
    assert r["status"] == "rejected" and 2 in r["checks_failed"]
