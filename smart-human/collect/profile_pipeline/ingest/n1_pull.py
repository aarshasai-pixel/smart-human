"""N1 reader, automated: pull one user's data from the sources and write the SAME per-user folder the sheet reader wrote.

Usage (from the project root):
  python -m profile_pipeline.ingest.n1_pull --user <uid> --received YYYY-MM-DD [--users users]
        [--sms-start "YYYY-MM-DD HH:MM:SS"] [--sms-end "YYYY-MM-DD HH:MM:SS"]       # SMS window (transaction time, IST; end excluded); default: April to September 2026 (SMS_WINDOW)
        [--emails <folder of .eml files + attachments/<id>/...>] [--unlocked <folder of unlocked PDFs>]
        [--no-sms] [--no-api] [--sms-table rupiseva.money_agent_data.select_10K_users_raw_sms_dump] [--bq-project goodscore-stage]

Sources (the production design in the handoff, N1 decision 6, minus the email table, which is a folder for now):
  SMS      BigQuery table with columns user_id, sender_id, sms_txn_timestamp_ist, sms_read_timestamp_ist, source, message_id, body, timestamp.
           Exact copies (same user, sender, transaction time and body) are collapsed to the latest capture; the count before and after is reported.
  APIs     the GoodScore app APIs (credit report, bills, subscription, transactions, score trend, score changes, score plan, loan offers), one POST each with
           {userId}; no token. A response is accepted only when the API says status/success is true. Each is written as it came to chat_api_<received>/.
  Emails   a folder of .eml files (Gmail export) with attachments/<message id>/<file>; parsed like the sheet reader did.
  PDFs     the folder of unlocked PDFs (unlocking is a separate step).
Credentials: your own Google login (google-auth if installed, else `gcloud auth application-default print-access-token`, else `gcloud auth print-access-token`).
Writes <users>/<uid>/: sms.jsonl, emails.jsonl, attachments_index.jsonl, attachments/, unlocked/, chat_api_<received>/<api>.json, import_report.json.
Nothing is invented: a source that fails is reported in import_report.json and the others still run.
"""
import argparse, collections, email, email.header, email.utils, hashlib, html, json, os, re, shutil, subprocess, sys, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from profile_pipeline.ingest import n1_user_details  # noqa: E402
from profile_pipeline.common import kyc  # noqa: E402
from profile_pipeline import paths

IST = timezone(timedelta(hours=5, minutes=30))
SCOPE = "https://www.googleapis.com/auth/cloud-platform"
# Environment-specific sources come from the environment (the image sets them); the defaults are the values this
# reader has always used, so a run with nothing set behaves exactly as before.
SMS_TABLE = os.environ.get("SH_SMS_TABLE") or "rupiseva.money_agent_data.select_10K_users_raw_sms_dump"
SMS_WINDOW = (os.environ.get("SH_SMS_START") or "2026-04-01 00:00:00",
              os.environ.get("SH_SMS_END") or "2026-10-01 00:00:00")  # default: 1 April to 30 September 2026 (start included, end excluded)
G = os.environ.get("SH_USERS_API") or "https://goodscore-zn6mbtczxq-el.a.run.app/users/"
RUN = os.environ.get("SH_RUN_URL") or "https://{}-zn6mbtczxq-el.a.run.app/"
# api name -> (url, id key, file name in chat_api_<date>/ as the older API dumps named it)
APIS = {
    "credit_report": (RUN.format("getcreditreportv3"), "userId", "credit_report.json"),
    "prefetched_bill": (RUN.format("getprefetchedbillnew"), "userId", "bills.json"),
    "subscription": (RUN.format("autopayhomepageactionsv2"), "userId", "subscription.json"),
    "transaction_history": (RUN.format("getoveralltransactionhistory"), "userId", "transactions.json"),
    "score_trend": (G + "get-credit-report/", "user_id", "score_trend.json"),
    "score_changes": (G + "report-changes/", "user_id", "score_changes.json"),
    "score_plan": (G + "get-score-improvement-plan-v3/", "user_id", "score_plan.json"),
    "loan_offers": (os.environ.get("SH_LOAN_OFFERS_URL") or "https://personal-loan.goodscore.io/loan/offers/get", "userId", "loan_offers.json"),
}


