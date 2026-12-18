"""N3 Clean and time-tag, part 2: identity (who the holder is, who else appears).

Node (ctx.user_dir = <user_dir>, ctx.run_dir = <run_dir>).
Reads  <run_dir>/n3/messages.jsonl (part 1), page 1 of every PDF (attachments + unlocked), the adapted app/bureau files.
Writes <run_dir>/_private/identity.json   names as written, never shared, deleted with the user's data
       <run_dir>/n3/identity_summary.json  same structure with names replaced by codes (SELF, H1, H2 ...)
       messages.jsonl                      each message gets whose = self / other / unknown and whose_why

Self anchor ladder (decided 1 Dec): 1 bureau or app KYC name (credit-report PDF counts as bureau)
  -> 2 account holder on the user's own bank statement -> 3 holder on a loan or policy document (must agree with 2 if 2 exists)
  -> 4 name the user's own bank and lenders address him by in service SMS (graded unconfirmed).
Only page 1 headers are read here (name, customer ID, account numbers); reading whole documents is N6.
Relations are never guessed: a relation is recorded only where a document states it (co-applicant, nominee, guarantor).
"""
import collections, glob, json, os, re, shutil, subprocess, time

from smart_human.pipeline.context import NodeContext, NodeError

TITLES = {"MR", "MRS", "MS", "MISS", "SHRI", "SRI", "SMT", "DR", "KUM", "M/S"}
NOT_NAMES = {"CUSTOMER", "REGISTERED", "YES", "NO", "NOT", "NIL", "NA", "SIR", "MADAM", "USER", "MEMBER", "VALUED", "CARDHOLDER", "CARD", "HOLDER", "APPLICANT", "PARENT",
             "FRIEND", "SUBSCRIBER", "PATRON", "INVESTOR", "POLICYHOLDER", "CLIENT", "BORROWER", "TEAM", "ALL", "SBI", "ICICI",
             "HDFC", "AXIS", "BANK", "INDIA", "LIMITED", "LTD", "PVT", "PRIVATE", "SERVICES", "FINANCE", "INSURANCE", "THE", "YOUR",
             "TAX", "INVOICE", "STATEMENT", "ACCOUNT", "SAVINGS", "GOLD", "PLATINUM", "PREMIUM", "AMAZON", "FLIPKART",
             "VARIATION", "VARIATIONS", "RANGE", "AUTHORISED", "AUTHORIZED", "SIGNATORY", "CONSUMER", "PASSENGER", "CITIZEN", "GUEST",
             "CANDIDATE", "CANDIDATES", "ASSOCIATE", "ASSOCIATES", "LEARNER", "PENSIONER", "THERE", "STUDENT", "SELLER", "BUYER",
             # form labels that land in the value position of loan/KYC forms ("Name  Second Nominee", "Name of Guardian")
             "NAME", "NOMINEE", "SECOND", "FIRST", "THIRD", "RELATIONSHIP", "RELATION", "GUARDIAN", "OF", "REGISTRATION", "BUSINESS",
             "ADDRESS", "DATE", "BIRTH", "FATHER", "MOTHER", "SPOUSE", "HUSBAND", "WIFE", "MOBILE", "EMAIL", "PAN", "AADHAAR",
             "OCCUPATION", "GENDER", "NATIONALITY", "DETAILS", "NUMBER", "TYPE", "PLACE", "CITY", "STATE", "DISTRICT", "VILLAGE",
             "PIN", "PINCODE", "AGE", "AMOUNT", "LOAN", "SIGNATURE", "WITNESS", "BRANCH", "PRODUCT", "SCHEME", "PURPOSE", "TENURE"}


def toks(name):
    t = [x for x in re.split(r"[^A-Z]+", (name or "").upper()) if x and x not in TITLES]
    return t


def plausible(name):
    t = toks(name)
    return 1 <= len(t) <= 4 and any(len(x) > 1 for x in t) and not (set(t) & NOT_NAMES) and sum(len(x) for x in t) >= 4


