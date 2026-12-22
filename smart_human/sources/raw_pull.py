"""Raw-data collection (the facts job's first stage): pull one user's data from the sources and write the per-user
input folder the nodes read (the same layout the sheet reader writes).

    collect(Pull(user=..., received=..., users=..., sms_table=..., ...)) -> one summary line
    raises CollectError(summary) when a source failed (the user then fails stage n0_inputs)

Sources (the production design in the handoff, N1 decision 6, minus the email table, which is a folder for now):
  SMS      BigQuery table with columns user_id, sender_id, sms_txn_timestamp_ist, sms_read_timestamp_ist, source, message_id, body, timestamp.
           Exact copies (same user, sender, transaction time and body) are collapsed to the latest capture; the count before and after is reported.
  APIs     the GoodScore app APIs (credit report, bills, subscription, transactions, score trend, score changes, score plan, loan offers), one POST each with
           {userId}; no token. A response is accepted only when the API says status/success is true. Each is written as it came to chat_api_<received>/.
  Emails   a folder of .eml files (Gmail export) with attachments/<message id>/<file>; parsed like the sheet reader did.
           Or (emails_table) a BigQuery table of Gmail messages (goodscore_poc.gmail_messages: user_id, gmail_message_id,
           internal_date, from_email, to_email, subject, body_text, snippet, label_ids, thread_id) with the attachment files in a
           folder <message id>/<file> (the gmail-inbox-export bucket, fetched by the caller).
  App data (api_table) instead of calling the APIs: one row per user in a BigQuery table of stored API responses
           (instinct.user_api_bundle), written as the same chat_api_<received>/ files. No row: reported, no API is called.
  PDFs     the folder of unlocked PDFs (unlocking is a separate step).
Credentials: the service's Google credentials (google-auth; locally, gcloud application-default login).
Writes <users>/<uid>/: sms.jsonl, emails.jsonl, attachments_index.jsonl, attachments/, unlocked/, chat_api_<received>/<api>.json, import_report.json.
Nothing is invented: a source that fails is reported in import_report.json and the others still run.
"""
import collections, email, email.header, email.utils, hashlib, html, json, os, re, shutil, time, urllib.error, urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from smart_human.sources import kyc
from smart_human.sources import user_details as n1_user_details

IST = timezone(timedelta(hours=5, minutes=30))
SCOPE = "https://www.googleapis.com/auth/cloud-platform"


# The GoodScore app APIs (production services; staging reads them too).
USERS_API = "https://goodscore-zn6mbtczxq-el.a.run.app/users/"
RUN_URL = "https://{}-zn6mbtczxq-el.a.run.app/"  # Cloud Run functions, "{}" is the function name
LOAN_OFFERS_URL = "https://personal-loan.goodscore.io/loan/offers/get"


def app_apis(users_api=USERS_API, run_url=RUN_URL, loan_offers_url=LOAN_OFFERS_URL):
    """api name -> (url, id key, file name in chat_api_<date>/ as the older API dumps named it)."""
    G, RUN = users_api, run_url
    return {
        "credit_report": (RUN.format("getcreditreportv3"), "userId", "credit_report.json"),
        "prefetched_bill": (RUN.format("getprefetchedbillnew"), "userId", "bills.json"),
        "subscription": (RUN.format("autopayhomepageactionsv2"), "userId", "subscription.json"),
        "transaction_history": (RUN.format("getoveralltransactionhistory"), "userId", "transactions.json"),
        "score_trend": (G + "get-credit-report/", "user_id", "score_trend.json"),
        "score_changes": (G + "report-changes/", "user_id", "score_changes.json"),
        "score_plan": (G + "get-score-improvement-plan-v3/", "user_id", "score_plan.json"),
        "loan_offers": (loan_offers_url, "userId", "loan_offers.json"),
    }