# ------------------------------------------------------------------ credentials
_TOK = {"t": None, "at": 0.0}


def access_token():
    if _TOK["t"] and time.time() - _TOK["at"] < 2400:
        return _TOK["t"]
    tok = None
    try:
        import google.auth, google.auth.transport.requests  # noqa: E401
        creds, _ = google.auth.default(scopes=[SCOPE])
        creds.refresh(google.auth.transport.requests.Request())
        tok = creds.token
    except Exception:
        for cmd in (["gcloud", "auth", "application-default", "print-access-token"], ["gcloud", "auth", "print-access-token"]):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                if r.returncode == 0 and r.stdout.strip():
                    tok = r.stdout.strip()
                    break
            except Exception:
                continue
    if not tok:
        raise RuntimeError("no Google credentials: run `gcloud auth application-default login`")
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
    parsed, r = n1_user_details.fetch_user_details(phones, lambda url, body: http(url, body, timeout=60))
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
    for name, (url, key, fn) in APIS.items():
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


def main():
    now = datetime.now(IST)
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True)
    ap.add_argument("--received", default=now.strftime("%Y-%m-%d"))
    ap.add_argument("--users", default=paths.USERS)
    ap.add_argument("--sms-start")
    ap.add_argument("--sms-end")
    ap.add_argument("--sms-table", default=SMS_TABLE)
    ap.add_argument("--bq-project", default=os.environ.get("BQ_PROJECT") or "goodscore-stage")
    ap.add_argument("--emails")
    ap.add_argument("--unlocked")
    ap.add_argument("--no-sms", action="store_true")
    ap.add_argument("--no-api", action="store_true")
    ap.add_argument("--no-identity-api", action="store_true", help="do not call getuserdetailsbyphone (PAN, date of birth, name, emails); on by default")
    a = ap.parse_args()
    a.sms_start = a.sms_start or SMS_WINDOW[0]  # one fixed window for every user (not a span back from the import date)
    a.sms_end = a.sms_end or SMS_WINDOW[1]
    out = os.path.join(a.users, a.user)
    os.makedirs(out, exist_ok=True)
    rep = dict(user_id=a.user, received=a.received, sources=dict(sms=None if a.no_sms else a.sms_table, apis=None if a.no_api else "GoodScore app APIs",
               email_export=os.path.basename(os.path.normpath(a.emails)) if a.emails else None, unlocked=os.path.basename(os.path.normpath(a.unlocked)) if a.unlocked else None))
    errors = {}
    if not a.no_sms:
        try:
            rep["sms"] = pull_sms(a, out)
        except Exception as e:
            errors["sms"] = f"{type(e).__name__}: {e}"
    if not a.no_api:
        try:
            rep["apis"] = pull_apis(a, out)
        except Exception as e:
            errors["apis"] = f"{type(e).__name__}: {e}"
    if a.emails:
        try:
            rep["emails"], rep["attachments"] = read_emails(a, out)
        except Exception as e:
            errors["emails"] = f"{type(e).__name__}: {e}"
    if errors:
        rep["errors"] = errors
    json.dump(rep, open(os.path.join(out, "import_report.json"), "w"), indent=1, ensure_ascii=False)
    s, ap_, e = rep.get("sms") or {}, rep.get("apis") or {}, rep.get("emails") or {}
    print(f"{a.user}: sms {s.get('rows')}/{s.get('raw_rows')} ({s.get('first')}→{s.get('last')}); apis ok {len(ap_.get('ok', []))} failed {ap_.get('failed')}; "
          f"emails {e.get('rows')}; unlocked {(rep.get('attachments') or {}).get('unlocked_copies')}; errors {errors or 'none'}")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
