"""New T6 checks 12-16: pass and fail cases on invented dossier facts."""
from smart_human.agent.orchestrator import run_step
from smart_human.agent.steps import registry
from tests.agent.conftest import build_ctx, call


def _cards_ctx(tmp_path, test01):
    ctx = build_ctx(tmp_path, test01, steps=())
    ctx.cfg.extra["investigator_mode"] = "cards"
    for n in (0, 1, 2, 3):
        run_step(ctx, registry.by_ref(n))
    return ctx


def _put_facts(ctx, rows):
    ctx.put("dossier/facts.json", {"report_date": ctx.run.data_cutoff, "facts": rows})
    ctx.put("dossier/derived.json", {"derived": []})


def _finding(ctx, **over):
    f = dict(area="unmapped", subject="general", kind="save",
             action="1. Move the surplus.", person="holder", depth="D2",
             title="Save by moving idle cash", produced_by=dict(phase="cards"),
             claims=[dict(text="The account holds a balance.", type="data",
                          support=["f0001"], as_of=ctx.run.data_cutoff)])
    f.update(over)
    return f


def test_check12_saving_is_not_a_balance(tmp_path, test01):
    ctx = _cards_ctx(tmp_path, test01)
    _put_facts(ctx, [dict(fid="f0001", section="accounts_and_balances", part="", item="Account A",
                          field="balance", value="1000", number=1000.0, unit="INR", as_of="2026-10-01",
                          period="", trust="", note="", source="", ref="", owner_unknown=False)])
    fail = call(ctx, "t6_propose_finding", **_finding(ctx, money_formula="f0001"))
    assert fail["status"] == "rejected" and 12 in fail["checks_failed"]
    _put_facts(ctx, [
        dict(fid="f0001", section="accounts_and_balances", part="", item="Account A",
             field="balance", value="1000", number=1000.0, unit="INR", as_of="2026-10-01",
             period="", trust="", note="", source="", ref="", owner_unknown=False),
        dict(fid="f0002", section="accounts_and_balances", part="", item="Account A",
             field="needed buffer", value="400", number=400.0, unit="INR", as_of="2026-10-01",
             period="", trust="", note="", source="", ref="", owner_unknown=False),
    ])
    ok = call(ctx, "t6_propose_finding", **_finding(
        ctx, title="Save the surplus above the buffer", money_formula="f0001 - f0002",
        claims=[dict(text="The surplus is the balance minus the buffer.", type="data",
                     support=["f0001", "f0002"], as_of=ctx.run.data_cutoff)]))
    assert ok["status"] == "proposed", ok


def test_check13_rate_on_running_total(tmp_path, test01):
    ctx = _cards_ctx(tmp_path, test01)
    _put_facts(ctx, [dict(fid="f0001", section="loans_and_cards", part="", item="Loan A",
                          field="outstanding", value="1000", number=1000.0, unit="INR", as_of="2026-10-01",
                          period="", trust="", note="cross-date sum of report dates", source="", ref="",
                          owner_unknown=False)])
    fail = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", title="Interest on the labelled total", money_formula="f0001 * 0.1",
        claims=[dict(text="A rate on the cited figure.", type="data", support=["f0001"],
                     as_of=ctx.run.data_cutoff)]))
    assert fail["status"] == "rejected" and 13 in fail["checks_failed"]
    _put_facts(ctx, [dict(fid="f0001", section="loans_and_cards", part="", item="Loan A",
                          field="outstanding", value="1000", number=1000.0, unit="INR", as_of="2026-10-01",
                          period="", trust="", note="", source="", ref="", owner_unknown=False)])
    ok = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", title="Interest on live principal", money_formula="f0001 * r_bank_home_loan_rate / 100",
        money_at_stake=dict(period="per_year"),
        claims=[dict(text="A rate on live principal.", type="data", support=["f0001"],
                     as_of=ctx.run.data_cutoff)]))
    assert ok["status"] == "proposed", ok