@dataclass
class Pull:
    """One user's collection. Field names are the old command-line options."""
    user: str
    received: str
    users: str                 # the folder holding <uid>/
    sms_table: str
    bq_project: str
    sms_start: str             # SMS window (transaction time, IST), start included
    sms_end: str               # end excluded
    apis: dict = field(default_factory=dict)  # app_apis(...)
    user_details_url: str = n1_user_details.URL
    emails: str = None         # folder of .eml files + attachments/<id>/...
    unlocked: str = None       # folder of unlocked PDFs
    no_sms: bool = False
    no_api: bool = False
    no_identity_api: bool = False
    emails_table: str = None   # BigQuery table of Gmail messages, instead of an .eml folder
    attachments: str = None    # folder <message id>/<file> for emails_table
    api_table: str = None      # BigQuery table of stored API responses, instead of calling the APIs


class CollectError(RuntimeError):
    """A source failed; the message is the collection's summary line."""


def from_settings(s, user, received, users, emails=None, unlocked=None, sms_start=None, sms_end=None, sms_table=None,
                  emails_table=None, attachments=None, api_table=None):
    return Pull(user=user, received=received, users=users, sms_table=sms_table or s.sms_table, bq_project=s.project,
                sms_start=sms_start or s.sms_start, sms_end=sms_end or s.sms_end,
                apis=app_apis(), user_details_url=n1_user_details.URL,
                emails=emails, unlocked=unlocked, emails_table=emails_table, attachments=attachments, api_table=api_table)


# ------------------------------------------------------------------ credentials
_TOK = {"t": None, "at": 0.0}


def access_token():
    if _TOK["t"] and time.time() - _TOK["at"] < 2400:
        return _TOK["t"]
    import google.auth, google.auth.transport.requests  # noqa: E401
    try:
        creds, _ = google.auth.default(scopes=[SCOPE])
        creds.refresh(google.auth.transport.requests.Request())
        tok = creds.token
    except Exception as e:
        raise RuntimeError(f"no Google credentials ({type(e).__name__}: {e}); locally run `gcloud auth application-default login`")
    if not tok:
        raise RuntimeError("no Google credentials: locally run `gcloud auth application-default login`")
    _TOK.update(t=tok, at=time.time())
    return tok


def http(url, body=None, method="POST", headers=None, timeout=120):
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# ------------------------------------------------------------------ SMS from BigQuery
def bq_query(project, sql, params, timeout_ms=120000):
    """Run a parameterised query through the BigQuery REST API; returns (field names, rows as lists of strings or None)."""
    qp = [dict(name=k, parameterType=dict(type=t), parameterValue=dict(value=v)) for k, (t, v) in params.items()]
    base = f"https://bigquery.googleapis.com/bigquery/v2/projects/{project}"
    auth = lambda: {"Authorization": "Bearer " + access_token()}
    code, raw = http(base + "/queries", dict(query=sql, useLegacySql=False, parameterMode="NAMED", queryParameters=qp, timeoutMs=timeout_ms, maxResults=10000), headers=auth())
    if code != 200:
        raise RuntimeError(f"BigQuery HTTP {code}: {raw[:300].decode(errors='replace')}")
    j = json.loads(raw)
    job = j["jobReference"]
    while not j.get("jobComplete"):
        time.sleep(2)
        code, raw = http(base + f"/queries/{job['jobId']}?location={job.get('location', '')}&timeoutMs=60000&maxResults=10000", method="GET", headers=auth())
        if code != 200:
            raise RuntimeError(f"BigQuery HTTP {code}: {raw[:300].decode(errors='replace')}")
        j = json.loads(raw)
    names = [f["name"] for f in j["schema"]["fields"]]
    rows = []
    while True:
        rows += [[c.get("v") for c in r["f"]] for r in j.get("rows", [])]
        if not j.get("pageToken"):
            break
        code, raw = http(base + f"/queries/{job['jobId']}?location={job.get('location', '')}&pageToken={j['pageToken']}&maxResults=10000", method="GET", headers=auth())
        if code != 200:
            raise RuntimeError(f"BigQuery HTTP {code}: {raw[:300].decode(errors='replace')}")
        j = json.loads(raw)
    return names, rows


