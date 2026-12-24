"""Public-price query guard: a query may name a provider, product, plan or public rule.

Never a name, plate, account, customer id, policy number, PAN, phone, email, IFSC, a masked number,
or an amount of 4+ digits. Ported from the v1 query_allowed helper and the identifier patterns.
"""
import re

_WEB_BLOCK = re.compile(r"(?i)(f\d{3,})|(@)|(₹)|(rs\.?\s*\d)|(\b(?:account|policy|vehicle)\b.{0,16}\d)")
PLATE = re.compile(r"(?i)\b[a-z]{2}\s?\d{1,2}\s?[a-z]{1,3}\s?\d{1,4}\b")
PAN = re.compile(r"(?i)\b[a-z]{5}\d{4}[a-z]\b")
IFSC = re.compile(r"(?i)\b[a-z]{4}0[a-z0-9]{6}\b")
MASK = re.compile(r"(?:\.\.|XX|xx|\*\*)\d")
ID_WORDS = re.compile(r"(?i)\b(customer id|hrms|ptin|policy no|account no|a/c|registration no|chassis|engine no|aadhaar|pan)\b")


def query_allowed(query):
    """A web query may name a public institution, scheme, or rule. It may not carry a person's facts."""
    if not query or len(query) > 240:
        return False
    if _WEB_BLOCK.search(query):
        return False
    for number in re.findall(r"\d+", query):
        if len(number) == 4 and number.startswith(("19", "20")):
            continue
        if len(number) >= 4:
            return False
    return True


def query_problem(query, names=()):
    """None when the query is safe; otherwise a short reason."""
    if not query_allowed(query):
        return "carries an amount of 4+ digits, an id, or a symbol"
    for rx, why in ((PLATE, "vehicle plate"), (PAN, "PAN"), (IFSC, "IFSC"), (MASK, "masked number"),
                    (ID_WORDS, "an identifier")):
        if rx.search(query):
            return why
    toks = set(re.findall(r"[a-z]{3,}", (query or "").lower()))
    if toks & {n.lower() for n in names if n and len(n) >= 3}:
        return "a person's name"
    return None
