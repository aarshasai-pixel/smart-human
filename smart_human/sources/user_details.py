"""N1 identity API: the holder's PAN, date of birth, name and emails from getuserdetailsbyphone (flow v2, N1 / N8A).

The API is keyed on a registered phone. Phones come from the credit report (phoneNumbers) and the bills (customerPhoneNumber).
Only parsed fields are kept; the raw response is never written to disk. The parsed fields go to the common identity store <user>/_private/kyc.json (common/kyc.py),
which is deleted with the user's data. N8A merges them with the credit report and the bills.

No function here does work at import time; `fetch_user_details` takes the POST function so tests need no network.
"""
import json, re
from datetime import date, datetime

URL = "https://getuserdetailsbyphone-zn6mbtczxq-el.a.run.app/"  # default; the collector passes settings.user_details_url
PAN_RE = re.compile(r"(?<![A-Z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Z0-9])")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PAN_KEYS = ("panNumber", "pan_number", "pan", "PAN")
DOB_KEYS = ("panDOB", "dob", "dateOfBirth", "birthDate", "date_of_birth")
NAME_KEYS = ("fullName", "userName", "customerName", "name")
EMAIL_KEYS = ("email", "emailId", "email_id", "emailAddress")
DOB_FORMATS = ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%y", "%d/%m/%y", "%d %b %Y", "%d %B %Y", "%Y%m%d", "%d%m%Y")


def norm_phone(v):
    """A 10-digit Indian mobile number, or None (landlines, short and long numbers are not registered mobiles)."""
    d = re.sub(r"\D", "", str(v or ""))
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    elif len(d) == 11 and d.startswith("0"):
        d = d[1:]
    return d if len(d) == 10 and d[0] in "6789" else None


def phones_from(credit_report=None, bills=None):
    """Registered phones in source order, normalised and deduplicated."""
    out = []
    for row in ((credit_report or {}).get("data") or {}).get("phoneNumbers") or []:
        out.append(norm_phone(row.get("phoneNumber") if isinstance(row, dict) else row))
    for item in (bills or {}).get("data") or []:
        if isinstance(item, dict):
            out.append(norm_phone(item.get("customerPhoneNumber")))
            out.append(norm_phone((item.get("customerParams") or {}).get("Registered Mobile Number")))
    return list(dict.fromkeys(p for p in out if p))


def norm_dob(v, today=None):
    """ISO date, or None when it is not a real past date (a rejected value is the caller's to log)."""
    s = str(v or "").strip()
    if not s:
        return None
    s = s[:10] if re.match(r"\d{4}-\d{2}-\d{2}T", s) else s
    for f in DOB_FORMATS:
        try:
            d = datetime.strptime(s, f).date()
        except ValueError:
            continue
        if 1900 <= d.year and d <= (today or date.today()):
            return d.isoformat()
        return None
    return None


def _walk(o):
    """Every (key, value) in a nested dict/list, depth first."""
    stack = [o]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                yield k, v
                stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)


def _strings(o):
    for _, v in _walk(o):
        if isinstance(v, str):
            yield v


def parse_user_details(body, today=None):
    """Parsed identity from one response body. Never raises; unknown shapes give empty lists.
    Returns {names, pans, dobs, emails, rejected} where `rejected` counts values dropped as invalid, by kind."""
    names, pans, dobs, emails = [], [], [], []
    rejected = {"pan": 0, "dob": 0, "email": 0}
    for k, v in _walk(body):
        if not isinstance(v, (str, int)) or isinstance(v, bool):
            continue
        s = str(v).strip()
        if not s:
            continue
        if k in PAN_KEYS:
            p = s.upper()
            if PAN_RE.fullmatch(p):
                pans.append(p)
            else:
                rejected["pan"] += 1
        elif k in DOB_KEYS:
            d = norm_dob(s, today)
            if d:
                dobs.append(d)
            else:
                rejected["dob"] += 1
        elif k in EMAIL_KEYS:
            if EMAIL_RE.match(s):
                emails.append(s.lower())
            else:
                rejected["email"] += 1
        elif k in NAME_KEYS and isinstance(v, str) and not re.search(r"\d", s):
            names.append(re.sub(r"\s+", " ", s))
    if not pans:  # no PAN key: a PAN-shaped string anywhere in the body counts, as in smart-agent
        pans = [m for s in _strings(body) for m in PAN_RE.findall(s.upper())]
    if isinstance(body, dict):  # first + last name given separately
        first = next((str(v).strip() for k, v in _walk(body) if k in ("firstName", "first_name") and v), "")
        last = next((str(v).strip() for k, v in _walk(body) if k in ("lastName", "last_name") and v), "")
        if first and last:
            names.append(f"{first} {last}")
    uniq = lambda xs: list(dict.fromkeys(xs))
    return dict(names=uniq(names), pans=uniq(pans), dobs=uniq(dobs), emails=uniq(emails), rejected=rejected)


def fetch_user_details(phones, post, today=None, url=URL):
    """Call the API once per distinct registered phone until a PAN and a date of birth are both found.
    `post(url, body)` returns (http_status, raw_bytes). Returns (parsed, report). The report never holds a value.
    parsed.conflicts lists a field that came back with more than one value (kept, never overwritten)."""
    phones = list(dict.fromkeys(p for p in (norm_phone(x) for x in phones or []) if p))
    rep = dict(status="no_phone", phones_tried=0, calls=[])
    parsed = dict(names=[], pans=[], dobs=[], emails=[], rejected={"pan": 0, "dob": 0, "email": 0}, conflicts=[])
    if not phones:
        return parsed, rep
    rep["status"] = "failed"
    for ph in phones:
        call = dict(phone_last4=ph[-4:])
        rep["phones_tried"] += 1
        try:
            code, raw = post(url, {"phone": ph})
            call["http"] = code
            body = json.loads(raw)
            if code != 200:
                call["status"] = "failed"
            else:
                got = parse_user_details(body, today)
                call["status"] = "ok"
                call["fields"] = {k: len(got[k]) for k in ("names", "pans", "dobs", "emails")}
                for k in ("names", "pans", "dobs", "emails"):
                    parsed[k] = list(dict.fromkeys(parsed[k] + got[k]))
                for k in parsed["rejected"]:
                    parsed["rejected"][k] += got["rejected"][k]
        except Exception as e:  # a bad body or a network error is a failed call, never an exception
            call["status"] = "failed"
            call["error"] = type(e).__name__
        rep["calls"].append(call)
        if parsed["pans"] and parsed["dobs"]:
            break
    ok = [c for c in rep["calls"] if c["status"] == "ok"]
    if ok:
        rep["status"] = "ok" if any(parsed[k] for k in ("names", "pans", "dobs", "emails")) else "ok_no_identity_fields"
    parsed["conflicts"] = [k for k in ("pans", "dobs") if len(parsed[k]) > 1]
    return parsed, rep