def to_ist(v):
    """A BigQuery DATETIME ('2026-04-01T00:38:53.706', India wall time) or TIMESTAMP (epoch seconds) as an aware IST datetime; None when empty."""
    if v in (None, ""):
        return None
    s = str(v)
    if re.fullmatch(r"-?\d+(\.\d+)?(E\d+)?", s):  # TIMESTAMP: seconds since the epoch
        return datetime.fromtimestamp(float(s), IST)
    return datetime.fromisoformat(s.replace(" ", "T")).replace(tzinfo=IST)


def sms_row(uid, r, seen):
    """One BigQuery row (dict by column) in the sms.jsonl contract. msg_id is bq:<message_id>, or bq:h<hash> when the table gives none or a repeat;
    the raw citation of this message everywhere downstream is SMS!<that id>."""
    t, rt = to_ist(r["sms_txn_timestamp_ist"]), to_ist(r.get("sms_read_timestamp_ist"))
    mid = str(r.get("message_id") or "").strip()
    if not mid or mid in seen:
        mid = "h" + hashlib.sha1(f"{r.get('sender_id')}|{r['sms_txn_timestamp_ist']}|{r.get('body')}".encode()).hexdigest()[:10]
    seen.add(mid)
    return dict(user_id=uid, msg_id=f"bq:{mid}", ts=t.strftime("%Y-%m-%d %H:%M:%S"), ts_iso=t.isoformat(), read_ts_iso=rt.isoformat() if rt else None,
                sender_id=r.get("sender_id"), body=r.get("body"), source=r.get("source"))


def pull_sms(a, out):
    cols = "user_id, sender_id, sms_txn_timestamp_ist, sms_read_timestamp_ist, source, message_id, body"
    params = {"uid": ("STRING", a.user), "start": ("DATETIME", a.sms_start), "end": ("DATETIME", a.sms_end)}
    base = f"FROM `{a.sms_table}` WHERE user_id = @uid AND sms_txn_timestamp_ist >= @start AND sms_txn_timestamp_ist < @end"
    _, c = bq_query(a.bq_project, f"SELECT COUNT(*) n {base}", params)
    raw_n = int(c[0][0])
    names, rows = bq_query(a.bq_project, f"SELECT {cols} {base} QUALIFY ROW_NUMBER() OVER (PARTITION BY user_id, sender_id, sms_txn_timestamp_ist, body "
                           f"ORDER BY timestamp DESC) = 1 ORDER BY sms_txn_timestamp_ist", params)
    seen, recs, drops, by = set(), [], collections.Counter(), collections.Counter()
    for v in rows:
        r = dict(zip(names, v))
        if not str(r.get("body") or "").strip():
            drops["empty_body"] += 1
            continue
        try:
            if to_ist(r["sms_txn_timestamp_ist"]) is None:
                drops["no_timestamp"] += 1
                continue
            rec = sms_row(a.user, r, seen)
        except (ValueError, OverflowError):  # an unreadable transaction or read time: one dropped row, counted, never a failed pull
            drops["bad_timestamp"] += 1
            continue
        recs.append(rec)
        by[rec["ts"][:7]] += 1
    with open(os.path.join(out, "sms.jsonl"), "w") as f:
        for rec in recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    copies = raw_n - len(rows)
    dropped = dict(drops)
    if copies:
        dropped["exact_copy_same_sender_ts_body"] = copies
    return dict(fetched_at=datetime.now(IST).isoformat(timespec="seconds"), source=a.sms_table, window=[a.sms_start, a.sms_end], raw_rows=raw_n, rows=len(recs),
                dropped=dropped, adds_up=(len(recs) + sum(dropped.values()) == raw_n), first=min(by) if by else None, last=max(by) if by else None, by_month=dict(sorted(by.items())))


