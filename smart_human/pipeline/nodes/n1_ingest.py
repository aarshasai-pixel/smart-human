"""N1 Ingest: any export -> the per-user folder contract + import_report.json with a source list.

Node: run(ctx) works on <users_root>/<user_id> (ctx.users_root, ctx.user_id, ctx.received).
With a sheet export (the dev user's format: Google Sheet export + Gmail .eml export + unlocked PDFs), pass
sheet=<xlsx>, emails=<eml_dir>, unlocked=<dir>; the pipeline passes none of them (folder already in the contract
layout, e.g. from the BigQuery pull).

Steps, each logged to <user>/n1_log.json:
  1 readers      run the reader for the input format (importers/sheet.py) -> sms.jsonl, emails.jsonl, attachments/...
  2 app_adapter  BigQuery tabs -> chat_api_bq_<credit report date>/ (importers/app_tabs.py), each file with its own as_of
  3 unzip        .zip attachments unpacked next to the zip; inner files added to attachments_index.jsonl (from_zip)
  4 sources      one entry per source (S1..Sn): size, event and read ranges to the minute (+05:30), as_of,
                 relation to other sources, placeholder rows; written to import_report.json["source_list"]
  5 checks       counts add up per source; every timestamp carries an offset; no secrets; sender suffixes kept
Production replaces step 1 only (direct table reads + a daily watermark per user and source).
"""
import collections, json, os, re, time, traceback, zipfile
from datetime import datetime

from smart_human.pipeline.context import NodeContext, NodeError
from smart_human.pipeline.importers.app_tabs import convert_tabs
from smart_human.pipeline.importers.sheet import UsageError, import_sheet


def jl(path):
    return [json.loads(l) for l in open(path)] if os.path.exists(path) else []


def call_importer(fn, *args, **kwargs):
    """Runs an importer in process. Its failure reads as it did when the importer was a script run as a child
    process: RuntimeError with the last line of the error output (the argument parser's error line for a missing
    input, else the exception's "Type: message" line)."""
    try:
        return fn(*args, **kwargs)
    except UsageError as e:
        raise RuntimeError(str(e)) from e
    except Exception as e:
        raise RuntimeError("".join(traceback.format_exception_only(type(e), e)).strip().splitlines()[-1]) from e


def minute(s):
    return s[:16].replace("T", " ") if s else None


def rng(vals):
    v = sorted(x for x in vals if x)
    return (v[0], v[-1]) if v else (None, None)


# ---- 5 checks
OFFSET = re.compile(r"[+-]\d{2}:\d{2}$")


