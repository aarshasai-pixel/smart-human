"""Quality, cost and time fixes for platform_cards: submit parsing, concurrent parts, one card exit, review queue,
observation routing, lead grouping, closed accounts, exact did-not-finish reasons. All on invented fixture data."""
from smart_human.agent.core.assets import Assets
from smart_human.agent.service import active
from smart_human.agent.steps.s05_cards import _closed_clean
from smart_human.agent.tools.cards_platform import _observation_notes, dossier_build, settle
from smart_human.agent.tools.cards_stage import _parse_result, cards_input, cards_submit
from tests.agent.test_cards_platform import USER, _svc
from tests.agent.test_cards_stage import _ctx


def test_parse_result_takes_the_first_object_from_text():
    assert _parse_result('```json\n{"summary": "s"}\n```') == {"summary": "s"}
    assert _parse_result('{"summary": "s"} and then some words') == {"summary": "s"}
    assert _parse_result("answer") == "answer"
    assert _parse_result({"a": 1}) == {"a": 1}


def test_submit_accepts_a_json_string_and_a_wrapper_with_trailing_text(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    cards_input(ctx, dict(stage="understand"))
    got = cards_submit(ctx, dict(result='{"summary": "brief"} trailing'))
    assert got.get("ok"), got
    cards_input(ctx, dict(stage="sweep", part="b1"))
    got = cards_submit(ctx, dict(stage="sweep", result={"_": '{"items": []}\nextra'}))
    assert got.get("ok") and got["stored"] == "cards/sweep/b1.json"


def test_bad_shape_reason_names_the_fields(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    cards_input(ctx, dict(stage="understand"))
    bad = cards_submit(ctx, dict(result={"_": "result"}))
    assert bad["error"] == "bad_shape" and "summary" in bad["reason"]


def test_concurrent_parts_go_to_the_part_named(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    cards_submit(ctx, dict(stage="understand", result={"summary": "brief"}))
    cards_input(ctx, dict(stage="sweep", part="b1"))
    cards_input(ctx, dict(stage="sweep", part="b2"))
    a = cards_submit(ctx, dict(stage="sweep", part="b1", result={"items": []}))
    assert a["stored"] == "cards/sweep/b1.json"
    b = cards_submit(ctx, dict(stage="sweep", part="b2", result={"items": []}))
    assert b["stored"] == "cards/sweep/b2.json"
    cards_input(ctx, dict(stage="sweep", part="b3"))
    cards_input(ctx, dict(stage="sweep", part="b4"))
    unclear = cards_submit(ctx, dict(stage="sweep", result={"items": []}))
    assert unclear["error"] == "part_mismatch" and "b3" in unclear["reason"] and "b4" in unclear["reason"]


def test_card_role_has_one_exit():
    roles = Assets().json("roles.toml")
    tools = roles["card"]["tools"]
    assert "cards_submit" in tools
    assert "t6_propose_finding" not in tools and "record_coverage" not in tools


def test_review_not_blocked_by_note_findings(tmp_path, test01):
    svc, cfg, cid = _svc(tmp_path, test01)
    ctx = svc.context(USER, cid)
    from smart_human.agent.tools.insight import review_when_audited
    ctx.append("findings.jsonl", dict(finding_id="find:x/1", status="proposed", route="note", claims=[]))
    active.set_status(ctx.runs, USER, cid, "ready")
    assert review_when_audited(ctx) == dict(queued=True, intent="insight_review")
    ctx.append("findings.jsonl", dict(finding_id="find:x/2", status="proposed", route="send", claims=[]))
    assert review_when_audited(ctx) is None


def test_d1_check_is_routed_to_note(tmp_path, test01):
    svc, cfg, cid = _svc(tmp_path, test01)
    ctx = svc.context(USER, cid)
    ctx.append("findings.jsonl", dict(finding_id="find:x/1", status="proposed", route="send", depth="D1", kind="check"))
    ctx.append("findings.jsonl", dict(finding_id="find:x/2", status="proposed", route="send", depth="D3", kind="act"))
    fields = {}
    _observation_notes(ctx, ["find:x/1", "find:x/2"], fields)
    routes = {f["finding_id"]: f["route"] for f in ctx.rows("findings.jsonl")}
    assert routes == {"find:x/1": "note", "find:x/2": "send"}


def test_closed_clean_accounts():
    rows = [dict(field="status", value="Closed", number=None), dict(field="outstanding", value="0", number=0.0)]
    assert _closed_clean(rows)
    assert not _closed_clean([dict(field="status", value="Active", number=None)])
    assert not _closed_clean(rows + [dict(field="overdue amount", value="500", number=500.0)])


def test_lead_cards_grouped_by_area(tmp_path, test01):
    svc, cfg, cid = _svc(tmp_path, test01)
    ctx = svc.context(USER, cid)
    dossier_build(ctx, {})
    leads = [dict(id=f"chk{i}", area="fees" if i < 4 else "bills", text=f"lead {i}", support=[], checker="c")
             for i in range(6)]
    ctx.put("checker_findings.json", leads)
    from smart_human.agent.steps.s05_cards import Engine
    eng = Engine(ctx)
    eng.cards = []
    cards = eng.checker_cards()
    size = int(eng.lim.get("lead_card_group") or 1)
    assert sum(len(c["lead_ids"]) for c in cards) == 6
    assert all(len(c["lead_ids"]) <= size for c in cards)
    assert len(cards) < 6 if size > 1 else len(cards) == 6


def test_settle_names_why_a_card_did_not_finish(tmp_path, test01):
    svc, cfg, cid = _svc(tmp_path, test01)
    ctx = svc.context(USER, cid)
    dossier_build(ctx, {})
    ctx.put("cards/platform.json", dict(stage="card", round="first", items=["h001", "h002"], open=["h001", "h002"],
                                        done=[], failed=[], queued_next=False))
    ctx.put("cards/errors/card/h001.json", dict(last="t6_rejected", count=2))
    settle(ctx, dict(stage="card", item="h001"))
    settle(ctx, dict(stage="card", item="h002"))
    reasons = {d["item"]: d["reason"] for d in ctx.run.didnt_finish}
    assert reasons["h001"].endswith("last cards_submit error t6_rejected")
    assert reasons["h002"].endswith("no cards_submit call")


def test_part_inferred_from_the_items_the_answer_names(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    cards_submit(ctx, dict(stage="understand", result={"summary": "brief"}))
    from smart_human.agent.tools.cards_stage import expected_ids
    cards_input(ctx, dict(stage="sweep", part="b1"))
    cards_input(ctx, dict(stage="sweep", part="b2"))
    cards_input(ctx, dict(stage="explore", part=ctx.assets.json("lenses.json")["lenses"][0]["id"]))
    ids = expected_ids(ctx, "sweep", "b2")
    got = cards_submit(ctx, dict(result={"items": [dict(catalogue_id=i, verdict="does_not_apply", evidence_ids=[])
                                                   for i in ids]}))
    assert got.get("ok"), got
    assert got["stored"] == "cards/sweep/b2.json" and got["missing"] == []


def test_t2_fact_and_get_finding_read_dossier_ids(tmp_path, test01):
    from smart_human.agent.tools.runtime import get_finding
    from smart_human.agent.tools.t2_profile import fact
    ctx = _ctx(tmp_path, test01)
    fid = ctx.call("dossier_facts", {"ids": ["f0003"]})["facts"][0]["id"]
    got = fact(ctx, {"fact_ids": [fid, "f99999"]})
    assert got["facts"][0]["id"] == fid and got["not_found"] == ["f99999"]
    ctx.append("findings.jsonl", dict(finding_id="find:x/9", status="proposed", claims=[dict(text="t", support=[fid])],
                                      money_at_stake=dict(formula=f"{fid} * 12")))
    out = get_finding(ctx, {"finding_id": "find:x/9"})
    assert [r["id"] for r in out["cited_facts"]] == [fid]


def test_urgent_finding_not_folded_into_another_topic(tmp_path, test01):
    from smart_human.agent.steps.s_cards_package import urgent_apart
    ctx = _ctx(tmp_path, test01)
    tiers = {a["id"]: a.get("risk_tier") for a in ctx.assets.json("areas_v1.json")["areas"]}
    urgent = next(a for a, t in tiers.items() if t == "A")
    calm = next(a for a, t in tiers.items() if t == "C")
    alert = dict(area=urgent, claims=[dict(support=["sms:x:1"])])
    other = dict(area=calm, claims=[dict(support=["f0003"])])
    assert urgent_apart(ctx, alert, [other]) is True
    same_facts = dict(area=calm, claims=[dict(support=["sms:x:1"])])
    assert urgent_apart(ctx, alert, [same_facts]) is False
    assert urgent_apart(ctx, other, [alert]) is False


class _FactsCtx:
    """Invented dossier facts only: two rate values of one account from two sources, a flow per year, a balance."""
    ROWS = [
        dict(fid="f0101", section="loans", item="Lender A Home Loan XX1111", field="interest rate (letter)", value="8.0",
             as_of="2026-01-10", period=""),
        dict(fid="f0102", section="loans", item="Lender A Home Loan XX1111", field="interest rate (bureau)", value="8.5",
             as_of="2026-03-10", period=""),
        dict(fid="f0103", section="loans", item="Lender A statement ..1111 dated 05.12.2025", field="interest rate",
             value="7.9", as_of="", period=""),
        dict(fid="f0104", section="tax", item="Lender A Home Loan XX1111", field="interest paid (for FY)",
             value="50000", as_of="2025-04-01", period=""),
        dict(fid="f0105", section="tax", item="Lender A Home Loan XX1111", field="interest paid (for FY)",
             value="20000", as_of="2026-04-01", period=""),
        dict(fid="f0106", section="loans", item="Lender A Home Loan XX1111", field="EMIs left (letter)", value="100",
             as_of="2026-01-10", period=""),
        dict(fid="f0107", section="loans", item="Lender A Home Loan XX1111", field="EMIs left (bureau)", value="100.0",
             as_of="2026-03-10", period=""),
    ]

    def get(self, key, default=None):
        return dict(facts=self.ROWS) if key == "dossier/facts.json" else default


def _finding(ids, formula="", title="t", steps=None):
    return dict(title=title, claims=[dict(text="the rate is high", support=ids)],
                money_at_stake=dict(formula=formula, period="per_year") if formula else {}, steps=steps or [])


def test_stale_value_found_across_source_labels_and_dates_in_the_item():
    from smart_human.agent.tools.t6_propose import checks as C
    ctx = _FactsCtx()
    got = C.c14_superseded(ctx, _finding(["f0101"]), None)
    assert got and "f0102" in got[0]["problem"]
    assert "f0102" in C.c14_superseded(ctx, _finding(["f0103"]), None)[0]["problem"]  # date read from the item
    assert C.c14_superseded(ctx, _finding(["f0101", "f0102"]), None) == []  # citing both is a comparison
    assert C.c14_superseded(ctx, _finding(["f0104"]), None) == []  # an amount per year is not replaced by the next year
    assert C.c14_superseded(ctx, _finding(["f0106"]), None) == []  # 100 and 100.0 are the same value
    assert [n["newer"] for n in C.newer_values(ctx, ["f0101"])] == ["f0102"]


def test_tax_deduction_is_not_the_saving():
    from smart_human.agent.tools.t6_propose import checks as C
    ctx = _FactsCtx()
    f = dict(_finding(["f0104"], "f0104 + f0105"), title="Claim the home loan interest tax deduction")
    assert C.c12_saving_not_stock(ctx, f, lambda i: {})[0]["check"] == 12
    priced = dict(f, money_at_stake=dict(formula="f0105 * r_tax_rate / 100", period="per_year"))
    assert C.c12_saving_not_stock(ctx, priced, lambda i: {}) == []


def test_steps_that_hand_the_person_a_records_check_are_sent_back():
    from smart_human.agent.tools.t6_propose import checks as C
    handoff = _finding(["f0101"], steps=["1. Check your bank statements for any annual fee charged on this card.",
                                         "2. Close the card."])
    assert C.c19_handoff(None, handoff)[0]["check"] == 19
    for ok in ("1. Read the loan agreement for prepayment terms.",
               "1. Check the balance you want to keep; the records have no planned expenses.",
               "1. Pay 20,000 from savings ..2222 (f0115) towards loan XX1111 by 10 Jan."):
        assert C.c19_handoff(None, _finding(["f0101"], steps=[ok])) == [], ok
    in_action = dict(_finding(["f0101"]), action="Do this\n1. Review your SMS for missed payments.")
    assert C.c19_handoff(None, in_action)


def test_support_input_shows_every_cited_id(tmp_path, test01):
    from smart_human.agent.steps.s_cards_package import _cited
    ctx = _ctx(tmp_path, test01)
    fid = ctx.call("dossier_facts", {"ids": ["f0003"]})["facts"][0]["id"]
    ref = next(iter((ctx.assets.json("reference.json") or {}).get("values") or {}))
    raw = ctx.t1.get([r["id"] for r in ctx.t1.rows({})[:1]])[0][0]["id"] if ctx.t1 else None
    ids = [fid, ref] + ([raw] if raw else []) + ["sms:none:999999"]
    got = _cited(ctx, dict(finding_id="find:x/1", title="t", claims=[dict(text="c", support=ids)]))
    assert fid in got["cited_facts"]
    assert any(ref in line for line in got["cited_public_values"])
    assert raw, "the fixture has a raw index"
    assert any(line.startswith(raw) for line in got["cited_raw"])
    assert got["not_shown"] == ["sms:none:999999"]


def test_reply_hand_in_stores_a_stage_the_agent_answered_in_text(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    got = cards_submit(ctx, dict(stage="understand", from_reply="true", result='Here it is: {"summary": "brief"}'))
    assert got.get("ok") and got.get("from_reply"), got
    again = cards_submit(ctx, dict(stage="understand", from_reply="true", result='{"summary": "other"}'))
    assert again == dict(ok=True, skipped="already submitted")
    prose = cards_submit(ctx, dict(stage="sweep", part="b1", from_reply="true", result="I looked at everything."))
    assert prose["ok"] is False and "no result" in prose["skipped"]


def test_every_cards_stage_agent_has_a_reply_hand_in():
    from smart_human.agent.platform_seed import STAGE_OF_AGENT, cards_intents
    for intent in cards_intents():
        steps = {s["id"]: s for s in intent["planSteps"]}
        for s in intent["planSteps"]:
            if s["type"] != "AGENT" or s["target"] not in STAGE_OF_AGENT:
                continue
            h = steps[s["id"] + "h"]
            assert h["target"] == "cards_submit" and h["dependsOn"] == [s["id"]] and h["optional"]
            assert h["params"]["body.result"] == "{steps.%s.output}" % s["id"]
            for other in intent["planSteps"]:
                if s["id"] in other["dependsOn"] and other is not h:
                    assert h["id"] in other["dependsOn"], (intent["intentId"], other["id"])


def test_twin_passes_an_agent_reply_as_its_output():
    from smart_human.agent.platform_twin import resolve_step_params
    step = dict(params={"body.result": "{steps.s2.output}"})
    got = resolve_step_params(step, {}, {"s2": dict(outcome="ANSWER", text='{"a": 1}', tool_calls=0)})
    assert got == {"body": {"result": '{"a": 1}'}}


def test_newest_balance_from_messages_supersedes_the_window_balance():
    from smart_human.agent.dossier.prepare import add_latest_balances
    from smart_human.agent.tools.t6_propose import checks as C
    store = {"dossier/facts.json": dict(facts=[dict(fid="f0001", section="accounts_and_balances",
                                                       item="Bank A SB ..4321", field="last stated balance (in window)",
                                                       value="5000.00", as_of="2026-01-31", period="")])}
    rows = [dict(id="sms:x:1", event_date="2026-02-10", text="Rs 100 debited from A/c XX4321. Avl Bal Rs 4,200.50"),
            dict(id="sms:x:2", event_date="2026-01-20", text="A/c XX4321 Avl Bal 9999.00")]

    class T1:
        def rows(self, f):
            return [r for r in rows if r["event_date"] >= f["date_from"]]

    class Runs:
        def exists(self, k):
            return k in store

        def get_text(self, k):
            return store[k]

        def put_text(self, k, v):
            store[k] = v

    class Trace:
        def event(self, **kw):
            pass

    class Ctx:
        t1, runs, trace, state = T1(), Runs(), Trace(), {}

        def key(self, n):
            return n

        def get(self, n, d=None):
            return store.get(n, d)

        def put(self, n, v):
            store[n] = v

    ctx = Ctx()
    assert add_latest_balances(ctx) == 1
    new = store["dossier/facts.json"]["facts"][-1]
    assert new["fid"] == "f0002" and new["number"] == 4200.5 and new["as_of"] == "2026-02-10"
    assert "Newer balances" in store["dossier/dossier.md"]
    assert C.c14_superseded(ctx, dict(claims=[dict(text="t", support=["f0001"])]), None)[0]["check"] == 14


def test_money_rules_rate_only_limit_as_saving_and_unsized_buffer():
    from smart_human.agent.tools.t6_propose import checks as C
    ctx = _FactsCtx()
    assert C._is_rate(ctx, "f0102", None) and not C._is_rate(ctx, "f0104", None)
    limits = dict(title="Claim the tax deduction", claims=[dict(text="deduction under 80C", support=["f0104"])],
                  money_at_stake=dict(formula="r_80c_limit + r_24b_limit", period="per_year"))
    assert C.c12_saving_not_stock(ctx, limits, lambda i: {})[0]["check"] == 12
    assert C.c19_handoff(None, dict(steps=["Keep a buffer of 3-6 months of expenses from the balance (f0101)."]))
    assert not C.c19_handoff(None, dict(steps=["Keep 6 x f0101 aside (calc:c01) and prepay the rest."]))
    assert C._bare_numbers("f0101 * 6 / 100", "per_year") == []
    assert C._bare_numbers("f0101 * 2.75 / 100", "per_year") == [2.75]


def test_bare_constant_names_the_id_holding_the_value(tmp_path, test01):
    ctx = _ctx(tmp_path, test01)
    rate = (ctx.assets.json("reference.json") or {})["values"]["r_savings_account_rate"]["value"]
    got = ctx.call("dossier_calc", {"formula": f"f0003 * {rate} / 100", "period": "per_year"})
    assert got["error"] == "bare_constant" and "r_savings_account_rate" in got["reason"]


def test_counts_allowed_only_as_multiplier_or_divisor():
    from smart_human.agent.tools.t6_propose.checks import bare_literals
    assert bare_literals("f0101 * 6 / 100", "per_year") == []
    assert bare_literals("(f0101 + f0102) / 6", "per_month") == []
    assert bare_literals("emi(f0101, 8.0, f0102) - emi(f0101, d001, f0102)", "per_month") == [8.0]
    assert bare_literals("f0101 - 12", "per_month") == [12]
    assert bare_literals("f0101 * 6", "") == [6]


def test_nothing_to_do_is_a_no_not_a_finding():
    from smart_human.agent.tools.t6_propose import checks as C
    assert C.c20_nothing_to_do(None, dict(title="No discrepancy found between two rates", action="No further action is required."))
    assert not C.c20_nothing_to_do(None, dict(title="Cancel the unused mandate", action="1. Cancel it."))


def test_card_steps_skip_the_run_wide_proposal_cap(tmp_path, test01):
    from smart_human.agent.tools.t6_propose import propose
    ctx = _ctx(tmp_path, test01)
    ctx.state["_t6_calls"] = 10_000
    out = propose(ctx, dict(area="unmapped", title="t", claims=[dict(text="x", support=["f0003"])],
                            produced_by=dict(step="investigator", procedure="cards"), _phase="card"))
    assert out.get("problems") != ["limit_reached"], out


def test_settle_closes_the_card_open_load(tmp_path, test01):
    from smart_human.agent.tools.cards_stage import _open_loads, _remember_load
    from smart_human.agent.tools.cards_platform import _save_stage, settle
    ctx = _ctx(tmp_path, test01)
    _remember_load(ctx, "card", "k001")
    _save_stage(ctx, dict(stage="card", round="first", items=["k001"], open=["k001"], done=[], failed=[],
                          queued_next=True))
    settle(ctx, dict(stage="card", item="k001"))
    assert "k001" not in (_open_loads(ctx)[0].get("card") or [])


def test_combined_cell_parts_keep_the_row_date_not_the_opened_date(tmp_path):
    from smart_human.agent.dossier import md_facts as M
    md = tmp_path / "p.md"
    md.write_text("\n".join([
        "## 5. Loans", "",
        "| fact | item | field | value | unit | as of (period) | source | trust | note |",
        "|---|---|---|---|---|---|---|---|---|",
        "| F1 | Some Loan ..1234 | opened / sanctioned or limit / balance | 2026-01-05 / 100,000.00 / 90,000.00 | INR | 2026-11-30 | credit | proven | date reported 2026-11-30 |",
    ]) + "\n")
    rows = M.load_md(str(md))
    got = {f["field"]: f["as_of"] for f in rows.rows if f.get("item") == "Some Loan ..1234"}
    assert got and set(got.values()) == {"2026-11-30"}, got


def test_bureau_terms_fill_a_blank_emi_and_tenure_so_the_rate_is_derived():
    import types
    from smart_human.agent.dossier import prepare as P
    page = "\n".join([
        "# Reference profile", "",
        "## 5. Loans and cards (bureau, latest fetch)", "",
        "| fact | item | field | value | unit | as of (period) | source | trust | note |",
        "|---|---|---|---|---|---|---|---|---|",
        "| F1 | Some Lender Home Loan ..1234 | opened / sanctioned or limit / balance / overdue / EMI field / max DPD | 2026-01-05 / 1,500,000.00 / 1,487,688.00 / 0.00 / blank / 0 | INR | 2026-11-30 | credit | proven | date reported 2026-11-30 |",
    ]) + "\n"
    bureau = dict(accounts=[dict(lender="SOME LENDER", last4="1234", status="Active", emi="22,031/Monthly",
                                 tenure="180", interest_rate="no data", date_reported="2026-11-30")])
    ctx = types.SimpleNamespace(source=types.SimpleNamespace(bureau=lambda: bureau))
    extra = P.bureau_terms_md(ctx, page)
    assert "emi (bureau file)" in extra and "tenure (bureau)" in extra and "interest rate" not in extra
    _, derived, *_ = P.build_from_markdown(page.rstrip("\n") + "\n\n" + extra, Assets(), today="2026-12-28")
    assert [d for d in derived.rows if d["name"].startswith("implied annual rate")]
    # a closed account, or one with the term already on the page, adds nothing
    bureau["accounts"][0]["status"] = "Closed"
    assert P.bureau_terms_md(ctx, page) == ""


class _Ctx2:
    class run:
        data_cutoff = "2026-11-09"

    FACTS = [
        dict(fid="f0201", section="cash", item="cash flow by month", field="2026-09", value="in 4,000.00 ; out 24,037.34 ; net -20,037.34 ; rows 88"),
        dict(fid="f0202", section="loans", item="Lender A Loan ..1234", field="outstanding", value="2,086,114.00", number=2086114.0),
        dict(fid="f0203", section="loans", item="Lender A Loan ..1234", field="sanctioned", value="2,010,000.00", number=2010000.0),
        dict(fid="f0204", section="loans", item="Lender A Loan ..1234", field="emi", value="22031", number=22031.0),
    ]
    DERIVED = [dict(did="d001", name="implied annual rate (from EMI, sanctioned, tenure)", value=16.0)]

    def get(self, key, default=None):
        if key == "dossier/facts.json":
            return dict(facts=self.FACTS)
        if key == "dossier/derived.json":
            return dict(derived=self.DERIVED)
        return default


def _cache(ctx):
    facts = {f["fid"]: f for f in ctx.FACTS}
    return lambda i: dict(record=facts.get(i) or {})


def test_money_in_used_as_spending_is_caught():
    from smart_human.agent.tools.t6_propose import checks as C
    ctx = _Ctx2()
    bad = _finding(["f0201"], steps=["1. Cap monthly spending at the 4,000.00 baseline seen in September (f0201)."])
    got = C.c21_direction(ctx, bad, _cache(ctx))
    assert got and got[0]["check"] == 21 and "24037" in got[0]["problem"].replace(",", "")
    ok = _finding(["f0201"], steps=["1. Cap monthly spending at the 24,037.34 seen in September (f0201)."])
    assert C.c21_direction(ctx, ok, _cache(ctx)) == []
    income = _finding(["f0201"], steps=["1. September income was only 4,000.00 against 24,037.34 going out (f0201)."])
    assert C.c21_direction(ctx, income, _cache(ctx)) == []


def test_money_that_is_only_a_gap_between_balances_is_not_a_saving():
    from smart_human.agent.tools.t6_propose import checks as C
    ctx = _Ctx2()
    f = _finding(["f0202", "f0203"], formula="f0202 - f0203")
    got = C.c22_owed_money(ctx, f, _cache(ctx))
    assert got and got[0]["check"] == 22
    priced = _finding(["f0202", "f0203"], formula="f0202 * r_loan_rate / 100")
    assert C.c22_owed_money(ctx, priced, _cache(ctx)) == []


def test_a_deadline_before_the_data_cutoff_is_caught_unless_it_says_lapsed():
    from smart_human.agent.tools.t6_propose import checks as C
    ctx = _Ctx2()
    got = C.c23_past_deadline(ctx, dict(title="Renew the policy by 2026-03-05", claims=[], steps=[]))
    assert got and got[0]["check"] == 23
    assert C.c23_past_deadline(ctx, dict(title="The policy lapsed on 2026-03-05; renew it now", claims=[], steps=[])) == []
    assert C.c23_past_deadline(ctx, dict(title="Pay the premium before 2027-01-05", claims=[], steps=[])) == []


def test_widened_handoff_catches_locate_download_and_a_rate_the_dossier_holds():
    from smart_human.agent.tools.t6_propose import checks as C
    ctx = _Ctx2()
    assert C.c19_handoff(ctx, dict(steps=["1. Download the official letters from your email."]))
    assert C.c19_handoff(ctx, dict(steps=["1. Retrieve the interest rate for each active loan."]))
    assert C.c19_handoff(ctx, dict(steps=["1. Contact the lender to confirm the interest rate on loan ..1234."]))
    assert not C.c19_handoff(ctx, dict(steps=["1. Ask the lender to reprice loan ..1234 from 16% (d001) to its current rate."]))


def test_the_auditor_agent_and_the_card_agent_carry_larger_output_caps():
    from smart_human.agent import platform_seed
    rows, _ = platform_seed.agents(Assets(), "m")
    by = {r["agentId"]: r for r in rows}
    assert by["finding_auditor"]["maxOutputTokens"] == 12000
    assert by["card_investigator"]["maxOutputTokens"] == 24000


def test_depth_rank_prefers_the_priced_personal_finding_and_survivor_is_the_deepest():
    from smart_human.agent.steps.s_cards_package import depth_rank
    deep = dict(finding_id="a", claims=[dict(text="x")], money_formula="f0101 * d001 / 100",
                steps=["1. Move 70,000 from account ..2663 to the loan by 2027-01-05."])
    thin = dict(finding_id="b", claims=[dict(text="x")], steps=["1. Contact the lender to confirm the penalty."])
    assert depth_rank(deep) > depth_rank(thin)


def test_findings_citing_the_same_facts_join_one_story_even_when_grouping_missed_it():
    from smart_human.agent.steps.s_cards_package import join_same_evidence
    rows = [dict(finding_id="a", claims=[dict(support=["f0433", "d021", "f1332"])]),
            dict(finding_id="b", claims=[dict(support=["f0433", "d021", "f0310"])]),
            dict(finding_id="c", claims=[dict(support=["f0900", "r_emergency_fund_months"])]),
            dict(finding_id="d", claims=[dict(support=["f0900", "r_emergency_fund_months", "f0433"])])]
    fields = join_same_evidence(rows, {"a": {"story": "car loan"}, "b": {"story": "consolidate"}, "c": {"story": "buffer"},
                                       "d": {"story": "other"}})
    assert fields["a"]["story"] == fields["b"]["story"] == "car loan"
    assert fields["c"]["story"] == "buffer" and fields["d"]["story"] == "other"   # one shared private id is not enough


class _SweepCtx:
    """A context with a stored sweep, the catalogue and the config; nothing else."""
    def __init__(self, items, probe=24):
        self.assets = Assets()
        self._cfg = dict(self.assets.json("investigator_cards_v1.json"))
        self._cfg["breadth_extra"] = dict(self._cfg.get("breadth_extra") or {}, pattern_probe=probe)
        self.store = {"cards/sweep.json": {"items": items}}
        outer = self
        class A:
            def json(s, name):
                return outer._cfg if name == "investigator_cards_v1.json" else outer.assets_real.json(name)
        self.assets_real = self.assets
        self.assets = A()

    def get(self, key):
        return self.store.get(key)


def test_a_pattern_the_sweep_could_not_settle_becomes_a_search_card():
    from smart_human.agent.tools.cards_platform import _probe_cards
    ids = [e["id"] for e in __import__("json").load(open("smart_human/agent/assets/catalogue.json"))["entries"]][:4]
    items = [dict(catalogue_id=ids[0], verdict="not_enough_data", candidates=[], evidence_ids=["f0001"], why="no bill data"),
             dict(catalogue_id=ids[1], verdict="does_not_apply", candidates=[]),
             dict(catalogue_id=ids[2], verdict="applies", candidates=["c1"]),
             dict(catalogue_id=ids[3], verdict="not_enough_data", candidates=[])]
    cards = _probe_cards(_SweepCtx(items), [])
    assert [c["catalogue_id"] for c in cards] == [ids[0], ids[3]]
    assert all(c["group"] == "patterns" and "search tools" in c["question"] for c in cards)
    assert cards[0]["evidence_ids"] == ["f0001"]


def test_the_probe_is_capped_and_can_be_switched_off():
    from smart_human.agent.tools.cards_platform import _probe_cards
    ids = [e["id"] for e in __import__("json").load(open("smart_human/agent/assets/catalogue.json"))["entries"]]
    items = [dict(catalogue_id=i, verdict="not_enough_data", candidates=[]) for i in ids]
    assert len(_probe_cards(_SweepCtx(items, probe=5), [])) == 5
    assert _probe_cards(_SweepCtx(items, probe=0), []) == []
