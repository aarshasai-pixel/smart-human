"""N6 Read documents, part 2 (LLM + code checks): key fields from every document that is not a bank statement.

Node: run(ctx) reads and writes under ctx.run_dir; with ctx.llm off only code parsers and cached LLM answers are used.
Reads  <run_dir>/n6/documents.json and n6/text/, <run_dir>/_private/identity.json (names to mask)
Writes <run_dir>/n6/doc_facts.json   per document: kind, fields, checks, grade
Decisions (part 1, N6.2/N6.5/N6.7): the LLM reads a layout code does not know; code accepts a field only if its number or date
appears in the text, and runs the document's own arithmetic where it has one (card: previous - payments + spends + fees =
total due). Lenient to use, strict to learn: fields that fail a check are dropped and listed; the document is graded
full / partial / unreviewed. What the LLM sees is masked: holder and household names -> NAME, emails, phone numbers, PAN,
and every number of 9+ digits kept to its last 4 (XXXX1234). Answers are cached per file hash in the run folder (private).
"""
import hashlib, json, os, re

from smart_human.llm import client as llm
from smart_human.llm import runlog
from smart_human.pipeline.context import NodeContext
from smart_human.pipeline.parsers import email_service as email_service_parsers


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
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", t)
    t = re.sub(r"\b[A-Z]{5}\d{4}[A-Z]\b", "<pan>", t)
    t = re.sub(r"(?:\+91[\s-]?)?\b[6-9]\d{9}\b", "<phone>", t)
    t = re.sub(r"\b\d{5,}(\d{4})\b", lambda m: "XXXX" + m.group(1), t)
    return re.sub(r"[ \t]{3,}", "  ", t)


SCHEMA = {
    "card_statement": "issuer, card_last4, statement_date, payment_due_date, total_amount_due, minimum_amount_due, previous_balance, payments_credits, purchases_charges, fees_taxes, credit_limit, available_credit, emi_lines: list of {description, booking_date, original_amount, tenure_months, monthly_instalment}, transactions: list of {date, description, amount, cr_dr (CR for payments/credits, DR otherwise)} (every transaction line of the statement period, as printed)",
    "loan_document": "lender, document_subtype (statement letter / interest certificate / amortization schedule / sanction / other), loan_account_last4, letter_date, as_on_date, sanctioned_amount, current_emi, rate_of_interest, apr, emis_left, principal_outstanding, period_from, period_to, total_emis_paid_in_period, principal_paid_in_period, interest_paid_in_period, applicant_roles: list of roles named (applicant / co-applicant / guarantor), schedule: {principal, tenure_months, emi, first_due_date, last_due_date} if it is an amortization schedule",
    "payslip": "issuer, account_last4, pay_month, gross_amount, deductions, net_amount, employer_or_pension_authority",
    "invoice": "issuer, bill_kind (water / electricity / tax invoice / other), invoice_or_bill_date, period, amount_payable, amount_paid, consumer_or_account_last4",
    "insurance_policy": "insurer, product, policy_last4, period_start, period_end, premium_total, premium_includes_gst, sum_insured_or_idv, vehicle_registration (keep only the state and series letters and the last 2 digits, e.g. TS07GP..37), vehicle_make_year",
    "credit_report": "bureau, report_date, score, score_model, accounts_total, accounts_active, accounts_overdue, total_current_balance, enquiries_count",
    "other": "document_kind (your best name for it), issuer, date, the key amounts with their labels, any account or reference last 4",
}
SYSTEM = """You read one document's text for GoodScore's money agent and return its key fields as JSON.
The text was masked: names are NAME, long numbers keep only their last 4 digits (XXXX1234).
Rules: copy values exactly as printed (numbers without currency symbols; dates as printed); a field the document does not
state is null; never compute or guess a value; percentages as numbers. Return JSON only:
{"fields": {...}, "notes": "<one line: anything unclear>"}"""


def nums_in(t):
    return {re.sub(r"[,\s]", "", x).lstrip("0") or "0" for x in re.findall(r"\d[\d,]*(?:\.\d+)?", t)}


def check(fields, text):
    """Drop numeric values that are not in the text; returns (kept, dropped)."""
    have = nums_in(text)
    have_f = set()
    for n_ in have:
        try:
            have_f.add(round(float(n_), 2))
        except ValueError:
            pass
    kept, dropped = {}, []

    def ok(v, key=""):
        s = re.sub(r"[,\s₹]", "", str(v)).lstrip("0") or "0"
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", s):
            return True
        variants = {s, s.rstrip("0").rstrip(".") if "." in s else s, s + ".00", s + ".0", (s[:-3] if s.endswith(".00") else s)}
        if variants & have or round(float(s), 2) in have_f:  # by value: code returns 1234.5 for a printed '1,234.50'
            return True
        # a last-4 field is the tail of a longer account printed in the document
        return bool(str(key).endswith("last4") and any(n.endswith(s) for n in have))

    for k, v in (fields or {}).items():
        if isinstance(v, list):
            items = []
            for it in v:
                if not isinstance(it, dict):
                    continue  # a bare value in a list of records is malformed: dropped
                if isinstance(it, dict):
                    bad = [kk for kk, vv in it.items() if vv is not None and not ok(vv, kk)]
                    if bad:
                        dropped.append(f"{k}[].{','.join(bad)}")
                        it = {kk: vv for kk, vv in it.items() if kk not in bad}
                items.append(it)
            kept[k] = items
        elif isinstance(v, dict):
            sub = {kk: vv for kk, vv in v.items() if vv is None or ok(vv, kk)}
            dropped += [f"{k}.{kk}" for kk in v if kk not in sub]
            kept[k] = sub
        elif v is not None and not ok(v, k):
            dropped.append(k)
        else:
            kept[k] = v
    return kept, dropped


