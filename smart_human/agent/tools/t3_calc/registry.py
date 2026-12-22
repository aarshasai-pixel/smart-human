"""The calculator registry (T3 §5–§8). A calculator is a plain function with a declared input spec, one formula and its
assumptions, and a version; a changed formula gets a new version (rule 7).

Input kinds (T3 §4):
  cited        {"value": <number>, "source": "<ID>"}: code opens the source and checks the number is in it
  filter       a ledger filter: code pulls every matching row and lists the row IDs used
  param        a setting that is not data (a month, a window in days, a fee kind): passed as is
  list         a list of objects, each with its own spec (e.g. debts: [{name: param, yearly_rate: cited}])
status: built (from the spec) | spec_derived (formula written in the spec; replace with calc.py's when it arrives) |
        not_ported (in calc.py, which is not in this repo yet: returns an error)
"""
from dataclasses import dataclass, field

CALCS = {}


@dataclass
class Calculator:
    name: str
    version: int
    inputs: dict
    formula: str
    assumptions: list = field(default_factory=list)
    answers: str = ""
    fn: object = None
    status: str = "built"


def calculator(name, inputs, formula, answers="", assumptions=(), version=1, status="built"):
    def wrap(fn):
        CALCS[name] = Calculator(name, version, inputs, formula, list(assumptions), answers, fn, status)
        return fn
    return wrap


def not_ported(name, answers):
    CALCS[name] = Calculator(name, 0, {}, "in calc.py (not in this repo yet)", [], answers, None, "not_ported")


class Refuse(Exception):
    """Missing or inconsistent inputs: the calculator refuses rather than guesses (rule 3)."""

    def __init__(self, error, reason):
        super().__init__(reason)
        self.error, self.reason = error, reason