class _Ingest:
    """One N1 run for one user: the folder, the inputs and the step log (n1_log.json)."""

    def __init__(self, user, received, data_root, sheet=None, emails=None, unlocked=None):
        self.user, self.received, self.data_root = user, received, data_root
        self.sheet, self.emails, self.unlocked = sheet, emails, unlocked
        self.U = os.path.join(data_root, user)
        self.log = dict(node="N1", user=user, received=received, started=datetime.now().isoformat(timespec="seconds"), steps=[])

    def P(self, *x):
        return os.path.join(self.U, *x)

    def step(self, name, fn):
        t0 = time.time()
        try:
            note = fn()
            st = "ok"
        except Exception as e:
            note, st = repr(e), "failed"
        self.log["steps"].append(dict(step=name, status=st, secs=round(time.time() - t0, 2), note=note))
        line = f"{st:6} {name:12} {note if isinstance(note, str) else json.dumps(note)[:160]}"
        print(line)
        if st == "failed":
            json.dump(self.log, open(self.P("n1_log.json"), "w"), indent=1)
            raise NodeError(line)

    # ---- 1 readers
    def readers(self):
        if not self.sheet:
            return "skipped: folder already in contract layout"
        # emails / unlocked are passed on only when given (as the old command line did)
        call_importer(import_sheet, self.sheet, self.data_root, self.received,
                      emails=self.emails or None, unlocked=self.unlocked or None)
        rep = json.load(open(self.P("import_report.json")))
        return dict(sms=rep["sms"]["rows"], emails=rep["emails"]["rows"], attachments=rep["attachments"]["files_copied"])

    # ---- 2 app adapter
    def app_adapter(self):
        tabs = sorted(d for d in os.listdir(self.U) if d.startswith("bq_tabs_"))
        if not tabs:
            return "skipped: no BigQuery tabs (chat API dump used as is)"
        summ = {r.get("Field"): r.get("Value") for r in json.load(open(self.P(tabs[-1], "Credit_Summary.json")))["rows"]}
        asof = str(summ.get("Report fetched at (IST)") or self.received)[:10]
        out = self.P(f"chat_api_bq_{asof}")
        call_importer(convert_tabs, self.P(tabs[-1]), out)
        rep = json.load(open(os.path.join(out, "_adapter_report.json")))
        return dict(folder=os.path.basename(out), accounts=rep["accounts"], gaps=len(rep["gaps"]))

    # ---- 3 unzip
    def unzip(self):
        idx = jl(self.P("attachments_index.jsonl"))
        have = {r.get("path") for r in idx}
        added, failed = 0, []
        for r in list(idx):
            if not (r.get("path") or "").lower().endswith(".zip") or not os.path.exists(self.P(r["path"])):  # attachments not downloaded have no path
                continue
            try:
                z = zipfile.ZipFile(self.P(r["path"]))
                for i in z.infolist():
                    if i.is_dir():
                        continue
                    if i.flag_bits & 1:
                        failed.append(r["path"] + " (password)")
                        continue
                    name = os.path.basename(r["path"])[:-4] + "__" + re.sub(r"[/\\ ]", "_", i.filename)
                    rel = os.path.join(os.path.dirname(r["path"]), name)
                    if rel not in have:
                        with open(self.P(rel), "wb") as fh:
                            fh.write(z.read(i))
                        idx.append(dict(message_id=r["message_id"], filename=i.filename, mime_type="", size=i.file_size,
                                        downloaded=True, path=rel, from_zip=r["path"]))
                        have.add(rel)
                        added += 1
            except zipfile.BadZipFile:
                failed.append(r["path"] + " (bad zip)")
        with open(self.P("attachments_index.jsonl"), "w") as fh:
            for r in idx:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        return dict(zips=sum(1 for r in idx if (r.get("path") or "").lower().endswith(".zip")), files_added=added, failed=failed)

    # ---- 4 sources
    def tabrows(self, tabdir, name):
        p = self.P(tabdir, name + ".json")
        return json.load(open(p))["rows"] if os.path.exists(p) else None

    def sources(self):
        S = []
        sms = jl(self.P("sms.jsonl"))
        if sms:
            ev, rd = rng(r.get("ts_iso") for r in sms), rng(r.get("read_ts_iso") for r in sms)
            S.append(dict(kind="sms", name="SMS", file="sms.jsonl", rows=len(sms),
                          event_first=minute(ev[0]), event_last=minute(ev[1]), read_first=minute(rd[0]), read_last=minute(rd[1]),
                          capture_paths=dict(collections.Counter(r.get("source") for r in sms)),
                          senders=len({r.get("sender_id") for r in sms})))
        em = jl(self.P("emails.jsonl"))
        if em:
            sub = [r for r in em if r.get("labels") is not None or r.get("thread_id")]
            ids = collections.Counter(r["message_id"] for r in em)
            att = jl(self.P("attachments_index.jsonl"))
            top = [r for r in att if not r.get("from_zip")]
            ev = rng(r.get("ts_iso") for r in em)
            S.append(dict(kind="email", name="Email export (.eml)", file="emails.jsonl", rows=len(em),
                          event_first=minute(ev[0]), event_last=minute(ev[1]),
                          copies_same_message_id=sum(n - 1 for n in ids.values() if n > 1),
                          attachments=len(top), messages_with_attachments=len({r["message_id"] for r in top}),
                          unpacked_from_zip=sum(1 for r in att if r.get("from_zip"))))
            if sub and len(sub) < len(em):
                ev = rng(r.get("ts_iso") for r in sub)
                S.append(dict(kind="email_subset", name="Email tab (sheet)", rows=len(sub),
                              event_first=minute(ev[0]), event_last=minute(ev[1]),
                              relation="subset of the .eml export; only source of Gmail labels and thread ids"))
        if os.path.isdir(self.P("unlocked")):
            pdfs = [f for f in os.listdir(self.P("unlocked")) if f.lower().endswith(".pdf")]
            S.append(dict(kind="unlocked_pdfs", name="Unlocked PDFs", rows=len(pdfs),
                          pending="statement months and unreadable files: N6"))
        tabs = sorted(d for d in os.listdir(self.U) if d.startswith("bq_tabs_"))
        if tabs:
            t = tabs[-1]
            summ = {r.get("Field"): r.get("Value") for r in self.tabrows(t, "Credit_Summary") or []}
            acc = self.tabrows(t, "Credit_Accounts") or []
            ph = self.tabrows(t, "Credit_Payment_History") or []
            rep = rng(str(r.get("Date reported") or "")[:10] for r in acc)
            S.append(dict(kind="credit_report", name="Credit_Summary / Credit_Accounts / Credit_Payment_History",
                          rows=f"{len(summ)} / {len(acc)} / {len(ph)}", bureau=summ.get("Credit bureau"),
                          as_of=str(summ.get("Report fetched at (IST)") or "")[:16] or None, latest_date_reported=rep[1],
                          via="GoodScore (BigQuery tabs)"))
            enq = self.tabrows(t, "Credit_Enquiries") or []
            real = [r for r in enq if re.match(r"\d{4}-\d{2}-\d{2}|\d{2}-\d{2}-\d{4}", str(r.get("Enquiry date") or ""))]
            S.append(dict(kind="credit_enquiries", name="Credit_Enquiries", rows=len(enq), real_rows=len(real),
                          placeholder_rows=len(enq) - len(real), as_of=str(summ.get("Report fetched at (IST)") or "")[:10] or None))
            sh, sr = self.tabrows(t, "Score_History") or [], self.tabrows(t, "Score_Rank") or []
            e1 = rng(str(r.get("Report fetched at (IST)") or "")[:10] for r in sh)
            S.append(dict(kind="score", name="Score_History / Score_Rank", rows=f"{len(sh)} / {len(sr)}",
                          event_first=e1[0], event_last=e1[1], rank_last=rng(str(r.get("Snapshot date") or "")[:10] for r in sr)[1]))
            bf, bp = self.tabrows(t, "Bills_Fetched") or [], self.tabrows(t, "Bill_Payments") or []
            S.append(dict(kind="bills", name="Bills_Fetched / Bill_Payments", rows=f"{len(bf)} / {len(bp)}",
                          fetched_last=rng(str(r.get("Fetched at (IST)") or "")[:10] for r in bf)[1],
                          paid_last=rng(str(r.get("Paid at (IST)") or "")[:10] for r in bp)[1]))
            sb, sp = self.tabrows(t, "Subscription") or [], self.tabrows(t, "Subscription_Payments") or []
            sv = {r.get("Field"): r.get("Value") for r in sb}
            S.append(dict(kind="subscription", name="Subscription / Subscription_Payments", rows=f"{len(sb)} / {len(sp)}",
                          event_first=str(sv.get("Subscribed on (IST)") or "")[:10] or None,
                          event_last=str(sv.get("Last debit (IST)") or "")[:10] or None,
                          plan=f"{sv.get('Product')} {sv.get('Plan')} {sv.get('Amount per cycle (INR)')}/{str(sv.get('Frequency') or '').lower()}"))
            api = self.tabrows(t, "API_Sources")
            if api is not None:
                S.append(dict(kind="api_map", name="API_Sources", rows=len(api), relation="map of chat APIs to tabs"))
        for i, s in enumerate(S, 1):
            s["id"] = f"S{i}"
        rep = json.load(open(self.P("import_report.json"))) if os.path.exists(self.P("import_report.json")) else {}
        rep["source_list"] = S
        json.dump(rep, open(self.P("import_report.json"), "w"), indent=1, ensure_ascii=False)
        return f"{len(S)} sources"

    # ---- 5 checks
    def checks(self):
        rep = json.load(open(self.P("import_report.json")))
        out = {}
        for k in ("sms", "emails"):
            r = rep.get(k) or {}
            raw = r.get("raw_rows", r.get("eml_files"))
            out[f"{k}_adds_up"] = raw is not None and raw == r.get("rows", 0) + sum((r.get("dropped") or {}).values())
        bad = sum(1 for r in jl(self.P("sms.jsonl")) for f in ("ts_iso", "read_ts_iso") if r.get(f) and not OFFSET.search(r[f]))
        bad += sum(1 for r in jl(self.P("emails.jsonl")) if r.get("ts_iso") and not OFFSET.search(r["ts_iso"]))
        out["timestamps_without_offset"] = bad
        secrets = 0
        for root, _, files in os.walk(self.U):
            for f in files:
                if f.endswith(".json") and "chat_api" in root:
                    secrets += len(re.findall(r'"password"\s*:', open(os.path.join(root, f), errors="ignore").read()))
        out["secret_fields"] = secrets
        out["sms_senders_with_suffix"] = sum(1 for s in {r.get("sender_id") for r in jl(self.P("sms.jsonl"))} if re.search(r"-[PSTG]$", s or ""))
        out["pass"] = all(v for k, v in out.items() if k.endswith("adds_up")) and bad == 0 and secrets == 0
        self.log["checks"] = out
        return out


def run(ctx: NodeContext, *, sheet=None, emails=None, unlocked=None) -> None:
    """Entry point. ctx.users_root is relative to the working directory (the runner chdirs there)."""
    ing = _Ingest(ctx.user_id, ctx.received, ctx.users_root, sheet=sheet, emails=emails, unlocked=unlocked)
    ing.step("readers", ing.readers)
    ing.step("app_adapter", ing.app_adapter)
    ing.step("unzip", ing.unzip)
    ing.step("sources", ing.sources)
    ing.step("checks", ing.checks)
    ing.log["finished"] = datetime.now().isoformat(timespec="seconds")
    json.dump(ing.log, open(ing.P("n1_log.json"), "w"), indent=1)
    print("N1", "PASS" if ing.log["checks"]["pass"] else "CHECKS FAILED", "->", ing.P("n1_log.json"))
