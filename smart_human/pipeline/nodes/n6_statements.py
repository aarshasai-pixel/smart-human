"""N6 part 1b: bank statements from any bank. Code reads with a layout spec; the LLM writes a spec only for a layout no stored
spec reads; code accepts a spec only when the balance chain closes.

Node: run(ctx) reads and writes under ctx.run_dir; the LLM step runs only when ctx.llm is on (the runner sets the budget).
Reads  <run_dir>/n6/documents.json, n6/text/<doc>.txt (from n6_docs.py), <run_dir>/_private/identity.json (names to mask)
       data/smart-human/templates/statement_layouts_v1.jsonl (learned layout specs, shared across users; no personal data)
Writes <run_dir>/n6/statement_txns.jsonl (rewritten: rows of every statement read), n6/documents.json (kind/grade updated),
       n6/statements_log.json, and appends new specs to the layout library (status unreviewed)

How a statement is read
  1. Every statement-like document (n6_docs kind bank_statement or statement_candidate) is tried with: stored specs whose
     fingerprint is in the text, then the generic reader's result from n6_docs, then the other stored specs. Code only, $0.
  2. Best result wins if 95%+ of its rows close the balance chain (previous balance +/- amount = stated balance) and it has
     5+ rows. Direction comes from the chain, never from the column the spec names.
  3. Otherwise, with --llm: the LLM sees a masked excerpt (holder names -> NAME, 9+ digit numbers kept to last 4, emails,
     phones, UPI ids) and returns a spec (regexes + formats, not rows). Code applies it to the whole document. If the chain
     fails, the LLM gets the failure count and up to 5 masked failing rows and tries again (2 retries). An accepted spec
     joins the library, so the next statement in this layout (any user) costs nothing.
  4. Never accepted: a statement whose chain does not close stays `statement_unread` and is reported, not guessed.
Spec fields (JSON): layout_name, institution, fingerprint_rx, row_start_rx (named group `date`), date_formats, ignore_rx,
  opening_rx (group `amount`), account_rx (group `acct`), balance_dr_marker (text after a balance that makes it negative, or null).
"""
import collections, hashlib, json, os, re
from datetime import datetime

from smart_human.llm import client as llm
from smart_human.llm import runlog
from smart_human.pipeline.context import NodeContext

LIBRARY = "data/smart-human/templates/statement_layouts_v1.jsonl"
CHAN = re.compile(r"\s*(?:UPI|NEFT|IMPS|RTGS|NACH|ACH|MMT|BIL|INF|TRF|ATM|POS|ECS|CMS|IFT|NFS)\b\s*[/:-]", re.I)
MONEY = re.compile(r"(?<![\d.])(-?(?:\d{1,3}(?:,\d{2,3})+|\d+)\.\d{2})(?!\d)(\s*(?:Cr|Dr|CR|DR|cr|dr)\b)?")


def money(s):
    return float(s.replace(",", ""))


def lib_load(library):
    if not os.path.exists(library):
        return []
    return [json.loads(l) for l in open(library) if l.strip()]