def teq(x, y):
    """Same token, allowing one spelling slip in long tokens (SRINIVAS / SREENIVAS)."""
    if x == y:
        return True
    if min(len(x), len(y)) >= 5 and abs(len(x) - len(y)) <= 1:
        import difflib
        return difflib.SequenceMatcher(None, x, y).ratio() >= 0.88
    return False


def same_person(a, b):
    """Order-free token match; a single letter matches a token with that initial; needs one full-token match.
    A single joined token (as in UPI handles) matches the other name's tokens joined in either order."""
    ta, tb = toks(a), toks(b)
    if not ta or not tb:
        return False
    for one, other in ((ta, tb), (tb, ta)):
        if len(one) == 1 and len(other) > 1 and len(one[0]) >= 6 and one[0] in ("".join(other), "".join(reversed(other))):
            return True
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    pool, full = list(long_), 0
    for x in sorted(short, key=len, reverse=True):
        hit = next((y for y in pool if teq(x, y)), None)
        if hit:
            full += 1
        else:
            hit = next((y for y in pool if (len(x) == 1 and y[0] == x) or (len(y) == 1 and x[0] == y)), None)
        if not hit:
            return False
        pool.remove(hit)
    return full >= 1


# ---------- page 1 of every PDF
def page1(path):
    try:
        return subprocess.run(["pdftotext", "-layout", "-f", "1", "-l", "1", path, "-"], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return ""


HOLDER = r"account holder name|a/c holder name|customer name|name of the insured|insured name|pensioner name|(?<!co-)(?<!co)applicant|invoice to|borrower name|card ?holder name|policy ?holder(?: name)?|^\s*(?:\d+\)?\.?\s*)?name"
COPARTY = r"co-?applicant|co-?borrower|nominee|guarantor|joint holder"
NAME = r"((?:(?:MR|MRS|MS|SHRI|SMT|DR)\.?\s+)?[A-Za-z][A-Za-z.]*(?:\s[A-Za-z][A-Za-z.]*){0,3})"
BUREAU = re.compile(r"\b(CRIF|Experian|CIBIL|TransUnion|Equifax)\b", re.I)
SAL = re.compile(r"\b(?:Dear|Hi|Hello)\s+" + NAME, re.I)
ACCT = re.compile(r"(?:A/?c(?:count)?\.?(?:\s*(?:No\.?|number))?|ending(?:\s+with)?)\s*[:#]?\s*(?:[Xx*]+|\.\.)?\s*(\d{4})\b", re.I)


def _find_pdfs(U):
    pdfs = {}
    for p in glob.glob(os.path.join(U, "unlocked", "*.pdf")) + glob.glob(os.path.join(U, "attachments", "*", "*.pdf")):
        key = os.path.basename(p).split("__", 1)[-1] + "|" + (os.path.basename(p).split("__")[0] if "__" in os.path.basename(p) else os.path.basename(os.path.dirname(p)))
        if key not in pdfs or "unlocked" in p:
            pdfs[key] = p
    return pdfs


def _pdf_mentions(U, pdfs):
    """Name mentions on page 1 of every PDF."""
    mentions = []   # dict(name, role, source, doc, ids)
    for key, p in sorted(pdfs.items()):
        t = page1(p)
        if not t.strip():
            continue
        doc = os.path.relpath(p, U)
        lines = [l for l in t.splitlines() if l.strip()]
        is_bureau = bool(BUREAU.search(t)) and re.search(r"score", t, re.I) is not None
        ids = dict(customer_id=None, accounts=set())
        # printed in full or masked ('****** 1279'); some banks call it CRN or CIF ('CRN xxxxxx123')
        m = (re.search(r"Customer ID\s*:?\s*(?:[*Xx#.]+\s*)?(\d{4,})", t, re.I)
             or re.search(r"\b(?:CRN|CIF(?:\s*No\.?)?)\s*:?\s*(?:[*Xx#.]+\s*)?(\d{3,})\b", t))
        if m:
            ids["customer_id"] = m[1][-4:]
        for l in lines:
            if re.search(r"NEFT|RTGS|Bank Name|Account Name", l, re.I):
                continue  # payee account details on notices and invoices
            # full or masked account numbers ('ACCOUNT NO : ****** 27115'): the last 4 digits
            for a in re.findall(r"(?:Account\s*(?:number|No\.?)|A/C\s*No\.?)\s*:?\s*(?:[*Xx#.]+\s*)?(\d{4,18})\b", l, re.I):
                ids["accounts"].add(a[-4:])
        for i, l in enumerate(lines):  # account table under an "Account Number" column header (bank customer statements)
            if ids["customer_id"] and re.search(r"Account Number(?!\s*:)", l, re.I) and not re.search(r"\d{9,}", l):
                for nxt in lines[i + 1:i + 12]:
                    for a in re.findall(r"\b(\d{12,18})\b", nxt):
                        ids["accounts"].add(a[-4:])
        found = False
        for l in lines:
            for lab_rx, role in ((COPARTY, "coparty"), (HOLDER, "holder")):
                for m in re.finditer(r"(?i)(?:\b|^)(" + lab_rx + r")\s*(?:/\s*Name)?\s*[:#]?\s{1,40}" + NAME + r"(?=\s{2,}|$|,)", l):
                    label, nm = re.sub(r"^[\s\d).]+", "", m[1].lower()).strip(), m[2].strip()
                    if role == "holder" and re.match(COPARTY, label, re.I):
                        continue
                    if not plausible(nm):
                        continue
                    mentions.append(dict(name=nm, role=("bureau" if is_bureau and role == "holder" else role), label=label, source="pdf_p1",
                                         doc=doc, customer_id=ids["customer_id"], accounts=sorted(ids["accounts"])))
                    found = found or role == "holder"   # a nominee or co-applicant line does not name the holder
        for l in lines:  # "<x> ID/Name: <id> / <name>" (profile or member invoices)
            for m in re.finditer(r"ID\s*/\s*Name\s*:\s*\S+\s*/\s*" + NAME + r"(?=\s{2,}|$|,)", l, re.I):
                if plausible(m[1]):
                    mentions.append(dict(name=m[1].strip(), role="holder", label="id/name", source="pdf_p1", doc=doc,
                                         customer_id=None, accounts=[]))
                    found = True
        # statements that print the holder unlabelled in the left column, beside "Account No." in the right column
        if not found and ids["customer_id"]:
            for l in lines[:15]:
                m = re.match(r"\s*" + NAME + r"\s{3,}(?:Account|A/c)\s*(?:No\.?|Number)\b", l, re.I)
                if m and plausible(m[1].strip()) and len(m[1].split()) <= 4 and not re.search(r"statement|account|bank", m[1], re.I):
                    mentions.append(dict(name=m[1].strip(), role="holder", label="name beside account no + customer id", source="pdf_p1",
                                         doc=doc, customer_id=ids["customer_id"], accounts=sorted(ids["accounts"])))
                    found = True
                    break
        # statements that print the holder as the first line, followed by a Customer ID line
        if not found and ids["customer_id"] and plausible(lines[0].strip()) and len(lines[0].split()) <= 4:
            mentions.append(dict(name=lines[0].strip(), role="holder", label="first line + customer id", source="pdf_p1", doc=doc,
                                 customer_id=ids["customer_id"], accounts=sorted(ids["accounts"])))
    return mentions


# Matrimony-style "ID/Name: <id> / <name>"
# (covered by the generic label rule when written as "Name:"; nothing user-specific is coded here)

def _api_names(U):
    """App / bureau API names (step 1 of the ladder), if the source has them."""
    api_names = []
    for d in sorted(glob.glob(os.path.join(U, "chat_api_*"))):
        for f in ("bills.json", "credit_report.json"):
            p = os.path.join(d, f)
            if os.path.exists(p):
                x = json.load(open(p))
                body = x.get("body", x)
                data = body.get("data") if isinstance(body, dict) else None
                for b in (data if isinstance(data, list) else []):
                    if b.get("accountHolderName"):
                        api_names.append(dict(name=b["accountHolderName"], role="app_bill_holder", source=f, doc=None))
                if isinstance(data, dict) and data.get("name"):
                    api_names.append(dict(name=data["name"], role="bureau", source=f, doc=None))
    return api_names


def _cluster(api_names, mentions):
    """Cluster names into people."""
    people = []   # dict(names=Counter, roles=Counter, docs=set, customer_ids=set, accounts=set)
    for mn in api_names + mentions:
        tgt = next((pp for pp in people if any(same_person(mn["name"], n) for n in pp["names"])), None)
        if not tgt:
            tgt = dict(names=collections.Counter(), roles=collections.Counter(), docs=set(), customer_ids=set(), accounts=set(),
                       labels=collections.Counter())
            people.append(tgt)
        tgt["names"][mn["name"]] += 1
        tgt["roles"][mn["role"]] += 1
        tgt["labels"][mn.get("label", mn["role"])] += 1
        if mn.get("doc"):
            tgt["docs"].add(mn["doc"])
        if mn.get("customer_id"):
            tgt["customer_ids"].add(mn["customer_id"])
        if mn["role"] in ("holder", "bureau") and re.search(r"holder|pensioner|first line|beside", mn.get("label", "")):
            tgt["accounts"].update(mn.get("accounts") or [])

    # greedy clustering can leave the same written name in two clusters (each joined by a different partial form):
    # clusters that share an identical name (same tokens, any order) are one person
    _nk = lambda n: tuple(sorted(toks(n)))
    merged = True
    while merged:
        merged = False
        for i in range(len(people)):
            for j in range(i + 1, len(people)):
                if {_nk(n) for n in people[i]["names"]} & {_nk(n) for n in people[j]["names"]}:
                    a, b = people[i], people.pop(j)
                    for k in ("names", "roles", "labels"):
                        a[k].update(b[k])
                    for k in ("docs", "customer_ids", "accounts"):
                        a[k] |= b[k]
                    merged = True
                    break
            if merged:
                break
    return people


# ---------- self anchor
def pick(people, pred):
    c = [pp for pp in people if pred(pp)]
    return max(c, key=lambda pp: sum(pp["roles"].values())) if c else None


def stmt(pp):
    return bool(pp["customer_ids"]) and bool(pp["accounts"])


def _self_anchor(people):
    self_p, step = pick(people, lambda pp: pp["roles"]["bureau"] > 0), 1
    if not self_p:
        self_p, step = pick(people, stmt), 2
    if not self_p:
        self_p, step = pick(people, lambda pp: pp["roles"]["holder"] > 0 and any("applicant" in l or "insured" in l or "borrower" in l for l in pp["labels"])), 3
    grade = {1: "proven", 2: "corroborated", 3: "single", 4: "unconfirmed"}.get(step)
    anchor_checks = []
    if self_p and step == 1:
        st = [pp for pp in people if stmt(pp)]
        anchor_checks.append(f"bank statement holder agrees with bureau name: {any(pp is self_p for pp in st)}")
    return self_p, step, grade, anchor_checks


def _add_addressed_people(msgs, people):
    # names the user's messages address someone by: a person is added when the name is written with capitals,
    # has 2+ words and matches nobody known (single first names stay unmatched: too weak to be a person)
    sal_counts = collections.Counter(g.strip() for m in msgs for g in SAL.findall(m.get("text") or "") if plausible(g.strip()))
    for nm, c in sal_counts.most_common():
        if any(same_person(nm, n) for pp in people for n in pp["names"]):
            continue
        words = nm.split()
        if len(words) >= 2 and all(w[0].isupper() for w in words if w.upper() not in TITLES):
            people.append(dict(names=collections.Counter({nm: 0}), roles=collections.Counter(addressed=1), docs=set(),
                               customer_ids=set(), accounts=set(), labels=collections.Counter(addressed_in_messages=1)))
    return sal_counts


def _greeting_anchor(people, sal_counts, anchor_checks, self_p, step, grade):
    # step 4: no document names the holder, so take the person the user's own messages address most often.
    # Accepted only when clear (3+ greetings and at least twice the next person); graded unconfirmed.
    tally = sorted(((sum(c for nm, c in sal_counts.items() if any(same_person(nm, n) for n in pp["names"])), k)
                    for k, pp in enumerate(people)), reverse=True)
    if tally and tally[0][0] >= 3 and (len(tally) == 1 or tally[0][0] >= 2 * tally[1][0]):
        self_p, step, grade = people[tally[0][1]], 4, "unconfirmed"
        anchor_checks.append(f"holder taken from message greetings: {tally[0][0]} greetings, next person {tally[1][0] if len(tally) > 1 else 0}")
    else:
        anchor_checks.append("no holder found: no bureau, statement or loan document name and no clear greeting name")
    return self_p, step, grade


def _tag_messages(msgs, people, self_p, acct_owner):
    """Each message gets whose = self / other / unknown and whose_why."""
    unmatched_names = collections.Counter()
    seen_in = collections.defaultdict(list)
    whose_n = collections.Counter()
    full_rx = {}
    for i, pp in enumerate(people):
        ns = [toks(n) for n in pp["names"] if len(toks(n)) >= 2 and all(len(t) > 1 for t in toks(n))]
        alts = {r"\b" + r"[\s.]*".join(t) + r"\b" for n in ns for t in (n, list(reversed(n)))}
        if alts:
            full_rx[i] = re.compile("|".join(sorted(alts)), re.I)
    named_in = collections.defaultdict(list)
    for m in msgs:
        txt = m.get("text") or ""
        for i, rx in full_rx.items():
            if rx.search(txt):
                named_in[i].append(m["ts_iso"])
        hits, why = set(), []
        for a in set(ACCT.findall(txt)):
            for i in acct_owner.get(a, ()):
                hits.add(i)
                why.append(f"account ..{a}")
        for g in SAL.findall(txt):
            nm = g.strip()
            if not plausible(nm):
                continue
            i = next((k for k, pp in enumerate(people) if any(same_person(nm, n) for n in pp["names"])), None)
            if i is None:
                unmatched_names[nm] += 1
            else:
                hits.add(i)
                why.append("addressed by name")
        for i in hits:
            seen_in[i].append(m["ts_iso"])
        si = people.index(self_p) if self_p else None
        if not hits:
            w = "unknown"
        elif si in hits and len(hits) == 1:
            w = "self"
        elif si in hits:
            w = "self"  # mentions both; the holder is a party
            why.append("also names another person")
        else:
            w = "other"
        m["whose"], m["whose_why"] = w, sorted(set(why))
        whose_n[w] += 1
    return unmatched_names, seen_in, whose_n, named_in


def _codes(people, self_p):
    order = sorted(range(len(people)), key=lambda i: (people[i] is not self_p, -sum(people[i]["roles"].values())))
    codes = {}
    h = 0
    for i in order:
        if people[i] is self_p:
            codes[i] = "SELF"
        else:
            h += 1
            codes[i] = f"H{h}"
    return order, codes


def person_rec(i, private, people, codes, seen_in, named_in):
    pp = people[i]
    ts = sorted(seen_in.get(i, []))
    rec = dict(code=codes[i], roles=dict(pp["roles"]), labels=dict(pp["labels"]), documents=len(pp["docs"]),
               customer_ids=sorted("..." + c for c in pp["customer_ids"]), accounts=sorted(".." + a for a in pp["accounts"]),
               messages=len(ts), named_in_messages=len(named_in.get(i, [])),
               named_first=min(named_in[i])[:10] if named_in.get(i) else None, named_last=max(named_in[i])[:10] if named_in.get(i) else None,
               first_seen=ts[0][:10] if ts else None, last_seen=ts[-1][:10] if ts else None,
               relation=("co-party on documents (" + ", ".join(sorted(l for l in pp["labels"] if re.match(COPARTY, l))) + ")")
               if any(re.match(COPARTY, l) for l in pp["labels"]) else "not stated")
    if private:
        rec["names_as_written"] = dict(pp["names"])
        rec["docs"] = sorted(pp["docs"])
    return rec


def run(ctx: NodeContext) -> None:
    """Entry point. ctx.user_dir / ctx.run_dir are relative to the working directory (the runner chdirs there)."""
    U, R = ctx.user_dir, ctx.run_dir
    N3 = os.path.join(R, "n3")
    PRIV = os.path.join(R, "_private")
    os.makedirs(PRIV, exist_ok=True)
    t0 = time.time()

    if not shutil.which("pdftotext"):
        raise NodeError("pdftotext not found: install poppler (Mac: brew install poppler). Without it every PDF would look like an image.")

    pdfs = _find_pdfs(U)
    mentions = _pdf_mentions(U, pdfs)
    api_names = _api_names(U)
    people = _cluster(api_names, mentions)
    self_p, step, grade, anchor_checks = _self_anchor(people)

    # ---------- messages: account last 4 and salutations
    msgs = [json.loads(l) for l in open(os.path.join(N3, "messages.jsonl"))]
    acct_owner = {}
    for i, pp in enumerate(people):
        for a in pp["accounts"]:
            acct_owner.setdefault(a, set()).add(i)
    sal_counts = _add_addressed_people(msgs, people)
    if not self_p:
        self_p, step, grade = _greeting_anchor(people, sal_counts, anchor_checks, self_p, step, grade)
    unmatched_names, seen_in, whose_n, named_in = _tag_messages(msgs, people, self_p, acct_owner)

    with open(os.path.join(N3, "messages.jsonl"), "w") as fh:
        for m in msgs:
            fh.write(json.dumps(m, ensure_ascii=False) + "\n")

    # ---------- outputs
    order, codes = _codes(people, self_p)
    unmatched_names = collections.Counter({k: v for k, v in unmatched_names.items() if k[:1].isupper()})
    ident = dict(node="N3", part="identity", self_anchor=dict(step=step if self_p else None, grade=grade if self_p else None,
                                                              checks=anchor_checks),
                 people=[person_rec(i, True, people, codes, seen_in, named_in) for i in order], unmatched_salutations=dict(unmatched_names.most_common()),
                 whose=dict(whose_n))
    json.dump(ident, open(os.path.join(PRIV, "identity.json"), "w"), indent=1, ensure_ascii=False)
    summ = dict(ident, people=[person_rec(i, False, people, codes, seen_in, named_in) for i in order], unmatched_salutations=dict(
        count=sum(unmatched_names.values()), distinct=len(unmatched_names)))
    json.dump(summ, open(os.path.join(N3, "identity_summary.json"), "w"), indent=1)
    lp = os.path.join(N3, "n3_log.json")
    log = json.load(open(lp)) if os.path.exists(lp) else dict(node="N3", steps=[])
    log["steps"] = [s for s in log["steps"] if s["step"] != "identity"] + [dict(
        step="identity", secs=round(time.time() - t0, 2), pdfs_read=len(pdfs), name_mentions=len(mentions) + len(api_names),
        people=len(people), self_anchor_step=step if self_p else None, whose=dict(whose_n))]
    json.dump(log, open(lp, "w"), indent=1)
    print(json.dumps(dict(pdfs=len(pdfs), mentions=len(mentions), api_names=len(api_names), people=len(people),
                          anchor=dict(step=step if self_p else None, checks=anchor_checks), whose=dict(whose_n))))
    for p in summ["people"]:
        print(" ", {k: v for k, v in p.items()})
