"""N6 Read documents, part 1 (code): inventory, text, kind by structure, bank-statement rows.

Node: run(ctx) reads ctx.user_dir (attachments_index.jsonl, unlocked/) and writes under ctx.run_dir.
Writes <run_dir>/n6/documents.json      one entry per distinct PDF: file, email, pages, locked, text chars, kind, subtype,
                                        issuer hint, grade, structure evidence
       <run_dir>/n6/text/<doc_id>.txt   pdftotext -layout (private)
       <run_dir>/n6/statement_txns.jsonl rows from bank statements, read by the generic statement reader
       <run_dir>/n6/n6_log.json
Decisions (part 1, N6): structure tests first, never the file name; every PDF is typed (unlocked ones too); locked stays
locked (no guessing); image-only PDFs are listed (OCR by LLM vision is a later step); a document of no known kind goes to the
LLM (n6_extract.py). Bank statements are read by one generic reader, not one parser per bank: a row is a date, text and
amounts, the last amount is the running balance, and debit/credit is decided by the balance chain. The self-check is the
chain itself (grade full when 95%+ of rows close, partial otherwise).
"""
import collections, glob, hashlib, json, os, re, shutil, subprocess, time

from smart_human.pipeline.context import NodeContext, NodeError
from smart_human.pipeline.parsers import email_service as email_service_parsers


