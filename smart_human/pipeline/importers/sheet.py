"""N1 importer for the "sheet + email export + unlocked PDFs" format (first used for 0ewYAcXtze77gAWMQIkX, 30 Nov 2026).

import_sheet(sheet, users, received, emails, unlocked), called by N1 (n1_ingest) when it is given a sheet:
  --sheet     <user>_sheet_<date>.xlsx   Google Sheet export: SMS, Email (subset), API_Sources and BigQuery tabs
                                          (Credit_*, Score_*, Bills_*, Bill_Payments, Subscription*)
  --emails    <export dir>               Gmail export: <gmail_id>.eml + attachments/<gmail_id>/<file> + manifest.json
  --unlocked  <dir>                      PDFs the user unlocked: <gmail_id>__<file>.pdf
  --users     <users_root>               output root;  --received YYYY-MM-DD  (date the data was received)

Writes <users_root>/<user_id>/ in the pipeline layout (N1 contract, part 1 decisions):
  sms.jsonl                {user_id, msg_id, sheet_row, ts, ts_iso, read_ts_iso, sender_id, body, source}
  emails.jsonl             {user_id, message_id, ts, ts_iso, sender_id, subject, body, attachments, thread_id?, labels?}
  attachments_index.jsonl  every attachment part in every email: {message_id, filename, mime_type, size, downloaded, path}
  attachments/<mid>/<file> originals as received          unlocked/<mid>__<file>.pdf  user-unlocked copies
  bq_tabs_<received>/<Tab>.json   the BigQuery-derived tabs as row lists (NOT chat-API bodies: the API JSON was
                                   not supplied, and is never reconstructed from these tabs)
  import_report.json       counts, windows, drops by reason (they add up), sheet-vs-export email check

Rules: timestamps keep their timezone (ts_iso, +05:30); `ts` keeps the legacy "YYYY-MM-DD HH:MM:SS" for old scripts.
Every dropped row is counted by reason. The SMS header suffix is kept as it arrives. No user data is printed.
"""
import collections, csv, email, email.header, email.utils, html, json, os, re, shutil
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


class UsageError(ValueError):
    """A required input is missing. The message is the line the old command line's argument parser printed."""


class _Workbook:
    """The export as one workbook (.xlsx) or a folder of CSV files; tab(name) -> (header, [(sheet row, row dict)])."""

    def __init__(self, sheet, openpyxl):
        # the export comes as one workbook (.xlsx, one tab per table) or as a folder of CSV files (one file per table, same names)
        if os.path.isdir(sheet):
            self.CSV = {os.path.splitext(f)[0]: os.path.join(sheet, f) for f in sorted(os.listdir(sheet)) if f.lower().endswith(".csv")}
            self.sheetnames = list(self.CSV)
            self.wb = None
        else:
            self.CSV = None
            self.wb = openpyxl.load_workbook(sheet, read_only=True, data_only=True)
            self.sheetnames = self.wb.sheetnames

    def tab(self, name):
        CSV, wb = self.CSV, self.wb
        if CSV is not None:
            with open(CSV[name], encoding="utf-8-sig", newline="") as fh:
                rd = csv.reader(fh)
                head = [h.strip() for h in next(rd)]
                out = []
                for i, r in enumerate(rd, start=2):
                    if not any(v.strip() for v in r):
                        continue
                    d = {h: (v if v != "" else None) for h, v in zip(head, r) if h}
                    row = int(d.pop("sheet_row")) if str(d.get("sheet_row") or "").isdigit() else i  # the export's own row number wins
                    out.append((row, d))
            return [h for h in head if h != "sheet_row"], out
        rows = wb[name].iter_rows(values_only=True)
        head = [str(h).strip() if h is not None else "" for h in next(rows)]
        out = []
        for i, r in enumerate(rows, start=2):  # sheet row number, as cited in the reference profile (SMS!54 = row 54)
            if r is None or all(v is None or str(v).strip() == "" for v in r):
                continue
            out.append((i, {h: v for h, v in zip(head, r) if h}))
        return head, out


def cell_str(v):
    """Sheet cells that look numeric (phone-number senders) come back as int/float; keep them as text."""
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def parse_ist(v):
    if v is None or str(v).strip() == "":
        return None
    if isinstance(v, datetime):
        return v.replace(tzinfo=IST)
    s = str(v).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=IST)
        except ValueError:
            pass
    return None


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
        if p.get_content_type() == "text/plain":
            plain.append(t)
        elif p.get_content_type() == "text/html":
            htm.append(t)
    if plain:
        return "\n".join(plain)
    t = "\n".join(htm)
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    return re.sub(r"[ \t\r\f\v]+", " ", html.unescape(t)).strip()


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


