"""PR G: money-period, account attribution, newest record. Invented data only."""
from smart_human.agent.dossier.facts import Facts
from smart_human.agent.dossier.metrics import Derived
from smart_human.agent.dossier.state import State
from smart_human.agent.orchestrator import run_step
from smart_human.agent.steps import registry
from smart_human.agent.tools.t6_propose import checks as C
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


def test_money_period_rejects_emi_times_12(tmp_path, test01):
    ctx = _cards_ctx(tmp_path, test01)
    _put_facts(ctx, [dict(fid="f0001", section="loans_and_cards", part="", item="Loan A",
                          field="emi", value="100", number=100.0, unit="INR", as_of="2026-10-01",
                          period="", trust="", note="", source="", ref="", owner_unknown=False)])
    fail = C.c17_money_period(ctx, _finding(ctx, title="Yearly saving from the EMI",
                                            money_formula="f0001 * 12",
                                            money_at_stake=dict(period="per_year", formula="f0001 * 12"),
                                            claims=[dict(text="The monthly EMI times 12 is a yearly saving.",
                                                         type="derived", support=["f0001"], as_of="2026-10-01")]),
                              lambda i: dict(exists=True))
    assert fail and fail[0]["check"] == 17
    ok = C.c17_money_period(ctx, _finding(ctx, title="Monthly EMI",
                                          money_formula="f0001",
                                          money_at_stake=dict(period="per_month", formula="f0001"),
                                          claims=[dict(text="The EMI is due each month.", type="data",
                                                       support=["f0001"], as_of="2026-10-01")]),
                            lambda i: dict(exists=True))
    assert ok == []


def test_account_attribution_mismatch(tmp_path, test01):
    ctx = _cards_ctx(tmp_path, test01)
    _put_facts(ctx, [dict(fid="f0001", section="loans_and_cards", part="", item="Loan XX1111",
                          field="emi", value="100", number=100.0, unit="INR", as_of="2026-10-01",
                          period="", trust="", note="", source="", ref="", owner_unknown=False)])
    fail = C.c18_account_attribution(ctx, _finding(ctx, title="Act on Loan XX2222",
                                                   claims=[dict(text="Loan XX2222 has an EMI.", type="data",
                                                                support=["f0001"], as_of="2026-10-01")]),
                                     lambda i: dict(exists=True, item="Loan XX1111"))
    assert fail and fail[0]["check"] == 18
    ok = C.c18_account_attribution(ctx, _finding(ctx, title="Act on Loan XX1111",
                                                 claims=[dict(text="Loan XX1111 has an EMI.", type="data",
                                                              support=["f0001"], as_of="2026-10-01")]),
                                   lambda i: dict(exists=True, item="Loan XX1111"))
    assert ok == []


def test_newest_score_wins():
    rows = [
        dict(fid="f0001", section="credit_picture", part="", item="score", field="score",
             value="700", number=700.0, unit="", as_of="2026-01-01", period="", trust="", note="",
             source="", ref="", owner_unknown=False),
        dict(fid="f0002", section="credit_picture", part="", item="score", field="score",
             value="740", number=740.0, unit="", as_of="2026-06-01", period="", trust="", note="",
             source="", ref="", owner_unknown=False),
    ]
    facts = Facts(rows)
    state = State(facts, Derived())
    latest = state.latest_score()
    assert latest[1] == 740.0 and latest[2] == "f0002"