# ------------------------------------------------------------------ APIs
def pull_user_details(a, out, d):
    """The holder's PAN, DOB, name and emails (getuserdetailsbyphone), keyed on the phones in the credit report and bills.
    Only parsed fields are written (<user>/_private/kyc_api.json); the raw response never is. Returns the report entry."""
    def load(fn):
        try:
            return json.load(open(os.path.join(d, fn)))
        except Exception:
            return None
    phones = n1_user_details.phones_from((load("credit_report.json") or {}).get("body", load("credit_report.json")),
                                         (load("bills.json") or {}).get("body", load("bills.json")))
    parsed, r = n1_user_details.fetch_user_details(phones, lambda url, body: http(url, body, timeout=60), url=a.user_details_url)
    entry = dict(file=None, status="ok" if r["status"] in ("ok", "ok_no_identity_fields") else "failed", detail=r["status"],
                 phones_tried=r["phones_tried"], calls=r["calls"], fields={k: len(parsed[k]) for k in ("names", "pans", "dobs", "emails")},
                 rejected=parsed["rejected"], conflicts=parsed["conflicts"])
    if r["status"] == "no_phone":
        entry["status"] = "skipped"
    if entry["status"] == "ok":
        st = kyc.load(out)  # the common identity store; a consent block already there is kept
        for f in ("names", "pans", "dobs", "emails"):
            for v in parsed[f]:
                st.add(f, v, "holder", "api:user_details")
        for ph in phones:  # the phones the credit report and bills register to the user
            st.add("mobiles", ph, "holder", "api:registered_phones")
        st.save()
        entry["file"] = "_private/kyc.json"
    return entry


def pull_apis(a, out):
    d = os.path.join(out, f"chat_api_{a.received}")
    os.makedirs(d, exist_ok=True)
    rep = {}
    for name, (url, key, fn) in a.apis.items():
        try:
            code, raw = http(url, {key: a.user}, headers={"ASSUME-IDENTITY": "false"}, timeout=60)
            try:
                j = json.loads(raw)
                ok = code == 200 and bool(j.get("status", j.get("success", True)))
            except Exception:
                j, ok = None, False
            if ok:
                open(os.path.join(d, fn), "wb").write(raw)
            rep[name] = dict(file=fn, http=code, bytes=len(raw), status="ok" if ok else "failed", error=None if ok else raw[:200].decode("utf-8", "replace"))
        except Exception as e:
            rep[name] = dict(file=fn, status="failed", error=f"{type(e).__name__}: {e}")
    if not getattr(a, "no_identity_api", False):  # on by default: PAN, date of birth, name and emails settle who the holder is (N5A); they are kept in _private/ and the profile masks them
        rep["user_details"] = pull_user_details(a, out, d)
    json.dump(dict(user_id=a.user, fetched_at=datetime.now(IST).isoformat(timespec="seconds"), apis=rep), open(os.path.join(d, "_fetch_report.json"), "w"), indent=1)
    return dict(dir=os.path.basename(d), ok=[n for n, v in rep.items() if v["status"] == "ok"], failed=[n for n, v in rep.items() if v["status"] not in ("ok", "skipped")], apis=rep)


# ------------------------------------------------------------------ emails (a folder of .eml files) and PDFs
def hdr(v):
    try:
        return str(email.header.make_header(email.header.decode_header(v or "")))
    except Exception:
        return v or ""


def text_of(msg):
    plain, htm = [], []
    for p in msg.walk():
        if p.get_content_maintype() == "multipart" or p.get_filename():
            continue
        try:
            t = p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", errors="ignore")
        except Exception:
            continue
        (plain if p.get_content_type() == "text/plain" else htm if p.get_content_type() == "text/html" else []).append(t)
    if plain:
        return "\n".join(plain)
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", "\n".join(htm))
    return re.sub(r"[ \t\r\f\v]+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", t))).strip()


def copy_tree(src_dir, dst_dir):
    n = 0
    for root_, _, files in os.walk(src_dir):
        for fn in files:
            s = os.path.join(root_, fn)
            d = os.path.join(dst_dir, os.path.relpath(s, src_dir))
            os.makedirs(os.path.dirname(d), exist_ok=True)
            if not (os.path.exists(d) and os.path.getsize(d) == os.path.getsize(s)):
                shutil.copy2(s, d)
            n += 1
    return n


def recipients(m, header):
    """[{name, address}] of one address header (To, Delivered-To); empty when absent or unreadable. Never raises."""
    try:
        return [dict(name=hdr(n).strip(), address=ad.lower()) for n, ad in email.utils.getaddresses(m.get_all(header) or []) if "@" in ad]
    except Exception:
        return []