# ---- SMS (sheet tab)
def _sms(out, uid, sms_rows, rep):
    drops, by, n = collections.Counter(), collections.Counter(), 0
    with open(os.path.join(out, "sms.jsonl"), "w") as f:
        for row, r in sms_rows:
            if str(r.get("user_id") or "").strip() != uid:
                drops["other_user_id"] += 1; continue
            body = r.get("body")
            if body is None or not str(body).strip():
                drops["empty_body"] += 1; continue
            t = parse_ist(r.get("sms_txn_timestamp_ist"))
            if t is None:
                drops["no_timestamp"] += 1; continue
            rt = parse_ist(r.get("sms_read_timestamp_ist"))
            mid = str(r.get("message_id") or "").strip()
            f.write(json.dumps(dict(user_id=uid, msg_id=mid or f"sheet:{row}", sheet_row=row,
                                    ts=t.strftime("%Y-%m-%d %H:%M:%S"), ts_iso=t.isoformat(),
                                    read_ts_iso=rt.isoformat() if rt else None, sender_id=cell_str(r.get("sender_id")),
                                    body=str(body), source=r.get("source")), ensure_ascii=False) + "\n")
            by[t.strftime("%Y-%m")] += 1; n += 1
    rep["sms"] = dict(raw_rows=len(sms_rows), rows=n, dropped=dict(drops), adds_up=(n + sum(drops.values()) == len(sms_rows)),
                      first=min(by) if by else None, last=max(by) if by else None, by_month=dict(sorted(by.items())))


# ---- Email (.eml export = the complete set; sheet tab only adds thread ids and Gmail labels)
def _emails(wb, emails_dir, out, uid, rep):
    """Writes emails.jsonl and attachments_index.jsonl; returns the attachment index."""
    tab = wb.tab
    _, mail_rows = tab("Email") if "Email" in wb.sheetnames else ([], [])  # the Email tab only adds thread ids and labels; optional
    sheet_meta = {str(r["gmail_message_id"]).strip(): r for _, r in mail_rows if r.get("gmail_message_id")}
    edrops, eby, emails, idx = collections.Counter(), collections.Counter(), [], []
    eml_files = sorted(fn for fn in os.listdir(emails_dir) if fn.endswith(".eml"))
    for fn in eml_files:
        mid = fn[:-4]
        m = email.message_from_binary_file(open(os.path.join(emails_dir, fn), "rb"))
        try:
            t = email.utils.parsedate_to_datetime(m["Date"]).astimezone(IST)
        except Exception:
            edrops["no_date"] += 1; continue
        body = text_of(m)
        atts = []
        for p in m.walk():
            if not p.get_filename():
                continue
            name = hdr(p.get_filename())
            payload = p.get_payload(decode=True) or b""
            atts.append(name)
            # the exporter writes "/" and " " in file names as "_"
            saved = next((c for c in (name, re.sub(r"[/ ]", "_", name)) if os.path.exists(os.path.join(emails_dir, "attachments", mid, c))), None)
            idx.append(dict(message_id=mid, filename=name, mime_type=p.get_content_type(), size=len(payload),
                            downloaded=saved is not None, path=f"attachments/{mid}/{saved}" if saved else None))
        rec = dict(user_id=uid, message_id=mid, ts=t.strftime("%Y-%m-%d %H:%M:%S"), ts_iso=t.isoformat(),
                   sender_id=hdr(m["From"]), subject=hdr(m["Subject"]), body=body, attachments=atts)
        if mid in sheet_meta:
            rec["thread_id"] = sheet_meta[mid].get("thread_id")
            rec["labels"] = [x for x in str(sheet_meta[mid].get("label_ids") or "").split(",") if x]
        if len(body) < 40:
            edrops["little_text_kept"] += 1  # kept, counted (subject used downstream)
        emails.append(rec); eby[t.strftime("%Y-%m")] += 1
    emails.sort(key=lambda r: r["ts_iso"])
    with open(os.path.join(out, "emails.jsonl"), "w") as f:
        for r in emails:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(out, "attachments_index.jsonl"), "w") as f:
        for r in idx:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    ids = {r["message_id"] for r in emails}
    missing_from_export = sorted(set(sheet_meta) - ids)
    rep["emails"] = dict(eml_files=len(eml_files), rows=len(emails), dropped={k: v for k, v in edrops.items() if k != "little_text_kept"},
                         little_text_kept=edrops["little_text_kept"], first=min(eby) if eby else None,
                         last=max(eby) if eby else None, by_month=dict(sorted(eby.items())),
                         with_attachments=sum(1 for r in emails if r["attachments"]),
                         sheet_check=dict(sheet_rows=len(sheet_meta), found_in_export=len(set(sheet_meta) & ids),
                                          missing_from_export=len(missing_from_export),
                                          export_only=len(ids - set(sheet_meta)), with_gmail_labels=sum(1 for r in emails if "labels" in r)))
    return idx


