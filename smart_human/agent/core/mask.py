"""Masking (P13), one module for T1, T2 and run prep (T1 rule 4, T2 rule 4, W2-01 §3.1).

  account and card numbers, any run of 9+ digits  -> "…" + last 4 digits
  mobile numbers                                  -> [phone]
  Aadhaar (4-4-4), PAN                            -> [aadhaar], [pan] (removed)
  email addresses                                 -> [email]
  third-party personal names                      -> [person N], the same token for the same name within a user
Amounts, dates, merchant and institution names are not masked. Unmasked text never leaves the tools.
"""
import re

EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
AADHAAR = re.compile(r"(?<!\d)\d{4}[ -]\d{4}[ -]\d{4}(?!\d)")
PHONE = re.compile(r"(?<![\d\w])(?:\+91[\s-]?|91[\s-]|0)?[6-9]\d{4}[\s-]?\d{5}(?![\d])")
LONG_DIGITS = re.compile(r"(?<![\d.,])\d{9,}(?![\d])")


def _norm_name(n):
    return re.sub(r"\s+", " ", str(n or "")).strip().lower()


class Masker:
    """Built once per user from the user's private name list. Tokens are stable: names sorted, numbered from 1."""

    def __init__(self, names=()):
        uniq = sorted({_norm_name(n) for n in names if n and len(_norm_name(n)) >= 3})
        self.tokens = {n: f"[person {i + 1}]" for i, n in enumerate(uniq)}
        # longest first, so "ravi kumar singh" wins over "ravi kumar"
        pats = sorted(uniq, key=len, reverse=True)
        self.name_rx = re.compile(r"(?<!\w)(" + "|".join(r"\s+".join(map(re.escape, p.split(" "))) for p in pats) + r")(?!\w)",
                                  re.I) if pats else None
        self.counts = dict(email=0, pan=0, aadhaar=0, phone=0, digits=0, names=0)

    def token_for(self, name):
        return self.tokens.get(_norm_name(name))

    def text(self, s):
        if not isinstance(s, str) or not s:
            return s
        c = self.counts

        def sub(rx, repl, key, t):
            out, n = rx.subn(repl, t)
            c[key] += n
            return out

        s = sub(EMAIL, "[email]", "email", s)
        if self.name_rx:
            s = sub(self.name_rx, lambda m: self.tokens.get(_norm_name(m.group(1)), "[person]"), "names", s)
        s = sub(PAN, "[pan]", "pan", s)
        s = sub(AADHAAR, "[aadhaar]", "aadhaar", s)
        s = sub(PHONE, "[phone]", "phone", s)
        s = sub(LONG_DIGITS, lambda m: "…" + m.group(0)[-4:], "digits", s)
        return s

    def obj(self, x):
        """Mask every string inside a JSON value (dict keys too, when they look like text)."""
        if isinstance(x, str):
            return self.text(x)
        if isinstance(x, list):
            return [self.obj(v) for v in x]
        if isinstance(x, dict):
            return {(self.text(k) if isinstance(k, str) else k): self.obj(v) for k, v in x.items()}
        return x


def leaks(s):
    """What unmasked personal data a text still holds (used by tests and the Tier 0 check)."""
    s = str(s)
    return [name for name, rx in (("phone", PHONE), ("digits", LONG_DIGITS), ("pan", PAN), ("aadhaar", AADHAAR), ("email", EMAIL))
            if rx.search(s)]