def mailbox_of(emails):
    """The exported mailbox's own address: the most common Delivered-To address; None when no message carries one."""
    c = collections.Counter(r["address"] for e in emails for r in e.get("delivered_to") or [])
    return c.most_common(1)[0][0] if c else None


def read_emails(a, out):
    edrops, eby, emails, idx = collections.Counter(), collections.Counter(), [], []
    eml_files = sorted(fn for fn in os.listdir(a.emails) if fn.endswith(".eml"))
    for fn in eml_files:
        mid = fn[:-4]
        m = email.message_from_binary_file(open(os.path.join(a.emails, fn), "rb"))
        try:
            t = email.utils.parsedate_to_datetime(m["Date"]).astimezone(IST)
        except Exception:
            edrops["no_date"] += 1
            continue
        body, atts = text_of(m), []
        for p in m.walk():
            if not p.get_filename():
                continue
            name = hdr(p.get_filename())
            payload = p.get_payload(decode=True) or b""
            atts.append(name)
            saved = next((c for c in (name, re.sub(r"[/ ]", "_", name)) if os.path.exists(os.path.join(a.emails, "attachments", mid, c))), None)
            idx.append(dict(message_id=mid, filename=name, mime_type=p.get_content_type(), size=len(payload), downloaded=saved is not None,
                            path=f"attachments/{mid}/{saved}" if saved else None))
        if len(body) < 40:
            edrops["little_text_kept"] += 1  # kept and counted (the subject is used downstream)
        emails.append(dict(user_id=a.user, message_id=mid, ts=t.strftime("%Y-%m-%d %H:%M:%S"), ts_iso=t.isoformat(), sender_id=hdr(m["From"]), subject=hdr(m["Subject"]),
                           body=body, attachments=atts, to=recipients(m, "To"), delivered_to=recipients(m, "Delivered-To")))
        eby[t.strftime("%Y-%m")] += 1
    emails.sort(key=lambda r: r["ts_iso"])
    mailbox = mailbox_of(emails)
    with open(os.path.join(out, "emails.jsonl"), "w") as f:
        for r in emails:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(out, "attachments_index.jsonl"), "w") as f:
        for r in idx:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    att_dir = os.path.join(a.emails, "attachments")
    att_n = copy_tree(att_dir, os.path.join(out, "attachments")) if os.path.isdir(att_dir) else 0
    unl_n = copy_tree(a.unlocked, os.path.join(out, "unlocked")) if a.unlocked and os.path.isdir(a.unlocked) else 0
    kinds = collections.Counter(os.path.splitext(r["filename"])[1].lower() or "(none)" for r in idx)
    return (dict(eml_files=len(eml_files), rows=len(emails), mailbox_known=mailbox is not None, dropped={k: v for k, v in edrops.items() if k != "little_text_kept"}, little_text_kept=edrops["little_text_kept"],
                 first=min(eby) if eby else None, last=max(eby) if eby else None, by_month=dict(sorted(eby.items())), with_attachments=sum(1 for r in emails if r["attachments"])),
            dict(parts_in_emails=len(idx), downloaded=sum(r["downloaded"] for r in idx), files_copied=att_n, by_extension=dict(kinds.most_common()), unlocked_copies=unl_n))


# ------------------------------------------------------------------ app data from a table of stored API responses
# column -> the file pull_apis writes for the same API (app_apis). Columns with no API of ours are kept under their own name.
BUNDLE_FILES = {"credit_report": "credit_report.json", "prefetched_bill": "bills.json", "subscription_details": "subscription.json",
                "transaction_history": "transactions.json", "score_change_trend": "score_trend.json",
                "score_change_summary": "score_changes.json", "score_improvement_plan": "score_plan.json",
                "loan_offers": "loan_offers.json", "spend_history": "spend_history.json",
                "can_enable_autopay_bulk_check": "autopay_check.json"}
# user_details_by_phone holds the holder's identity: it goes to the private store only (as pull_user_details does), never here