# ---- Attachments and unlocked PDFs (copied only if not already identical)
def _attachments(emails_dir, unlocked_dir, out, idx, rep):
    att_n = copy_tree(os.path.join(emails_dir, "attachments"), os.path.join(out, "attachments"))
    unl_n = copy_tree(unlocked_dir, os.path.join(out, "unlocked"))
    kinds = collections.Counter(os.path.splitext(r["filename"])[1].lower() or "(none)" for r in idx)
    rep["attachments"] = dict(parts_in_emails=len(idx), downloaded=sum(r["downloaded"] for r in idx), files_copied=att_n,
                              by_extension=dict(kinds.most_common()), unlocked_copies=unl_n)
    return unl_n


# ---- BigQuery-derived tabs (kept as rows; never turned into fake API bodies)
def _bq_tabs(wb, out, received, rep):
    tab = wb.tab
    bq_dir = os.path.join(out, f"bq_tabs_{received}")
    os.makedirs(bq_dir, exist_ok=True)
    tabs = {}
    for name in wb.sheetnames:
        if name in ("SMS", "Email"):
            continue
        head, rows = tab(name)
        json.dump(dict(tab=name, columns=head, rows=[dict(sheet_row=i, **{k: (v.isoformat() if isinstance(v, datetime) else v)
                  for k, v in r.items()}) for i, r in rows]), open(os.path.join(bq_dir, f"{name}.json"), "w"),
                  ensure_ascii=False, indent=0, default=str)
        tabs[name] = len(rows)
    rep["bq_tabs"] = dict(dir=os.path.basename(bq_dir), rows=tabs,
                          note="Credit and app data came as BigQuery-derived sheet tabs, not chat-API JSON. Nodes that read "
                               "chat_api_*/ need an adapter for these tabs (to build); the API bodies are not reconstructed.")
    return tabs


def import_sheet(sheet, users, received, emails=None, unlocked=None):
    """Imports one export into <users>/<user_id>/. Returns the one-line summary the script used to print."""
    import openpyxl  # needed by the importer only (as before: required even for a CSV folder)
    missing = [f for f, v in (("--emails", emails), ("--unlocked", unlocked)) if v is None]
    if missing:  # both were required arguments of the old command line (inputs_sheet_bq.py)
        raise UsageError("inputs_sheet_bq.py: error: the following arguments are required: " + ", ".join(missing))
    emails_dir, unlocked_dir = emails, unlocked
    wb = _Workbook(sheet, openpyxl)
    tab = wb.tab

    _, sms_rows = tab("SMS")
    uid = str(sms_rows[0][1]["user_id"]).strip()
    out = os.path.join(users, uid)
    os.makedirs(out, exist_ok=True)
    rep = dict(user_id=uid, received=received, sources=dict(sheet=os.path.basename(sheet),
               email_export=os.path.basename(os.path.normpath(emails_dir)), unlocked=os.path.basename(os.path.normpath(unlocked_dir))))

    _sms(out, uid, sms_rows, rep)
    idx = _emails(wb, emails_dir, out, uid, rep)
    unl_n = _attachments(emails_dir, unlocked_dir, out, idx, rep)
    tabs = _bq_tabs(wb, out, received, rep)

    json.dump(rep, open(os.path.join(out, "import_report.json"), "w"), indent=1, ensure_ascii=False)
    s, e = rep["sms"], rep["emails"]
    return (f"{uid}: sms {s['rows']}/{s['raw_rows']} (dropped {s['dropped']}, adds up {s['adds_up']}, {s['first']}→{s['last']}); "
            f"emails {e['rows']} ({e['first']}→{e['last']}); sheet emails {e['sheet_check']}; "
            f"attachments {rep['attachments']['downloaded']}/{rep['attachments']['parts_in_emails']} downloaded, "
            f"unlocked {unl_n}; bq tabs {tabs}")
