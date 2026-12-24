"""Safe arithmetic over cited ids. The model writes a formula; code computes it.

Allowed names: fact ids (f0001), derived ids (d001), reference ids (r_bank_home_loan_rate).
Allowed functions: min, max, abs, round, emi(principal, annual_rate_pct, months),
interest_total(principal, annual_rate_pct, months), months(n) (identity, for readability).
"""
import ast
import math
import re

ID = re.compile(r"^(f\d{4}[a-z]?|d\d{3}|w\d{3}|r_[a-z0-9_]+)$")


def emi(principal, annual_rate_pct, months):
    principal, months = float(principal), int(round(float(months)))
    if months <= 0:
        raise ValueError("months must be positive")
    r = float(annual_rate_pct) / 1200.0
    if r == 0:
        return principal / months
    return principal * r * (1 + r) ** months / ((1 + r) ** months - 1)


def interest_total(principal, annual_rate_pct, months):
    return emi(principal, annual_rate_pct, months) * int(round(float(months))) - float(principal)


def implied_rate(principal, payment, months):
    """Annual % rate that makes `payment` repay `principal` in `months` (bisection)."""
    principal, payment, months = float(principal), float(payment), int(months)
    if principal <= 0 or payment <= 0 or months <= 0 or payment * months <= principal:
        return None
    lo, hi = 0.0, 200.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if emi(principal, mid, months) > payment:
            hi = mid
        else:
            lo = mid
    return round((lo + hi) / 2, 2)


def balance_after(principal, annual_rate_pct, payment, n):
    """Balance left after n equal monthly payments."""
    r = float(annual_rate_pct) / 1200.0
    if r == 0:
        return principal - payment * n
    g = (1 + r) ** n
    return principal * g - payment * (g - 1) / r


def implied_rate_paid(principal, payment, n_paid, outstanding):
    """Annual % rate at which n_paid payments of `payment` take `principal` down to `outstanding` (bisection).
    None when the numbers cannot fit (e.g. more repaid than the payments allow)."""
    principal, payment, outstanding, n = float(principal), float(payment), float(outstanding), int(n_paid)
    if principal <= 0 or payment <= 0 or n <= 0 or outstanding < 0 or outstanding >= principal:
        return None
    if balance_after(principal, 0.0, payment, n) > outstanding:
        return None                      # even at 0% the payments would not repay that much: not an amortising EMI
    lo, hi = 0.0, 200.0
    if balance_after(principal, hi, payment, n) < outstanding:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        if balance_after(principal, mid, payment, n) > outstanding:
            hi = mid
        else:
            lo = mid
    return round((lo + hi) / 2, 2)


FUNCS = {"min": min, "max": max, "abs": abs, "round": round, "emi": emi,
         "interest_total": interest_total, "months": lambda n: n}
_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd, ast.Mod)


class CalcError(ValueError):
    pass


def evaluate(formula, resolve):
    """Returns {"value": float, "inputs": {id: value}}. `resolve(id)` -> number or None."""
    if not formula or not isinstance(formula, str):
        raise CalcError("empty formula")
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError as exc:
        raise CalcError(f"bad formula: {exc.msg}") from exc
    inputs = {}

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if not ID.match(node.id):
                raise CalcError(f"unknown name {node.id}: use fact, derived or reference ids only")
            v = resolve(node.id)
            if v is None:
                raise CalcError(f"{node.id} has no single number")
            inputs[node.id] = v
            return float(v)
        if isinstance(node, ast.BinOp) and isinstance(node.op, _OPS):
            a, b = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                if b == 0:
                    raise CalcError("division by zero")
                return a / b
            if isinstance(node.op, ast.Mod):
                return a % b
            if isinstance(node.op, ast.Pow):
                if abs(b) > 12:
                    raise CalcError("exponent too large")
                return a ** b
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS and not node.keywords:
            return float(FUNCS[node.func.id](*[ev(a) for a in node.args]))
        raise CalcError(f"not allowed in a formula: {ast.dump(node)[:60]}")

    try:
        value = ev(tree)
    except CalcError:
        raise
    except (ValueError, TypeError, OverflowError, ZeroDivisionError) as exc:
        raise CalcError(str(exc)) from exc
    if value is None or math.isnan(value) or math.isinf(value):
        raise CalcError("result is not a number")
    return {"value": round(value, 2), "inputs": inputs}


def ids_in(formula):
    return re.findall(r"\b(f\d{4}[a-z]?|d\d{3}|w\d{3}|r_[a-z0-9_]+)\b", formula or "")