def f2(v):
    try:
        return float(re.sub(r"[,\s₹]", "", str(v)))
    except (TypeError, ValueError):
        return None


def build_prompts(docs, O, name_rx, only, max_chars):
    """{doc_id: (doc, full text, masked text for the LLM)} for every document that is not a bank statement."""
    todo = [d for d in docs if d.get("kind") not in ("bank_statement", "duplicate", "locked", "image_only") and d.get("grade") != "unreadable"]
    if only:
        todo = [d for d in todo if d["doc_id"] in only.split(",")]
    prompts = {}
    for d in todo:
        t = open(os.path.join(O, "text", d["doc_id"] + ".txt")).read()
        if d["kind"] == "credit_report":
            t = t[:8000]
        elif d["kind"] == "other":
            t = t[:4000]  # a document of no known kind: its first pages say what it is and carry the key figures
        prompts[d["doc_id"]] = (d, open(os.path.join(O, "text", d["doc_id"] + ".txt")).read(), mask(t, name_rx)[: max_chars])  # code reads the full text
    return prompts


def cache_path(CACHE, d):
    # cache key = file + the fields asked for: a changed schema re-reads only the documents of that kind
    cp = os.path.join(CACHE, d["sha1"] + "_" + hashlib.sha1(SCHEMA.get(d["kind"], SCHEMA["other"]).encode()).hexdigest()[:6] + ".json")
    # an answer cached before the schema key is reused only if the document is still the same kind (a re-typed document is re-read)
    old_cp = os.path.join(CACHE, d["sha1"] + ".json")
    if not os.path.exists(cp) and os.path.exists(old_cp) and d["kind"] != "card_statement":
        want = {w.split(":")[0].strip() for w in re.split(r",\s*(?![^{]*})", SCHEMA.get(d["kind"], SCHEMA["other"]))}
        have = set(((json.load(open(old_cp)) or {}).get("fields") or {}).keys())
        if len(want & have) >= len(want) / 2:  # the old answer was given for this kind's fields: reuse it
            cp = old_cp
    return cp


def card_checks(d, kept):
    """A card statement's own arithmetic (returned) and its transaction lines against its totals (set on kept)."""
    arith = None
    if d["kind"] == "card_statement":
        pb, pc, pu, fe, td = (f2(kept.get(k)) for k in ("previous_balance", "payments_credits", "purchases_charges", "fees_taxes", "total_amount_due"))
        if None not in (pb, pc, pu, td):
            arith = "pass" if abs(pb - pc + pu + (fe or 0) - td) <= 1 else f"fail ({pb} - {pc} + {pu} + {fe or 0} != {td})"
    if d["kind"] == "card_statement" and kept.get("transactions"):
        # the transaction lines must add up to the statement's own totals (payments/credits; purchases + fees)
        tx = kept["transactions"]
        cr = round(sum(f2(t.get("amount")) or 0 for t in tx if str(t.get("cr_dr", "")).upper().startswith("CR")), 2)
        dr = round(sum(f2(t.get("amount")) or 0 for t in tx if not str(t.get("cr_dr", "")).upper().startswith("CR")), 2)
        pc_, pu_, fe_ = (f2(kept.get(k)) for k in ("payments_credits", "purchases_charges", "fees_taxes"))
        okc = pc_ is None or abs(cr - pc_) <= 1
        okd = pu_ is None or abs(dr - pu_ - (fe_ or 0)) <= 1 or abs(dr - pu_) <= 1
        kept["transactions_check"] = "pass" if okc and okd else f"fail (credits {cr} vs {pc_}; debits {dr} vs {pu_} + {fe_ or 0})"
    return arith