def run_cmd(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return p.returncode, p.stdout, p.stderr
    except Exception as e:
        return 1, "", str(e)


def inventory(U):
    """Attachments + unlocked copies, one entry per (email, file); the unlocked copy wins."""
    idx = {}
    for l in open(os.path.join(U, "attachments_index.jsonl")):
        x = json.loads(l)
        if (x.get("path") or "").lower().endswith(".pdf"):
            idx[(x["message_id"], os.path.basename(x["path"]))] = dict(email=x["message_id"], path=os.path.join(U, x["path"]), from_zip=x.get("from_zip"))
    for p in glob.glob(os.path.join(U, "unlocked", "*.pdf")):
        mid, _, name = os.path.basename(p).partition("__")
        key = next((k for k in idx if k[0] == mid and (k[1] == name or k[1].endswith("__" + name) or name.endswith(k[1]))), (mid, name))
        idx[key] = dict(idx.get(key, {}), email=mid, path=p, unlocked_copy=True)
    return idx


MON = r"(?:\d{2}[-/](?:\d{2}|[A-Za-z]{3})[-/]\d{2,4})"
AMT = r"(?:₹\s*)?-?\d{1,3}(?:,\d{2,3})*(?:\.\d{2})|(?:₹\s*)?-?\d+\.\d{2}"
ROW = re.compile(r"^\s*(?:\d{1,4}\s+)?(" + MON + r")\s+(.*)$", re.I)
TAIL = re.compile(r"((?:(?:₹\s*)?-?[\d,]+\.\d{2}\s*(?:Cr|Dr)?\s*){1,3})$", re.I)


def amounts(s):
    return [float(re.sub(r"[₹,\s]", "", a)) for a in re.findall(AMT, s)]


def statement_rows(text):
    """Generic bank-statement reader. Returns (rows, chain_ok_share, opening)."""
    rows, prev, ok, tested = [], None, 0, 0
    opening = None
    m = re.search(r"(?:B/F|opening balance|balance b/f|brought forward)[^\n]*?(" + AMT + r")\s*$", text, re.I | re.M)
    if m:
        opening = amounts(m.group(1))[0]
        prev = opening
    lines = text.splitlines()
    acct = None
    for i, line in enumerate(lines):
        ma = re.search(r"(?:A/?C (?:Number|No\.?)\s*:?|\bB/F)\s*(\d{9,18})", line, re.I)
        if ma:  # a statement can hold several accounts: each section starts with its account number
            if acct and ma.group(1)[-4:] != acct:
                prev = None
            acct = ma.group(1)[-4:]
            mb = re.search(r"B/F\s*\d{9,18}\s+(" + AMT + r")\s*$", line)
            if mb:
                prev = amounts(mb.group(1))[0]
                opening = opening if opening is not None else prev
            continue
        m = ROW.match(line)
        if not m:
            if rows and line.strip() and not re.match(r"^\s*(page|date|particulars|statement|total)", line, re.I) and len(line.strip()) < 80:
                rows[-1]["narration"] += " " + line.strip()
            continue
        rest = m.group(2).rstrip()
        tm = TAIL.search(rest[-90:])
        if not tm:
            continue
        am = amounts(tm.group(1))
        if len(am) < 2:
            continue
        narr = rest[: len(rest) - len(tm.group(1))].strip()
        bal, amt = am[-1], am[-2]
        direction = None
        if prev is not None:
            tested += 1
            if abs(prev - amt - bal) < 0.01:
                direction, ok = "debit", ok + 1
            elif abs(prev + amt - bal) < 0.01:
                direction, ok = "credit", ok + 1
        rows.append(dict(account=acct, date=m.group(1), narration=narr, amount=amt, balance=bal, direction=direction,
                         chain="ok" if direction else ("first" if prev is None else "break")))
        prev = bal
    return rows, (ok / tested if tested else 0.0), opening


KINDS = [  # (kind, test) in order; tests read structure and wording, never the file name
    ("image_only", lambda t: len(t.strip()) < 100),
    ("credit_report", lambda t: re.search(r"credit\W+report|credit information report", t, re.I) and re.search(r"\b(CRIF|Experian|CIBIL|TransUnion|Equifax)\b", t, re.I) and re.search(r"score", t, re.I)),
    ("card_statement", lambda t: re.search(r"statement date", t, re.I) and re.search(r"(total|minimum) (amount )?due|payment due date", t, re.I) and re.search(r"card", t, re.I)),
    # a bank statement no stored reader could read yet (any bank): wording + many lines that start with a date
    ("statement_candidate", lambda t: re.search(r"statement of account|account statement|statement for|transaction details|account summary", t, re.I)
        and re.search(r"balance", t, re.I) and re.search(r"withdrawal|debit|\bdr\b", t, re.I) and re.search(r"deposit|credit|\bcr\b", t, re.I)
        and len(re.findall(r"(?m)^\s*(?:\d{1,4}\s+)?\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ,]*\d{2,4}\b", t)) >= 10),
    ("payslip", lambda t: re.search(r"pay ?slip|salary slip|pension payment", t, re.I)),
    # a policy schedule mentions instalments and interest too: it is tested before loan documents
    ("insurance_policy", lambda t: re.search(r"policy\s*(?:no|number|schedule)", t, re.I) and re.search(r"premium|sum insured|\bIDV\b", t, re.I)),
    ("loan_document", lambda t: re.search(r"loan (account|a/c)|amorti[sz]ation|interest certificate|EMI|instal?lment", t, re.I) and re.search(r"principal|interest|ROI|tenure", t, re.I)),
    ("invoice", lambda t: re.search(r"\b(tax invoice|invoice|bill)\b", t, re.I) and re.search(AMT, t)),
]
SUB = [("amortization schedule", r"amorti[sz]ation"), ("interest certificate", r"(provisional )?interest certificate|certificate"),
       ("loan statement letter", r"statement of your loan|principal o/s|emis left"), ("water bill", r"water|sewerage"),
       ("pension pay slip", r"pension"), ("motor policy", r"private car|two wheeler|motor|vehicle")]

SUB_BY = dict(loan_document=[x for x in SUB if x[0] in ("amortization schedule", "interest certificate", "loan statement letter")],
              invoice=[x for x in SUB if x[0] == "water bill"], payslip=[x for x in SUB if x[0] == "pension pay slip"],
              insurance_policy=[x for x in SUB if x[0] == "motor policy"])


def read_documents(idx, U, O):
    """Every distinct PDF: pages, text, kind, subtype, issuer, grade; bank-statement rows. Returns (docs, txns)."""
    docs, txns = [], []
    seen_hash = {}
    for k, (key, d) in enumerate(sorted(idx.items())):
        p = d["path"]
        h = hashlib.sha1(open(p, "rb").read()).hexdigest()[:16]
        doc_id = f"D{k + 1:03d}"
        rec = dict(doc_id=doc_id, email=d["email"], file=os.path.relpath(p, U), from_zip=d.get("from_zip"), sha1=h)
        if h in seen_hash:
            rec.update(kind="duplicate", same_as=seen_hash[h])
            docs.append(rec)
            continue
        seen_hash[h] = doc_id
        rc, info, err = run_cmd(["pdfinfo", p])
        pages = int(re.search(r"Pages:\s+(\d+)", info).group(1)) if re.search(r"Pages:\s+(\d+)", info) else None
        rc, text, err = run_cmd(["pdftotext", "-layout", p, "-"])
        locked = rc != 0 and re.search(r"password|encrypt", err, re.I) is not None
        rec.update(pages=pages, locked=locked, text_chars=len(text.strip()))
        if locked:
            rec.update(kind="locked", grade="unreadable")
            docs.append(rec)
            continue
        open(os.path.join(O, "text", doc_id + ".txt"), "w").write(text)
        rows, share, opening = statement_rows(text)
        if len(rows) >= 5 and share >= 0.8:
            kind = "bank_statement"
        else:
            kind = next((kk for kk, test in KINDS if test(text)), "other")
        sub = next((s_ for s_, rx in SUB_BY.get(kind, []) if re.search(rx, text, re.I)), None)
        if email_service_parsers.has_pdf_closure_keywords(text) and kind in ("other", "loan_document"):
            sub = sub or "loan closure"
        issuer = None
        for rx in (r"\b(Bank of [A-Z][a-z]+|[A-Z]{2,}[A-Za-z]* Bank|[A-Z][A-Z ]+ HOUSING FINANCE[A-Z ]*|[A-Z][A-Za-z]+ (?:Finance|Insurance)[A-Za-z ]*Limited|CRIF High ?Mark|Experian|ICICI Bank|HDFC Bank|Tata AIG)\b",):
            m = re.search(rx, text[:6000])
            if m:
                issuer = re.sub(r"\s+", " ", m.group(1)).strip()
        rec.update(kind=kind, subtype=sub, issuer_hint=issuer, grade="unreadable" if kind == "image_only" else ("full" if kind == "bank_statement" and share >= 0.95 else ("partial" if kind == "bank_statement" else "to_extract")))
        if kind in ("bank_statement", "statement_candidate"):  # a statement read later by a learned layout needs its account too
            # the account number, printed in full or masked ('ACCOUNT NO : ****** 27115'): its last 4 digits
            acct = re.search(r"(?:A/?C\s*(?:Number|No\.?)|Account\s*(?:Number|No\.?))\s*:?\s*(?:[*Xx#.]+\s*)?(\d{4,18})\b", text, re.I)
            per = re.search(r"(?:from|period|statement for)\s*:?\s*(\d{1,2}[- ][A-Za-z]{3}[- ]\d{4}|\d{2}-\d{2}-\d{4})\s*(?:to|-)\s*(\d{1,2}[- ][A-Za-z]{3}[- ]\d{4}|\d{2}-\d{2}-\d{4})", text, re.I)
            rec.update(rows=len(rows), chain_ok_share=round(share, 3), opening=opening, closing=rows[-1]["balance"] if rows else None,
                       first_date=rows[0]["date"] if rows else None, last_date=rows[-1]["date"] if rows else None,
                       account_last4=acct.group(1)[-4:] if acct else None, period=[per.group(1), per.group(2)] if per else None)
            for j, r in enumerate(rows):
                ref = re.search(r"\b(?:UPI|IMPS|NEFT)[/-]?(\d{12})\b|\b([A-Z]{4}[A-Z0-9]\d{10,})\b", r["narration"])
                txns.append(dict(r, doc_id=doc_id, line=j + 1, account_last4=r.get("account") or rec["account_last4"],
                                 ref=(ref.group(1) or ref.group(2)) if ref else None))
        docs.append(rec)
    return docs, txns


def write_outputs(docs, txns, O, t0):
    """documents.json, statement_txns.jsonl, n6_log.json; prints the log."""
    json.dump(docs, open(os.path.join(O, "documents.json"), "w"), indent=1)
    with open(os.path.join(O, "statement_txns.jsonl"), "w") as fh:
        for t in txns:
            fh.write(json.dumps(t, ensure_ascii=False) + "\n")
    kinds = collections.Counter((d["kind"], d.get("subtype")) for d in docs)
    log = dict(node="N6", part="docs", secs=round(time.time() - t0, 1), files=len(docs), kinds={f"{a}|{b}": v for (a, b), v in kinds.items()},
               statements=[{k: d.get(k) for k in ("doc_id", "account_last4", "rows", "chain_ok_share", "first_date", "last_date", "opening", "closing")} for d in docs if d["kind"] == "bank_statement"],
               statement_accounts={f"{d}|{a}": dict(rows=n) for (d, a), n in collections.Counter((t["doc_id"], t["account_last4"]) for t in txns).items()},
               statement_rows=len(txns))
    json.dump(log, open(os.path.join(O, "n6_log.json"), "w"), indent=1)
    print(json.dumps(log, indent=1))


def run(ctx: NodeContext) -> None:
    """Entry point. ctx.user_dir / ctx.run_dir are relative to the working directory (the runner chdirs there)."""
    U, R = ctx.user_dir, ctx.run_dir
    O = os.path.join(R, "n6")
    os.makedirs(os.path.join(O, "text"), exist_ok=True)
    t0 = time.time()
    if not shutil.which("pdftotext"):
        raise NodeError("pdftotext not found: install poppler (Mac: brew install poppler). Without it every PDF would look like an image.")
    idx = inventory(U)
    docs, txns = read_documents(idx, U, O)
    write_outputs(docs, txns, O, t0)