def pull_api_bundle(a, out):
    d = os.path.join(out, f"chat_api_{a.received}")
    os.makedirs(d, exist_ok=True)
    cols = ", ".join(["fetched_at"] + [f"TO_JSON_STRING({c}) AS {c}" for c in BUNDLE_FILES])
    names, rows = bq_query(a.bq_project, f"SELECT {cols} FROM `{a.api_table}` WHERE user_id = @uid ORDER BY fetched_at DESC LIMIT 1",
                           {"uid": ("STRING", a.user)})
    rep = {}
    if not rows:
        json.dump(dict(user_id=a.user, source=a.api_table, row=False, apis={}), open(os.path.join(d, "_fetch_report.json"), "w"), indent=1)
        return dict(dir=os.path.basename(d), source=a.api_table, row=False, ok=[], failed=[], missing="no row for this user in the table")
    r = dict(zip(names, rows[0]))
    for col, fn in BUNDLE_FILES.items():
        raw = r.get(col)
        if raw in (None, "null"):
            rep[col] = dict(file=fn, status="missing")
            continue
        try:
            j = json.loads(raw)
            ok = bool(j.get("status", j.get("success", True))) if isinstance(j, dict) else False
        except ValueError:
            ok = False
        if ok:
            open(os.path.join(d, fn), "w", encoding="utf-8").write(raw)
        rep[col] = dict(file=fn, bytes=len(raw), status="ok" if ok else "failed")
    json.dump(dict(user_id=a.user, source=a.api_table, fetched_at=r.get("fetched_at"), apis=rep),
              open(os.path.join(d, "_fetch_report.json"), "w"), indent=1)
    return dict(dir=os.path.basename(d), source=a.api_table, row=True, fetched_at=r.get("fetched_at"),
                ok=[n for n, v in rep.items() if v["status"] == "ok"], failed=[n for n, v in rep.items() if v["status"] == "failed"], apis=rep)


# ------------------------------------------------------------------ emails from a table of Gmail messages
def addresses(v):
    """[{name, address}] from a header string; empty when absent or unreadable. Never raises."""
    try:
        return [dict(name=n.strip(), address=ad.lower()) for n, ad in email.utils.getaddresses([v or ""]) if "@" in ad]
    except Exception:
        return []


def read_emails_table(a, out):
    cols = "gmail_message_id, internal_date, from_email, to_email, subject, body_text, snippet, thread_id, label_ids"
    names, rows = bq_query(a.bq_project, f"SELECT {cols} FROM `{a.emails_table}` WHERE user_id = @uid ORDER BY internal_date",
                           {"uid": ("STRING", a.user)})
    att_files = {}
    if a.attachments and os.path.isdir(a.attachments):
        for mid in sorted(os.listdir(a.attachments)):
            p = os.path.join(a.attachments, mid)
            if os.path.isdir(p):
                att_files[mid] = sorted(f for f in os.listdir(p) if os.path.isfile(os.path.join(p, f)))
    edrops, eby, emails, idx, seen = collections.Counter(), collections.Counter(), [], [], set()
    for v in rows:
        r = dict(zip(names, v))
        mid = str(r.get("gmail_message_id") or "").strip()
        if not mid or mid in seen:
            edrops["no_or_repeated_id"] += 1
            continue
        seen.add(mid)
        t = to_ist(r.get("internal_date"))
        if t is None:
            edrops["no_date"] += 1
            continue
        body = r.get("body_text") or r.get("snippet") or ""
        if len(body) < 40:
            edrops["little_text_kept"] += 1
        files = att_files.get(mid, [])
        for fn in files:
            path = os.path.join(a.attachments, mid, fn)
            idx.append(dict(message_id=mid, filename=fn, mime_type=None, size=os.path.getsize(path), downloaded=True, path=f"attachments/{mid}/{fn}"))
        to = addresses(r.get("to_email"))
        emails.append(dict(user_id=a.user, message_id=mid, ts=t.strftime("%Y-%m-%d %H:%M:%S"), ts_iso=t.isoformat(), sender_id=r.get("from_email"),
                           subject=r.get("subject"), body=body, attachments=files, to=to, delivered_to=[], thread_id=r.get("thread_id"),
                           labels=r.get("label_ids")))
        eby[t.strftime("%Y-%m")] += 1
    # The table has no Delivered-To: the mailbox is the address most messages were sent to, used only when it is clear (over half).
    c = collections.Counter(x["address"] for e in emails for x in e["to"])
    mailbox = c.most_common(1)[0][0] if c and c.most_common(1)[0][1] * 2 > len(emails) else None
    if mailbox:
        for e in emails:
            e["delivered_to"] = [x for x in e["to"] if x["address"] == mailbox]
    with open(os.path.join(out, "emails.jsonl"), "w") as f:
        for r in emails:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(out, "attachments_index.jsonl"), "w") as f:
        for r in idx:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    att_n = copy_tree(a.attachments, os.path.join(out, "attachments")) if a.attachments and os.path.isdir(a.attachments) else 0
    unl_n = copy_tree(a.unlocked, os.path.join(out, "unlocked")) if a.unlocked and os.path.isdir(a.unlocked) else 0
    kinds = collections.Counter(os.path.splitext(r["filename"])[1].lower() or "(none)" for r in idx)
    orphan = sorted(set(att_files) - seen)
    return (dict(source=a.emails_table, rows=len(emails), table_rows=len(rows), mailbox_known=mailbox is not None, mailbox_from="to_header" if mailbox else None,
                 dropped={k: v for k, v in edrops.items() if k != "little_text_kept"}, little_text_kept=edrops["little_text_kept"],
                 adds_up=len(emails) + sum(v for k, v in edrops.items() if k != "little_text_kept") == len(rows),
                 first=min(eby) if eby else None, last=max(eby) if eby else None, by_month=dict(sorted(eby.items())),
                 with_attachments=sum(1 for r in emails if r["attachments"])),
            dict(parts_in_emails=len(idx), downloaded=len(idx), files_copied=att_n, by_extension=dict(kinds.most_common()), unlocked_copies=unl_n,
                 folders_without_email=len(orphan)))