def read(text, spec):
    """Apply a layout spec. Returns rows (date, narration, amount, balance, direction, chain) and the chain share."""
    try:
        start = re.compile(spec["row_start_rx"], re.I)
        ign = re.compile(spec["ignore_rx"], re.I) if spec.get("ignore_rx") else None
        acc_rx = re.compile(spec["account_rx"], re.I) if spec.get("account_rx") else None
    except re.error as e:
        return [], 0.0, None, f"bad regex: {e}"
    drm = (spec.get("balance_dr_marker") or "").strip().lower()
    opening = None
    if spec.get("opening_rx"):
        try:
            m = re.search(spec["opening_rx"], text, re.I | re.M)
            if m and m.groupdict().get("amount"):
                opening = money(re.sub(r"[^\d.,-]", "", m.group("amount")))
        except (re.error, ValueError):
            pass
    blocks, acct, pre = [], None, []
    for line in text.splitlines():
        if acc_rx:
            ma = acc_rx.search(line)
            if ma and ma.groupdict().get("acct"):
                acct = re.sub(r"\D", "", ma.group("acct"))[-4:] or acct
        if ign and ign.search(line):
            pre = []
            continue
        m = start.search(line)
        if m and m.groupdict().get("date"):
            blocks.append(dict(date=m.group("date"), lines=[line], acct=acct, pre=pre[-3:]))
            pre = []
        elif line.strip():
            if blocks and len(blocks[-1]["lines"]) < 6:
                blocks[-1]["lines"].append(line)
            else:
                pre.append(line)
    # Some banks print a row's description starting on the line ABOVE its date line (IDFC: 'UPI/CR/<ref>/<payer>' above,
    # the rest below). Seen when the lines just before the first date line start with a payment channel. Then each row's
    # trailing lines from the last channel-start onward belong to the NEXT row; they are moved there.
    above = any(CHAN.match(l) for b in blocks[:3] for l in b["pre"])
    if above:
        for i, b in enumerate(blocks[:-1]):
            tail = b["lines"][1:]
            k = next((j for j, l in enumerate(tail) if CHAN.match(l) and not MONEY.search(l)), None)
            if k is not None:
                b["lines"] = b["lines"][:1] + tail[:k]
                blocks[i + 1]["pre"] = tail[k:]
        for b in blocks:
            b["above_text"] = " ".join(l.strip() for l in b["pre"])
    rows, prev, ok, tested = [], opening, 0, 0
    last_acct = None
    for b in blocks:
        if b["acct"] != last_acct:
            prev = None if last_acct is not None else prev
            last_acct = b["acct"]
        # the money columns: the line of the block with the most amounts; balance = last amount, movement = the one before
        cand = max(b["lines"], key=lambda l: len(MONEY.findall(l)))
        swallowed = [l for l in b["lines"] if l is not cand and len(MONEY.findall(l)) >= 2]
        found = list(MONEY.finditer(cand))
        if len(found) < 2:
            continue
        bal = money(found[-1].group(1))
        if drm and (found[-1].group(2) or "").strip().lower() == drm:
            bal = -bal
        amt = abs(money(found[-2].group(1)))
        first = b["lines"][0]
        narr = " ".join([first[: found[0].start()] if cand is first else first] +
                        [(l[: found[0].start()] if l is cand else l).strip() for l in b["lines"][1:]])
        narr = re.sub(re.escape(b["date"]), "", narr, count=1)
        if b.get("above_text"):
            narr = b["above_text"] + " " + narr
        narr = re.sub(r"\s{2,}", " ", narr).strip()
        direction = None
        if prev is not None:
            tested += 1
            if abs(prev - amt - bal) < 0.01:
                direction, ok = "debit", ok + 1
            elif abs(prev + amt - bal) < 0.01:
                direction, ok = "credit", ok + 1
        rows.append(dict(account=b["acct"], date=b["date"], narration=narr, amount=amt, balance=bal, direction=direction,
                         chain="ok" if direction else ("first" if prev is None else "break"), _x=found[-2].end(),
                         _prev=prev, swallowed=len(swallowed) or None))
        prev = bal
    # posting order: rows of one date can be printed out of order; move a later same-date row up when it closes the chain
    for i in range(1, len(rows)):
        r = rows[i]
        if r["chain"] != "break":
            continue
        pv = rows[i - 1]["balance"]
        for j in range(i + 1, min(i + 6, len(rows))):
            c = rows[j]
            if c["date"] != r["date"]:
                break
            if abs(pv - c["amount"] - c["balance"]) < 0.01 or abs(pv + c["amount"] - c["balance"]) < 0.01:
                rows.insert(i, rows.pop(j))
                break
    if any(r["chain"] == "break" for r in rows):  # recompute the chain after reordering
        prev, ok, tested = rows[0]["_prev"], 0, 0
        for r in rows:
            if prev is not None:
                tested += 1
                if abs(prev - r["amount"] - r["balance"]) < 0.01:
                    r["direction"], r["chain"], ok = "debit", "ok", ok + 1
                elif abs(prev + r["amount"] - r["balance"]) < 0.01:
                    r["direction"], r["chain"], ok = "credit", "ok", ok + 1
                else:
                    r["direction"], r["chain"] = None, "break"
                    r["gap"] = round(r["balance"] - prev, 2)  # what the balance moved by; the row's amount does not explain it
            prev = r["balance"]
    # rows the chain cannot decide (the first row, a row after a break): the column the amount sits in, learned from rows
    # the chain did decide (pdftotext -layout keeps columns). Marked as such; never counted as a chain pass.
    xs = {dr: [r["_x"] for r in rows if r["direction"] == dr] for dr in ("debit", "credit")}
    if xs["debit"] and xs["credit"]:
        md = {dr: sorted(v)[len(v) // 2] for dr, v in xs.items()}
        for r in rows:
            if r["direction"] is None:
                r["direction"] = min(md, key=lambda dr: abs(md[dr] - r["_x"]))
                r["direction_how"] = "column position"
    for r in rows:
        r.pop("_x", None)
        r.pop("_prev", None)
    return rows, (ok / tested if tested else 0.0), opening, None


def iso_date(d, fmts):
    for f in fmts or []:
        try:
            return datetime.strptime(re.sub(r"\s+", " ", d.strip()), f).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def load_name_rx(run_dir):
    """The holder and household names (from n3_identity) as one regex, or None."""
    names = set()
    pid = os.path.join(run_dir, "_private", "identity.json")
    if os.path.exists(pid):
        for p in json.load(open(pid)).get("people", []):
            for n in p.get("names_as_written") or {}:
                names.update(w for w in re.split(r"[^A-Za-z]+", n) if len(w) >= 3)
    return re.compile(r"\b(" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")\b", re.I) if names else None


def mask(t, name_rx):
    t = name_rx.sub("NAME", t) if name_rx else t
    t = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w.]+)?", "<upi_or_email>", t)
    t = re.sub(r"\b[A-Z]{5}\d{4}[A-Z]\b", "<pan>", t)
    t = re.sub(r"(?:\+91[\s-]?)?\b[6-9]\d{9}\b", "<phone>", t)
    return re.sub(r"\b\d{5,}(\d{4})\b", lambda m: "X" * 5 + m.group(1), t)  # same length class, last 4 kept


