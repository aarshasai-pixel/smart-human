"""T3 · Calculators (docs/agent-v1/T3_calculators.md): every derived number comes from here (A1).

t3_calc(name, inputs) checks the inputs (cited numbers confirmed in their sources; transaction lists only from a ledger
filter), runs the one formula, stores the result under calc:<run>/<n> and returns it with formula, assumptions and
warnings. The writer and the auditor read results by ID (t3_get) and never recompute.
"""
import json

from smart_human.agent.core.errors import ToolError
from smart_human.agent.tools.base import S, schema
from smart_human.agent.tools.t3_calc import library  # noqa: F401  (registers the calculators)
from smart_human.agent.tools.t3_calc.inputs import check_inputs
from smart_human.agent.tools.t3_calc.registry import CALCS, Refuse


def calc(ctx, args):
    name = args.get("name")
    c = CALCS.get(name)
    if not c:
        raise ToolError("unknown_calculator", f"no calculator {name!r}; see t3_calc_list")
    if c.status == "not_ported":
        raise ToolError("not_ported", f"{name} lives in calc.py, which is not in this repo yet")
    inputs = args.get("inputs") or {}
    if isinstance(inputs, str):  # the model sends inputs as a JSON string (function-call schemas cannot hold free-form objects)
        try:
            inputs = json.loads(inputs)
        except ValueError as e:
            raise ToolError("bad_input", f"inputs is not valid JSON: {e}")
    if not isinstance(inputs, dict):
        raise ToolError("bad_input", "inputs must be a JSON object")
    try:
        vals, rec = check_inputs(ctx, c, inputs)
        out = c.fn(ctx, vals)
    except Refuse as e:
        raise ToolError(e.error, e.reason)
    calc_id = ctx.counter.next("calc")
    record = dict(calc_id=calc_id, calculator=name, version=c.version, status=c.status, inputs=rec, result=out["result"],
                  formula=c.formula, assumptions=c.assumptions, warnings=out.get("warnings", []))
    if out.get("timing_view"):
        record["timing_view"] = out["timing_view"]
    if out.get("rows_used"):
        record["inputs"]["rows_used"] = out["rows_used"]
    ctx.put(f"calc/{calc_id.rsplit('/', 1)[1]}.json", record)
    return record


def calc_list(ctx, args):
    return dict(calculators=[dict(name=c.name, version=c.version, status=c.status, answers=c.answers, formula=c.formula,
                                  assumptions=c.assumptions,
                                  inputs={k: (s if isinstance(s, str) else {kk: vv for kk, vv in s.items()}) for k, s in c.inputs.items()})
                             for c in sorted(CALCS.values(), key=lambda c: c.name)],
                input_kinds=dict(cited="{value, source}: the number and the ID of the item that states it",
                                 filter="a ledger filter: direction, payee_type, group, counterparty, lender, entity, account, from, to (YYYY-MM or date), is_lender, is_payout, amount_min, amount_max",
                                 param="a setting (month, days window, fee kind)",
                                 list="a list of objects, each with the fields shown"))


def get(ctx, args):
    cid = args.get("calc_id", "")
    run_part, _, n = cid.split(":", 1)[-1].rpartition("/")
    rec = ctx.get(f"calc/{n}.json") if cid.startswith("calc:") and run_part == ctx.run.run_id else None
    if not rec:
        raise ToolError("not_found", f"no calculator result {cid} in this run")
    return rec


def register(reg):
    reg.tool("t3_calc", "Compute a derived number (never do arithmetic yourself). Give the calculator name and its inputs: each number as "
             "{value, source} citing the item that states it, or a ledger filter so code pulls every transaction itself. Returns a calc_id to cite.",
             schema(dict(name=S("calculator name, see t3_calc_list"),
                         inputs=S('the inputs as a JSON object, e.g. {"balance": {"value": 2104.83, "source": "sms:U:000140"}, '
                                  '"debit": {"value": 4597, "source": "sms:U:000141"}} or {"filter": {"direction": "debit", "is_lender": true, "from": "2026-09", "to": "2026-09"}}')),
                    ["name", "inputs"]),
             roles=("investigator",))(calc)
    reg.tool("t3_calc_list", "Every calculator with its inputs, formula and assumptions.", schema({}), roles=("investigator",))(calc_list)
    reg.tool("t3_get", "Read a stored calculator result by calc_id.", schema(dict(calc_id=S()), ["calc_id"]),
             roles=("investigator", "auditor", "writer"))(get)