def collect(a):
    """Pulls every source for one user into <a.users>/<a.user>/. Returns the summary line; raises CollectError when a
    source failed (the others still ran and import_report.json says which)."""
    out = os.path.join(a.users, a.user)
    os.makedirs(out, exist_ok=True)
    apis = None if a.no_api else (a.api_table or "GoodScore app APIs")
    rep = dict(user_id=a.user, received=a.received, sources=dict(sms=None if a.no_sms else a.sms_table, apis=apis,
               email_export=a.emails_table or (os.path.basename(os.path.normpath(a.emails)) if a.emails else None),
               unlocked=os.path.basename(os.path.normpath(a.unlocked)) if a.unlocked else None))
    errors = {}
    if not a.no_sms:
        try:
            rep["sms"] = pull_sms(a, out)
        except Exception as e:
            errors["sms"] = f"{type(e).__name__}: {e}"
    if not a.no_api:
        try:
            rep["apis"] = pull_api_bundle(a, out) if a.api_table else pull_apis(a, out)
        except Exception as e:
            errors["apis"] = f"{type(e).__name__}: {e}"
    if a.emails_table:
        try:
            rep["emails"], rep["attachments"] = read_emails_table(a, out)
        except Exception as e:
            errors["emails"] = f"{type(e).__name__}: {e}"
    elif a.emails:
        try:
            rep["emails"], rep["attachments"] = read_emails(a, out)
        except Exception as e:
            errors["emails"] = f"{type(e).__name__}: {e}"
    if errors:
        rep["errors"] = errors
    json.dump(rep, open(os.path.join(out, "import_report.json"), "w"), indent=1, ensure_ascii=False)
    s, ap_, e = rep.get("sms") or {}, rep.get("apis") or {}, rep.get("emails") or {}
    line = (f"{a.user}: sms {s.get('rows')}/{s.get('raw_rows')} ({s.get('first')}→{s.get('last')}); apis ok {len(ap_.get('ok', []))} failed {ap_.get('failed')}; "
            f"emails {e.get('rows')}; unlocked {(rep.get('attachments') or {}).get('unlocked_copies')}; errors {errors or 'none'}")
    print(line)
    if errors:
        raise CollectError(line)
    return line