def excerpt(text, name_rx):
    L = text.splitlines()
    pick = L[:140] + ["[...]"] + L[len(L) // 2: len(L) // 2 + 40] + ["[...]"] + L[-30:] if len(L) > 220 else L
    return mask("\n".join(pick), name_rx)[:16000]


SYSTEM = """You write a reading spec for one bank-statement layout. You never return transactions, only regexes and formats that
code will apply to the whole document. The text comes from `pdftotext -layout`; personal details are masked.
Return JSON only:
{"layout_name": "<bank> <statement type>", "institution": "<bank name as printed>",
 "fingerprint_rx": "<regex matching a header or footer line unique to this layout, no personal data>",
 "row_start_rx": "<Python regex matching the FIRST line of each transaction, with a named group (?P<date>...) for the transaction date>",
 "date_formats": ["<strptime format(s) for the date group, e.g. %d/%m/%y, %d-%b-%Y, %d %b %Y>"],
 "ignore_rx": "<regex for lines that are never part of a transaction: page headers, column titles, footers, totals; or null>",
 "opening_rx": "<regex with named group (?P<amount>...) for the opening / brought-forward balance; or null>",
 "account_rx": "<regex with named group (?P<acct>...) for an account-number line that starts a new account section; or null>",
 "balance_dr_marker": "<'Dr' if a balance followed by Dr means a negative balance, else null>",
 "notes": "<one line: how a row looks>"}
Rules: code takes, from each transaction's lines, the line with the most money amounts (two decimals); the LAST amount is the
running balance and the one before it is the movement; debit or credit is decided by the balance chain, so you do not
name columns. Make row_start_rx strict enough not to match value-date lines inside a row or page headers, and loose enough
to match every transaction (check several rows in the excerpt). Use (?i) only if needed. No personal data in any regex."""


def learn(doc, text, name_rx, model, accept, tries=3):
    msgs, spec, res, best_try = [], None, None, None
    user = f"Statement excerpt ({doc['pages']} pages):\n\n{excerpt(text, name_rx)}"
    for k in range(tries):
        try:
            spec, meta = llm.call(f"n6s:{doc['doc_id']}:{k}", SYSTEM, user + ("\n\n" + "\n".join(msgs) if msgs else ""), model=model, max_tokens=2000)
        except llm.BudgetExceeded as e:
            return None, None, f"budget: {e}"
        except RuntimeError as e:  # one failed call loses this document, not every statement already read
            return None, res, f"llm error: {str(e)[:200]}"
        if not isinstance(spec, dict) or not spec.get("row_start_rx"):
            msgs.append("Your answer had no row_start_rx. Return the JSON spec.")
            continue
        try:
            if spec.get("fingerprint_rx"):
                re.compile(spec["fingerprint_rx"])
        except re.error as e:
            msgs.append(f"Attempt {k + 1}: fingerprint_rx does not compile ({e}); fix it.")
            continue
        leak = [k_ for k_ in ("fingerprint_rx", "row_start_rx", "ignore_rx", "opening_rx", "account_rx")
                if spec.get(k_) and (re.search(r"\d{5,}|NAME|<upi|<phone|<pan", spec[k_]))]
        if leak:  # specs are shared across users: no literal numbers or masked tokens inside them
            msgs.append(f"Attempt {k + 1}: {', '.join(leak)} contain a literal long number or a masked token; use patterns only.")
            continue
        rows, share, opening, err = read(text, spec)
        res = (rows, share, opening)
        if err:
            msgs.append(f"Attempt {k + 1}: {err}. Fix the regex.")
            continue
        if len(rows) >= 5 and share >= accept and not any(r.get("swallowed") for r in rows):
            return spec, res, None
        if best_try is None or share > best_try[1][1]:
            best_try = (spec, res)
        sw = sum(1 for r in rows if r.get("swallowed"))
        if sw:
            msgs.append(f"{sw} rows hold a second line with its own amounts: row_start_rx misses some transactions.")
        breaks = [r for r in rows if r["chain"] == "break"][:5]
        msgs.append(f"Attempt {k + 1} read {len(rows)} rows; {share:.0%} close the balance chain (need {accept:.0%}). "
                    + ("Rows that break: " + " | ".join(mask(f"{r['date']} {r['narration'][:60]} amt {r['amount']} bal {r['balance']}", name_rx) for r in breaks) if breaks else
                       "Too few rows matched: row_start_rx misses transactions or the amounts are on another line."))
    # nothing closed fully: the best attempt is still used, graded partial, every break listed (never hidden)
    if best_try and len(best_try[1][0]) >= 5 and best_try[1][1] >= 0.9:  # below 90% the spec reads the wrong columns too often
        return best_try[0], best_try[1], "partial"
    return None, res, "chain did not close"


def _fp(s, text):
    try:
        return bool(s.get("fingerprint_rx") and re.search(s["fingerprint_rx"], text, re.I | re.M))
    except re.error:
        return False  # a malformed shared fingerprint must not stop every later user's run


def read_statements(docs, O, library, generic, name_rx, *, use_llm, model, library_path, accept, force):
    """Reads every statement-like document (updates docs in place, extends library). Returns (txns, log)."""
    txns, log = [], []
    for d in docs:
        if d.get("kind") not in ("bank_statement", "statement_candidate"):
            continue
        text = open(os.path.join(O, "text", d["doc_id"] + ".txt")).read()
        tries = []  # (name, rows, share, opening, spec)
        for s in sorted(library, key=lambda s: not _fp(s, text)):
            rows, share, opening, err = read(text, s)
            if not err:
                tries.append((s["layout_id"], rows, share, opening, s))
        gen = [t for t in generic if t["doc_id"] == d["doc_id"]]
        if d.get("kind") == "bank_statement" and gen:
            tries.append(("generic", gen, d.get("chain_ok_share") or 0.0, d.get("opening"), None))
        full = [t for t in tries if len(t[1]) >= 5 and t[2] >= accept and not any(r.get("swallowed") for r in t[1])]
        best = max(full, key=lambda t: len(t[1])) if full else None
        fallback = max((t for t in tries if len(t[1]) >= 5 and t[2] >= 0.5), key=lambda t: (t[2], len(t[1])), default=None)
        how = best[0] if best else None
        if (not best or d["doc_id"] in force) and use_llm:
            spec, res, err = learn(d, text, name_rx, model, accept)
            if spec and err == "partial":  # used for this statement only; a spec that does not close is never shared
                best, how = (spec.get("layout_name") or "llm spec", res[0], res[1], res[2], spec), "llm spec, not stored (partial)"
            elif spec:
                fp = hashlib.sha1(spec["row_start_rx"].encode()).hexdigest()[:8]
                spec.update(layout_id=f"SL-{fp}", status="unreviewed", source="llm " + model, learned_on=datetime.now().strftime("%Y-%m-%d"),
                            accepted_chain_share=round(res[1], 3), accepted_rows=len(res[0]))
                if not any(s["layout_id"] == spec["layout_id"] for s in library):
                    with open(library_path, "a") as fh:
                        fh.write(json.dumps(spec, ensure_ascii=False) + "\n")
                    library.append(spec)
                best, how = (spec["layout_id"], res[0], res[1], res[2], spec), spec["layout_id"] + " (learned now)"
            elif not best:
                log.append(dict(doc=d["doc_id"], result="statement_unread", why=err))
        if not best and fallback:
            best, how = fallback, fallback[0] + " (partial)"
        if best:
            name, rows, share, opening, spec = best
            if name != "generic":
                rows = [dict(r, date_iso=iso_date(r["date"], spec.get("date_formats"))) for r in rows]
                acct = d.get("account_last4")
                for j, r in enumerate(rows):
                    ref = re.search(r"\b(?:UPI|IMPS|NEFT|RTGS)[/-]?(?:(?:CR|DR|P2A|P2M|P2P|INW|OUTW)[/-])?(\d{12})\b|\b([A-Z]{4}[A-Z0-9]\d{10,})\b", r["narration"])
                    txns.append(dict(r, doc_id=d["doc_id"], line=j + 1, account_last4=r.get("account") or acct, ref=(ref.group(1) or ref.group(2)) if ref else None, layout=name))
            else:
                txns += [dict(r, layout="generic", date_iso=iso_date(r["date"], ["%d-%m-%Y", "%d-%b-%Y", "%d-%m-%y", "%d/%m/%Y", "%d/%m/%y"])) for r in rows]
            brk = [dict(line=j + 1, date=r["date"], amount=r["amount"], balance=r["balance"], gap=r.get("gap")) for j, r in enumerate(rows) if r["chain"] == "break"]
            swl = sum(1 for r in rows if r.get("swallowed"))
            grade = "full" if not brk and not swl else "partial"
            if spec and not d.get("issuer_hint") and spec.get("institution"):
                d["issuer_hint"] = spec["institution"]  # the bank the layout belongs to
            d.update(kind="bank_statement", grade=grade, breaks=brk, swallowed_rows=swl, rows=len(rows), chain_ok_share=round(share, 3), layout=how, opening=opening if opening is not None else d.get("opening"),
                     closing=rows[-1]["balance"] if rows else d.get("closing"))
            log = [x for x in log if x["doc"] != d["doc_id"]]
            log.append(dict(doc=d["doc_id"], result="read" if grade == "full" else "read_partial", layout=how, rows=len(rows), chain=round(share, 3),
                            breaks=len(brk), swallowed_rows=swl))
        else:
            d.update(grade="statement_unread")
            if not any(x["doc"] == d["doc_id"] for x in log):
                log.append(dict(doc=d["doc_id"], result="statement_unread", why="no stored layout closes the chain" + ("" if use_llm else "; run with --llm to learn one"),
                                best_try=max(((t[0], len(t[1]), round(t[2], 3)) for t in tries), key=lambda x: x[2], default=None)))
    return txns, log


def drop_overlaps(txns, docs):
    """Statements that overlap (a monthly statement and a consolidated one for the same account and months) print the same
    lines: a line is kept once per (account, date, amount, direction, running balance); the copy is counted, not hidden.
    Returns (kept txns, copies dropped per doc)."""
    seen_l, dup_n = set(), collections.Counter()
    _kept = []
    for t in txns:
        k_ = (t.get("account_last4"), t.get("date_iso") or t.get("date"), round(t["amount"], 2), t.get("direction"), round(t["balance"], 2))
        if k_ in seen_l:
            dup_n[t["doc_id"]] += 1
            continue
        seen_l.add(k_)
        _kept.append(t)
    for d in docs:
        if dup_n.get(d["doc_id"]):
            d["lines_already_in_another_statement"] = dup_n[d["doc_id"]]
    return _kept, dup_n


def run(ctx: NodeContext, *, library_path=LIBRARY, force_learn="", accept=1.0) -> None:
    """Entry point. ctx.run_dir is relative to the working directory (the runner chdirs there).
    force_learn: comma-separated doc ids sent to the LLM even if code reads them (to test the loop).
    accept: share of rows that must close the chain for a spec to be accepted (default: all)."""
    run_dir = ctx.run_dir
    O = os.path.join(run_dir, "n6")
    docs = json.load(open(os.path.join(O, "documents.json")))
    name_rx = load_name_rx(run_dir)
    library = lib_load(library_path)
    force = set(filter(None, force_learn.split(",")))
    generic = [json.loads(l) for l in open(os.path.join(O, "statement_txns.jsonl"))] if os.path.exists(os.path.join(O, "statement_txns.jsonl")) else []
    RL = None
    if ctx.llm:
        RL = runlog.RunLog(run_dir, "N6 statements")  # every LLM call is logged with its cost under <run>/logs/llm
        _ctx = RL.node("N6 statements", "LLM writes a layout spec; code accepts it only if every row closes the balance chain", os.path.basename(os.path.normpath(run_dir)))
        _ctx.__enter__()
    txns, log = read_statements(docs, O, library, generic, name_rx, use_llm=ctx.llm, model=ctx.model, library_path=library_path,
                                accept=accept, force=force)
    if RL:
        _ctx.__exit__(None, None, None)
        RL.finish(f"LLM ${llm.STATE['cost']:.3f} in {llm.STATE['calls']} call(s)")
    txns, dup_n = drop_overlaps(txns, docs)
    json.dump(docs, open(os.path.join(O, "documents.json"), "w"), indent=1)
    with open(os.path.join(O, "statement_txns.jsonl"), "w") as fh:
        for t in txns:
            fh.write(json.dumps(t, ensure_ascii=False) + "\n")
    out = dict(node="N6", part="statements", duplicate_lines_dropped=sum(dup_n.values()), statements=len(log), read=sum(1 for x in log if x["result"] == "read"),
               partial=sum(1 for x in log if x["result"] == "read_partial"), unread=sum(1 for x in log if x["result"] == "statement_unread"), rows=len(txns), library_layouts=len(library), docs=log)
    json.dump(out, open(os.path.join(O, "statements_log.json"), "w"), indent=1)
    print(json.dumps({k: v for k, v in out.items() if k != "docs"}))
    for x in log:
        print(x)
