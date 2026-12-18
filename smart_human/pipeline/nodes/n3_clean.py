"""N3 Clean and time-tag, part 1: copies, repeats, email text.  (Identity is part 2.)

Node: reads <user_dir>/sms.jsonl and emails.jsonl.
Writes <run_dir>/n3/messages.jsonl, <run_dir>/n3/dedupe_report.json, and appends to <run_dir>/n3/n3_log.json.

Rules (architecture decisions part 1, N3, 20 Nov):
  1 copy    = same sender entity (operator prefix removed, e.g. VA-/JD-) + same text, within 300 s of the KEPT row,
              on any capture channel. The earliest is kept; the others are listed on it (copies, copy_channels).
  2 repeat  = same entity + same text more than 300 s later: a separate event, linked by repeat_of / repeat_n.
  5 email   = body empty or under 50 characters -> the subject is the text, marked subject_only.
              Email copies = same message_id (kept once).
  6 report  = copies and repeats reported separately; raw = clean + copies.
Text is compared after removing trailing whitespace only. Timestamps are the message's own time (ts_iso, +05:30).
"""
import collections, json, os, re, time
from datetime import datetime

from smart_human.pipeline.context import NodeContext

WINDOW = 300


def entity(sender):
    s = (sender or "").strip()
    m = re.fullmatch(r"[A-Za-z]{2}-([A-Za-z0-9]+)(?:-[PSTGpstg])?", s)
    return m[1].upper() if m else s.upper()


def suffix(sender):
    m = re.search(r"-([PSTG])$", (sender or "").strip().upper())
    return m[1] if m else None


def epoch(iso):
    return datetime.fromisoformat(iso).timestamp()


# ---- SMS
def _clean_sms(U, out, rep):
    """Appends the kept SMS to out, writes rep["sms"]; returns the number of copies removed."""
    sms = [json.loads(l) for l in open(os.path.join(U, "sms.jsonl"))]
    sms.sort(key=lambda r: (r["ts_iso"], r.get("sheet_row") or 0, r["msg_id"]))
    kept_at, first_of, n_rep, by_id = {}, {}, collections.Counter(), {}
    copies = 0
    for r in sms:
        text = (r.get("body") or "").rstrip()
        key = (entity(r["sender_id"]), text)
        t = epoch(r["ts_iso"])
        if key in kept_at and t - kept_at[key][0] <= WINDOW:
            k = by_id[kept_at[key][1]]
            k["copies"].append(r["msg_id"])
            k["copy_channels"][r.get("source") or "?"] += 1
            copies += 1
            continue
        rec = dict(msg_id=r["msg_id"], kind="sms", sheet_row=r.get("sheet_row"), sender_id=r["sender_id"],
                   sender_entity=key[0], dlt_suffix=suffix(r["sender_id"]), ts_iso=r["ts_iso"], read_ts_iso=r.get("read_ts_iso"),
                   channel=r.get("source"), text=text, subject_only=False, copies=[], copy_channels=collections.Counter(),
                   repeat_of=None, repeat_n=0)
        if key in first_of:
            n_rep[key] += 1
            rec["repeat_of"], rec["repeat_n"] = first_of[key], n_rep[key]
        else:
            first_of[key] = r["msg_id"]
        kept_at[key] = (t, r["msg_id"])
        by_id[r["msg_id"]] = rec
        out.append(rec)
    sms_kept = [x for x in out if x["kind"] == "sms"]
    ev = [x["ts_iso"] for x in sms_kept]
    rep["sms"] = dict(raw=len(sms), copies_removed=copies, clean=len(sms_kept), repeats_kept=sum(n_rep.values()),
                      texts_repeated=len(n_rep), adds_up=len(sms) == copies + len(sms_kept),
                      copies_cross_channel=sum(1 for x in sms_kept if len(x["copy_channels"]) and set(x["copy_channels"]) != {x["channel"]}),
                      event_first=min(ev)[:16].replace("T", " ") if ev else None, event_last=max(ev)[:16].replace("T", " ") if ev else None,
                      top_repeated_entities=collections.Counter(k[0] for k in n_rep.elements()).most_common(10))
    return copies


# ---- email
def _clean_email(U, out, rep):
    """Appends the kept emails to out, writes rep["email"]; returns the number of subject-only emails."""
    em = [json.loads(l) for l in open(os.path.join(U, "emails.jsonl"))] if os.path.exists(os.path.join(U, "emails.jsonl")) else []
    seen, ecopies, subj_only = set(), 0, 0
    for r in sorted(em, key=lambda r: r["ts_iso"]):
        if r["message_id"] in seen:
            ecopies += 1
            continue
        seen.add(r["message_id"])
        body = (r.get("body") or "").strip()
        so = len(body) < 50
        subj_only += so
        m = re.search(r"@([\w.-]+)", r.get("sender_id") or "")
        out.append(dict(msg_id="email:" + r["message_id"], kind="email", sender_id=r.get("sender_id"),
                        sender_entity=(m[1].lower() if m else (r.get("sender_id") or "").lower()), dlt_suffix=None,
                        ts_iso=r["ts_iso"], read_ts_iso=None, channel="gmail", subject=r.get("subject"),
                        text=(r.get("subject") or "") if so else body, subject_only=so, labels=r.get("labels"),
                        thread_id=r.get("thread_id"), attachments=r.get("attachments"), copies=[], repeat_of=None, repeat_n=0))
    rep["email"] = dict(raw=len(em), copies_same_message_id=ecopies, clean=len(em) - ecopies, subject_only=subj_only,
                        adds_up=len(em) == ecopies + len(seen))
    return subj_only


def run(ctx: NodeContext) -> None:
    """Entry point. ctx.user_dir / ctx.run_dir are relative to the working directory (the runner chdirs there)."""
    U, R = ctx.user_dir, ctx.run_dir
    O = os.path.join(R, "n3")
    os.makedirs(O, exist_ok=True)
    t0 = time.time()

    out, rep = [], dict(node="N3", part="clean", window_secs=WINDOW)
    copies = _clean_sms(U, out, rep)
    subj_only = _clean_email(U, out, rep)

    # ---- outputs
    out.sort(key=lambda x: x["ts_iso"])
    with open(os.path.join(O, "messages.jsonl"), "w") as fh:
        for x in out:
            if "copy_channels" in x:
                x["copy_channels"] = dict(x["copy_channels"])
            fh.write(json.dumps(x, ensure_ascii=False) + "\n")
    json.dump(rep, open(os.path.join(O, "dedupe_report.json"), "w"), indent=1)
    lp = os.path.join(O, "n3_log.json")
    log = json.load(open(lp)) if os.path.exists(lp) else dict(node="N3", steps=[])
    log["steps"] = [s for s in log["steps"] if s["step"] != "clean"] + [dict(
        step="clean", secs=round(time.time() - t0, 2), sms=rep["sms"]["clean"], copies=copies, repeats=rep["sms"]["repeats_kept"],
        emails=rep["email"]["clean"], subject_only=subj_only, adds_up=rep["sms"]["adds_up"] and rep["email"]["adds_up"])]
    json.dump(log, open(lp, "w"), indent=1)
    print(json.dumps(dict(sms={k: rep["sms"][k] for k in ("raw", "copies_removed", "clean", "repeats_kept", "adds_up", "copies_cross_channel")},
                          email=rep["email"])))
