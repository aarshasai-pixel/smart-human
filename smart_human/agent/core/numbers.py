"""The shared number finder (T6 §6 check 3; also used by T3's cited-input check and T4's number check).

extract(text) -> the numbers a claim states: ₹ amounts (with lakh / crore / k), percentages, counts (digits, and the words
two..twenty, twice, thrice). Skipped: years, dates, times, last-4s and masked numbers, vehicle and policy-like codes, IDs.
values(source) -> every number a source holds (text or JSON), read leniently: "Rs.8104.00", "₹8,104", "2,00,000", "2.00 lakh".
found(number, values) -> True when a source value matches within the precision the claim was written in (at least 0.5):
"₹8,104" needs 8103.5–8104.5; "₹1.20 lakh" needs 119,500–120,500. A percentage also matches its fraction (36% = 0.36).
The word "one" is not read as a count: it is too common in prose to trace ("one of", "no one").
"""
import json
import re

MULT = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "l": 1e5, "cr": 1e7, "crore": 1e7, "crores": 1e7, "k": 1e3,
        "thousand": 1e3}
WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
         "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
         "nineteen": 19, "twenty": 20, "twice": 2, "thrice": 3}
MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"

SKIP = [
    re.compile(r"\b(?:sms|email|doc|bureau|app|txn|fact|user|calc|count|ref|howto|find|chk|q):\S+", re.I),  # cited IDs
    re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?(?:T[\d:.+]+)?\b"),                                        # ISO dates, months
    re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b"),                                              # 17/10/2026
    re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\s+" + MONTHS + r"(?:\s*,?\s*\d{2,4})?", re.I),              # 17 Oct 2026
    re.compile(r"\b" + MONTHS + r"\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{4})?\b", re.I),              # Oct 17, 2026
    re.compile(r"\b" + MONTHS + r"\s*'?\d{2,4}\b", re.I),                                              # Oct 2026
    re.compile(r"\b\d{1,2}(?:st|nd|rd|th)\b", re.I),                                                   # the 4th
    re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b"),                                                       # times
    re.compile(r"(?:…|\.{2,}|\*+|[xX]{2,}|#)\s*\d{2,6}\b"),                                           # masked numbers …2953
    re.compile(r"\b(?:ending(?:\s+in)?|last\s*(?:4|four)(?:\s*digits)?|a/?c(?:\s*no\.?)?|card|loan|account|acct)\s*[:#]?\s*(?:no\.?\s*)?[xX*.…]*\d{3,4}\b", re.I),
    re.compile(r"\b[A-Z]{2}\s?\d{1,2}\s?[A-Z]{0,3}\s?(?:…|\.{2,})?\s?\d{1,4}\b"),                    # vehicle numbers
    re.compile(r"\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{6,}\b"),                     # codes: policy, ref
]
YEAR = re.compile(r"(?<![\d.,₹])\b(?:19|20)\d{2}\b(?![\d,%])")
AMOUNT = re.compile(r"(?:₹|\brs\.?|\binr)\s*(" + NUM + r")\s*(lakhs?|lacs?|l|crores?|cr|k|thousand)?\b", re.I)
AMOUNT_WORD = re.compile(r"(?<![\w.])(" + NUM + r")\s*(lakhs?|lacs?|crores?|cr)\b", re.I)
PERCENT = re.compile(r"(?<![\w.])(" + NUM + r")\s*(%|per\s*cent\b|percent\b)", re.I)
COUNT = re.compile(r"(?<![\w.,])(" + NUM + r")(?![\w,]|\.\d)")
WORD = re.compile(r"\b(" + "|".join(WORDS) + r")\b", re.I)


def _f(s):
    return float(str(s).replace(",", ""))


def _precision(raw):
    """Half a unit of the last digit written: '8,104' -> 0.5, '1.20' -> 0.005, '7.4' -> 0.05."""
    raw = str(raw).replace(",", "")
    return 0.5 * 10 ** -len(raw.split(".")[1]) if "." in raw else 0.5


def _overlaps(span, spans):
    return any(span[0] < e and s < span[1] for s, e in spans)


def extract(text):
    text = str(text or "")
    out, taken = [], []
    for m in AMOUNT.finditer(text):
        mult = MULT.get((m.group(2) or "").lower(), 1)
        out.append(dict(value=_f(m.group(1)) * mult, kind="amount", raw=m.group(0).strip(), span=m.span(),
                        tol=max(0.5, _precision(m.group(1)) * mult)))
        taken.append(m.span())
    for m in AMOUNT_WORD.finditer(text):
        if not _overlaps(m.span(), taken):
            mult = MULT[m.group(2).lower()]
            out.append(dict(value=_f(m.group(1)) * mult, kind="amount", raw=m.group(0), span=m.span(),
                            tol=max(0.5, _precision(m.group(1)) * mult)))
            taken.append(m.span())
    for m in PERCENT.finditer(text):
        if not _overlaps(m.span(), taken):
            out.append(dict(value=_f(m.group(1)), kind="percent", raw=m.group(0), span=m.span(), tol=max(0.5, _precision(m.group(1)))))
            taken.append(m.span())
    skip = [m.span() for rx in SKIP for m in rx.finditer(text)] + [m.span() for m in YEAR.finditer(text)]
    for m in COUNT.finditer(text):
        sp = m.span(1)
        if _overlaps(sp, taken) or _overlaps(sp, skip):
            continue
        out.append(dict(value=_f(m.group(1)), kind="count", raw=m.group(1), span=sp, tol=_precision(m.group(1))))
        taken.append(sp)
    for m in WORD.finditer(text):
        if not _overlaps(m.span(), taken):
            out.append(dict(value=float(WORDS[m.group(1).lower()]), kind="count", raw=m.group(1), span=m.span(), tol=0.5))
    return sorted(out, key=lambda n: n["span"])


VALUE = re.compile(r"(" + NUM + r")\s*(lakhs?|lacs?|crores?|cr|k)?(?![\w])", re.I)


def values(source):
    """Every number in a source: a text, or a JSON value (numbers, and numbers inside its strings)."""
    vals = []
    if isinstance(source, bool) or source is None:
        return vals
    if isinstance(source, (int, float)):
        return [float(source)]
    if isinstance(source, dict):
        for k, v in source.items():
            vals += values(v)
        return vals
    if isinstance(source, (list, tuple)):
        for v in source:
            vals += values(v)
        return vals
    for m in VALUE.finditer(str(source)):
        try:
            v = _f(m.group(1))
        except ValueError:
            continue
        vals.append(v)
        if m.group(2):
            vals.append(v * MULT[m.group(2).lower()])
    return vals


def found(number, vals):
    v, tol = number["value"], number.get("tol", 0.5)
    for s in vals:
        if abs(s - v) <= tol:
            return True
        if number["kind"] == "percent" and abs(s * 100 - v) <= tol:
            return True
    return False


def as_text(obj):
    return obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