def extract(prompts, CACHE, out, outp, node, *, no_llm, model):
    """Reads every document (code parser, cache, then the LLM), checks the fields, and saves out after each one."""
    budget_hit = False
    for did, (d, text, masked) in prompts.items():
        cp = cache_path(CACHE, d)
        det = email_service_parsers.parse_document(d["kind"], text, issuer=d.get("issuer_hint"), subtype=d.get("subtype"))
        complete = bool(det) and email_service_parsers.document_is_complete(d["kind"], text, det)
        source, ans = "llm", None
        if complete:
            ans, source = {"fields": det, "notes": "deterministic email-service parser"}, "email_service"
        elif os.path.exists(cp):
            ans = json.load(open(cp))
            if not (ans or {}).get("fields"):
                ans = None  # an empty answer cached by an older run must not block a retry
        if ans is None and not complete and not budget_hit and not no_llm:
            user = f"Document kind (from structure tests): {d['kind']}{' / ' + d['subtype'] if d.get('subtype') else ''}\nFields to return: {SCHEMA.get(d['kind'], SCHEMA['other'])}\n\nTEXT:\n{masked}"
            try:
                ans, meta = llm.call(f"n6:{did}", SYSTEM, user, model=model, max_tokens=4000)
                if (ans or {}).get("fields"):  # a failed or empty answer is never cached: it would block every later retry
                    json.dump(ans, open(cp, "w"), indent=1, ensure_ascii=False)
            except llm.BudgetExceeded as e:
                node.problem(str(e))
                print("stopped:", e)
                budget_hit = True
            except RuntimeError as e:
                node.problem(f"{did}: {e}")
                if llm.STATE["calls"] <= 1:
                    raise
        if det and not complete:
            # what code already read is kept even when the LLM failed, was skipped (budget) or read less
            source = "llm+email_service" if (ans or {}).get("fields") else "email_service_partial"
            # each side is checked against the text first, so a wrong code value cannot push out a right LLM value
            det_ok, _ = check(det, masked if not text else text)
            llm_ok, _ = check((ans or {}).get("fields"), masked)
            ans = dict(ans or {}, fields=email_service_parsers.merge_fields(det_ok, llm_ok))
        if not ans or not ans.get("fields"):
            continue  # nothing read by code or LLM: the document stays unread (it is not recorded as read)
        # code values were read from the full text (the masked copy is cut at max_chars): check against what was read
        kept, dropped = check((ans or {}).get("fields"), text if det else masked)
        arith = card_checks(d, kept)
        grade = "unreviewed" if not dropped and arith in (None, "pass") and source != "email_service_partial" else "partial"
        out[did] = dict(doc_id=did, email=d["email"], file=d["file"], kind=d["kind"], subtype=d.get("subtype"), fields=kept,
                        dropped_not_in_text=dropped, arithmetic=arith, grade=grade, extract_source=source,
                        llm_note=(ans or {}).get("notes"))
        json.dump(out, open(outp, "w"), indent=1, ensure_ascii=False)


def run(ctx: NodeContext, *, dry_run=False, only=None, max_chars=14000) -> None:
    """Entry point. ctx.run_dir is relative to the working directory (the runner chdirs there).
    With ctx.llm off: code parsers only (cached LLM answers still used); no new LLM calls.
    dry_run: print the estimate, write n6/extract_dryrun.json and stop. only: comma-separated doc ids."""
    run_dir, no_llm = ctx.run_dir, not ctx.llm
    O = os.path.join(run_dir, "n6")
    docs = json.load(open(os.path.join(O, "documents.json")))
    CACHE = os.path.join(O, "llm_cache")
    os.makedirs(CACHE, exist_ok=True)
    name_rx = load_name_rx(run_dir)
    prompts = build_prompts(docs, O, name_rx, only, max_chars)
    est_in = sum(len(SYSTEM) / 3.5 + len(m) / 3.2 for _, _, m in prompts.values())
    est_out = 500 * len(prompts)
    (pin, pout), _ = llm.price(ctx.model)
    usd = round(2 * (est_in / 1e6 * pin + est_out / 1e6 * pout), 2)  # doubled: the first loop run cost twice its estimate
    print("estimate", json.dumps(dict(documents=len(prompts), tokens_in=int(est_in), tokens_out=est_out, usd=usd)))
    if dry_run:
        k = next(iter(prompts))
        json.dump(dict(example_doc=k, masked_text=prompts[k][2][:3000]), open(os.path.join(O, "extract_dryrun.json"), "w"), indent=1, ensure_ascii=False)
        return

    log = runlog.RunLog(run_dir, "N6 document extraction")
    outp = os.path.join(O, "doc_facts.json")
    out = json.load(open(outp)) if os.path.exists(outp) else {}
    with log.node("N6 extract", "LLM reads key fields per document; code keeps only values found in the text", os.path.basename(run_dir)) as node:
        extract(prompts, CACHE, out, outp, node, no_llm=no_llm, model=ctx.model)
        node.done(f"{len(out)} documents read")
    log.finish(f"LLM ${llm.STATE['cost']:.3f} in {llm.STATE['calls']} call(s)")
    print(json.dumps(dict(documents=len(out), cost_usd=round(llm.STATE["cost"], 3), calls=llm.STATE["calls"],
                          partial=sum(1 for v in out.values() if v["grade"] == "partial"),
                          arithmetic_fail=sum(1 for v in out.values() if str(v.get("arithmetic")).startswith("fail")))))