def test_check14_superseded_value(tmp_path, test01):
    ctx = _cards_ctx(tmp_path, test01)
    _put_facts(ctx, [
        dict(fid="f0001", section="loans_and_cards", part="", item="Loan A", field="outstanding",
             value="1000", number=1000.0, unit="INR", as_of="2026-06-01", period="", trust="", note="",
             source="", ref="", owner_unknown=False),
        dict(fid="f0002", section="loans_and_cards", part="", item="Loan A", field="outstanding",
             value="800", number=800.0, unit="INR", as_of="2026-10-01", period="", trust="", note="",
             source="", ref="", owner_unknown=False),
    ])
    fail = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", title="Older outstanding",
        claims=[dict(text="Outstanding is the older figure.", type="data", support=["f0001"],
                     as_of=ctx.run.data_cutoff)]))
    assert fail["status"] == "rejected" and 14 in fail["checks_failed"]
    ok = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", title="Latest outstanding",
        claims=[dict(text="Outstanding is the newer figure.", type="data", support=["f0002"],
                     as_of=ctx.run.data_cutoff)]))
    assert ok["status"] == "proposed", ok


def test_check15_formula_must_compute(tmp_path, test01):
    ctx = _cards_ctx(tmp_path, test01)
    _put_facts(ctx, [dict(fid="f0001", section="accounts_and_balances", part="", item="Account A",
                          field="balance", value="not a number", number=None, unit="", as_of="2026-10-01",
                          period="", trust="", note="", source="", ref="", owner_unknown=False)])
    fail = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", title="Formula on a blank", money_formula="f0001 - 1",
        claims=[dict(text="A computed figure.", type="data", support=["f0001"], as_of=ctx.run.data_cutoff)]))
    assert fail["status"] == "rejected" and 15 in fail["checks_failed"]
    _put_facts(ctx, [
        dict(fid="f0001", section="accounts_and_balances", part="", item="Account A",
             field="balance", value="1000", number=1000.0, unit="INR", as_of="2026-10-01",
             period="", trust="", note="", source="", ref="", owner_unknown=False),
        dict(fid="f0002", section="accounts_and_balances", part="", item="Account A",
             field="buffer", value="200", number=200.0, unit="INR", as_of="2026-10-01",
             period="", trust="", note="", source="", ref="", owner_unknown=False),
    ])
    ok = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", title="Formula on two figures", money_formula="f0001 - f0002",
        claims=[dict(text="The difference of two cited figures.", type="data",
                     support=["f0001", "f0002"], as_of=ctx.run.data_cutoff)]))
    assert ok["status"] == "proposed", ok


def test_check16_check_first_when_needed(tmp_path, test01):
    ctx = _cards_ctx(tmp_path, test01)
    _put_facts(ctx, [dict(fid="f0001", section="accounts_and_balances", part="", item="Account A",
                          field="owner", value="unknown", number=None, unit="", as_of="2026-10-01",
                          period="", trust="", note="", source="", ref="", owner_unknown=True)])
    fail = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", person="unknown", title="Whose account",
        claims=[dict(text="The owner is not stated.", type="data", support=["f0001"],
                     as_of=ctx.run.data_cutoff, strength="likely")]))
    assert fail["status"] == "rejected" and 16 in fail["checks_failed"]
    ok = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", person="unknown", title="Whose account, asked",
        questions=[dict(text="Is this account yours?", why="owner unknown")],
        claims=[dict(text="The owner is not stated.", type="data", support=["f0001"],
                     as_of=ctx.run.data_cutoff, strength="likely")]))
    assert ok["status"] == "proposed", ok
    plain = call(ctx, "t6_propose_finding", **_finding(
        ctx, kind="check", title="A plain fact",
        claims=[dict(text="The owner field is recorded.", type="data", support=["f0001"],
                     as_of=ctx.run.data_cutoff)]))
    assert plain["status"] == "proposed", plain


def test_check15_money_formula_must_use_ids(tmp_path, test01):
    ctx = _cards_ctx(tmp_path, test01)
    _put_facts(ctx, [dict(fid="f0001", section="income", part="", item="Salary",
                          field="monthly credit", value="1000", number=1000.0, unit="INR", as_of="2026-10-01",
                          period="", trust="", note="", source="", ref="", owner_unknown=False)])
    fail = call(ctx, "t6_propose_finding", **_finding(ctx, kind="check", money_formula="f0001 - 500"))
    assert fail["status"] == "rejected" and 15 in fail["checks_failed"]
    assert any("not ids" in p for p in fail["problems"])

