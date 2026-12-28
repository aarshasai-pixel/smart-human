"""The exact checks of T6 (§6). Each returns problems in plain words the model can act on (§9), tagged with its check
number for the trace (P11). Judgment checks are not here (K3): cause words -> auditor, URLs and app paths -> Tier 0,
current-state contradictions -> safety and consistency."""
import json
import re
from datetime import date

from smart_human.agent.core import numbers
from smart_human.agent.model.ids import RAW_PREFIXES, prefix
from smart_human.agent.model.objects import CLAIM_TYPES, DEPTHS, PERSONS, STRENGTHS
from smart_human.agent.tools.resolve import dossier_kind

DATA_PREFIXES = set(RAW_PREFIXES) | {"fact", "page", "txn", "chk", "user"}
DATA_KINDS = {"dossier_fact", "dossier_derived", "dossier_web", "dossier_ref"}
KINDS = ("act", "fix", "save", "check", "question")
OPPORTUNITY_KINDS = ("avoid", "recover", "switch", "use_existing", "claim", "entitlement", "protect")
DERIVED_PREFIXES = {"calc", "count"}
DERIVED_KINDS = {"dossier_derived"}


def P(check, text):
    return dict(check=check, problem=text)


def c1_fields(ctx, f, area_ids):
    out = []
    for k in ("area", "subject", "person", "depth", "title", "claims", "produced_by"):
        if f.get(k) in (None, "", [], {}):
            out.append(P(1, f"field {k} is missing"))
    if f.get("area") and f["area"] not in area_ids:
        out.append(P(1, f"area {f['area']!r} is not on this run's area map; use one of: {', '.join(sorted(area_ids))}"))
    if f.get("person") and f["person"] not in PERSONS:
        out.append(P(1, f"person must be one of {', '.join(PERSONS)}"))
    if f.get("depth") and f["depth"] not in DEPTHS:
        out.append(P(1, f"depth must be one of {', '.join(DEPTHS)}"))
    for i, c in enumerate(f.get("claims") or [], 1):
        if not isinstance(c, dict) or not c.get("text"):
            out.append(P(1, f"claim {i}: needs text"))
            continue
        if c.get("type") not in CLAIM_TYPES:
            out.append(P(1, f"claim {i}: type must be one of {', '.join(CLAIM_TYPES)}"))
        if c.get("strength", "is") not in STRENGTHS:
            out.append(P(1, f"claim {i}: strength must be is or likely"))
        if not c.get("support"):
            out.append(P(2, f"claim {i}: no support IDs (A2: no ID, no claim)"))
    return out


def c2_ids(ctx, f, cache):
    out = []
    for i, c in enumerate(f.get("claims") or [], 1):
        sup = c.get("support") or []
        for sid in sup:
            r = cache(sid)
            if not r.get("exists"):
                hint = ""
                if prefix(sid) == "fact" and ctx.t2 is None:
                    hint = (" This run has a profile page only, so fact: IDs do not exist: cite the page line as page:<key>#L<n> "
                            "from t2_profile_page, or the raw item (sms:, email:, bureau:) it rests on.")
                out.append(P(2, f"claim {i}: {sid} does not exist for this user and run ({r.get('reason')}).{hint}"))
        kinds = {prefix(s) for s in sup}
        dkinds = {dossier_kind(s) for s in sup} - {""}
        t = c.get("type")
        if t == "data" and not (kinds & DATA_PREFIXES or dkinds & DATA_KINDS):
            out.append(P(2, f"claim {i}: a data claim needs raw evidence, a fact:, page:, txn:, chk: or dossier ID"))
        if t == "knowledge" and "ref" not in kinds and "dossier_ref" not in dkinds:
            out.append(P(2, f"claim {i}: a knowledge claim needs a reference sentence (ref:...#sN from t4_lookup)"))
        if t == "derived" and not (kinds & DERIVED_PREFIXES or dkinds & DERIVED_KINDS):
            out.append(P(2, f"claim {i}: a derived claim needs a calc:, count: or d### ID (A1: numbers only from code)"))
        for sid in sup:
            if dossier_kind(sid) == "dossier_derived":
                r = cache(sid)
                rec = r.get("record") or {}
                if r.get("exists") and (not rec.get("formula") or not rec.get("sources")):
                    out.append(P(2, f"claim {i}: {sid} must carry its formula and input ids"))
            if dossier_kind(sid) == "dossier_ref":
                blob = f"{f.get('title') or ''} {c.get('text') or ''} {(f.get('money_at_stake') or {}).get('kind') or ''}"
                if "illustrat" not in blob.lower() and (f.get("money_kind") or "") != "illustrative":
                    out.append(P(2, f"claim {i}: {sid} is a public typical value: mark the finding illustrative"))
    return out


def _source_values(r):
    return numbers.values(r.get("text") or "") + numbers.values(r.get("value")) + numbers.values(r.get("record"))


def c3_numbers(ctx, f, cache):
    out, warn = [], []
    for i, c in enumerate(f.get("claims") or [], 1):
        sup = [s for s in c.get("support") or [] if cache(s).get("exists")]
        all_vals = []
        coded_vals = []
        for s in sup:
            v = _source_values(cache(s))
            all_vals += v
            if prefix(s) in DERIVED_PREFIXES:
                coded_vals += v
        pointers = {}
        for p in c.get("numbers") or []:
            if isinstance(p, dict) and p.get("source"):
                pointers.setdefault(float(p.get("value", 0) or 0), []).append(p["source"])
        for n in numbers.extract(c.get("text", "")):
            pts = [s for v, ss in pointers.items() if abs(v - n["value"]) <= n["tol"] for s in ss]
            if pts:
                ok = any(cache(s).get("exists") and numbers.found(n, _source_values(cache(s))) for s in pts)
                where = " or ".join(pts)
            else:
                ok = numbers.found(n, all_vals)
                where = " or ".join(sup) or "the cited sources"
            if not ok:
                fix = ("If it is a total, difference, rate or count you worked out, compute it with t3_calc (e.g. sum_evidence, "
                       "days_between) or t1_count and cite that result.")
                out.append(P(3, f"claim {i}: {n['raw']} is not in {where}. {fix}"))
            elif n["kind"] == "count" and n["value"] <= 10 and not numbers.found(n, coded_vals):
                warn.append(f"claim {i}: the count {n['raw']} was traced only to raw text, not to a count: or calc: result")
    return out, warn


def c4_money(ctx, f, cache):
    m = f.get("money_at_stake") or {}
    amount = m.get("amount") if m.get("amount") not in (None, "") else m.get("value")
    if not m or amount in (None, ""):
        return []
    src = m.get("source") or ""
    if prefix(src) != "calc":
        return [P(4, "money_at_stake must come from a calc: result (cite it in money_at_stake.source); never type it")]
    r = cache(src)
    if not r.get("exists"):
        return [P(4, f"money_at_stake cites {src}, which does not exist in this run")]
    try:
        v = float(amount)
    except (TypeError, ValueError):
        return [P(4, "money_at_stake.amount must be a number")]
    if not numbers.found(dict(value=v, kind="amount", tol=0.5), _source_values(r)):
        return [P(4, f"money_at_stake {v} is not in {src}")]
    return []


def c5_knowledge(ctx, f, cache):
    from smart_human.agent.tools.t4_reference import verify_support
    out = []
    for i, c in enumerate(f.get("claims") or [], 1):
        if c.get("type") != "knowledge":
            continue
        refs = [s for s in c.get("support") or [] if prefix(s) == "ref"]
        good = []
        for s in refs:
            if "#s" not in s:
                out.append(P(5, f"claim {i}: cite the supporting sentence ({s}#sN), not the whole lookup"))
                continue
            r = cache(s)
            rec = r.get("record") or {}
            if not r.get("exists"):
                continue
            if rec.get("status") != "found":
                out.append(P(5, f"claim {i}: {s} comes from a lookup whose status is {rec.get('status')}; only 'found' may be stated as fact — ask or say it could not be confirmed"))
            elif rec.get("conflict"):
                out.append(P(5, f"claim {i}: sources disagree on {s}; say so in the finding or ask, don't state it"))
            elif not rec.get("usable", True):
                out.append(P(5, f"claim {i}: {s} is not a usable sentence"))
            else:
                good.append(s)
        if good:
            v = verify_support(ctx, good, c["text"])
            for s in good:
                verdict = (v.get(s) or {}).get("verdict")
                if verdict != "yes":
                    out.append(P(5, f"claim {i}: the support check on {s} said {verdict!r} ({(v.get(s) or {}).get('reason')}); "
                                    "only 'yes' counts — rephrase the claim to what the quote says, or look it up again"))
    return out


def c6_person(ctx, f):
    if f.get("person") == "unknown" and not f.get("questions"):
        return [P(6, "person is unknown: add a question that asks whose it is (A3)")]
    return []


def c7_time(ctx, f):
    out = []
    cut = ctx.run.data_cutoff
    for i, c in enumerate(f.get("claims") or [], 1):
        a = str(c.get("as_of") or "")
        if not a:
            out.append(P(7, f"claim {i}: as_of is missing (A6)"))
            continue
        try:
            date.fromisoformat(a[:10])
        except ValueError:
            out.append(P(7, f"claim {i}: as_of {a!r} is not a date (YYYY-MM-DD)"))
            continue
        if cut and a[:10] > cut:
            out.append(P(7, f"claim {i}: as_of {a[:10]} is after the data cut-off {cut}"))
    return out


def c8_howto(ctx, f, cache):
    from smart_human.agent.tools.t5_howto import library
    lib = library(ctx)
    cited = [s for s in (f.get("action") or {}).get("cites", []) if prefix(s) == "howto"]
    cited += [s for c in f.get("claims") or [] for s in c.get("support") or [] if prefix(s) == "howto"]
    out = []
    for h in cited:
        e = lib.get(h)
        if not e:
            out.append(P(8, f"{h} is not in the how-to library"))
        elif e.get("status") == "retired":
            out.append(P(8, f"{h} is retired; find another entry or keep the action general"))
        elif e.get("status") == "draft" and not lib.include_drafts:
            out.append(P(8, f"{h} is a draft (not approved by a person yet); keep the action general instead"))
    return out


def norm_subject(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


VEHICLE = re.compile(r"\b[A-Z]{2}\s?\d{1,2}\s?[A-Z]{0,3}\s?\d{3,4}\b")


def subject_index(ctx):
    idx = ctx.state.get("_subjects")
    if idx is None:
        idx = {"general"}
        if ctx.t1 is not None:
            for col in ("counterparty", "entity", "sender"):
                idx |= {norm_subject(v) for v in ctx.t1.distinct(col)}
            for r in ctx.t1.db.execute("select id, text from items"):
                if r[0].startswith("bureau:"):
                    idx.add(norm_subject(r[0]))
                idx |= {norm_subject(v) for v in VEHICLE.findall(r[1] or "")}
        for r in ctx.source.ledger() if ctx.source else []:
            if r.get("counterparty"):
                idx.add(norm_subject(ctx.masker.text(r["counterparty"])))
        idx.discard("")
        ctx.state["_subjects"] = idx
    return idx


def subject_suggestions(ctx, s, n=6):
    """Values from the data that share a word with the rejected subject, as they appear in T1 (masked)."""
    words = [w for w in re.findall(r"[a-z0-9]{3,}", str(s or "").lower()) if w not in ("and", "the", "ltd", "limited", "bank", "insurance")]
    if not words or ctx.t1 is None:
        return []
    out = []
    for col in ("entity", "counterparty", "sender"):
        for v in ctx.t1.distinct(col):
            if v and any(w in str(v).lower() for w in words) and v not in out:
                out.append(v)
            if len(out) >= n:
                return out
    return out


def c_subject(ctx, f):
    s = f.get("subject")
    if s and norm_subject(s) not in subject_index(ctx):
        sug = subject_suggestions(ctx, s)
        tail = (f" Values in the data that match: {', '.join(map(str, sug))}." if sug else "")
        return [P(9, f"subject {s!r} is not a value in the user's data: copy one counterparty, entity or sender from a T1 result, "
                     f"a bureau: account ID, or a vehicle number; one subject per finding.{tail} Use 'general' only for a finding "
                     "about the whole picture.")]
    return []


def c_card(ctx, f):
    """Check 10: a finding is a card a person can act on: a kind, and numbered steps unless it is only a question."""
    out = []
    kind = (f.get("kind") or "").strip()
    if kind not in KINDS + OPPORTUNITY_KINDS:
        out.append(P(10, f"kind must be one of {', '.join(KINDS + OPPORTUNITY_KINDS)}"))
    act = f.get("action") or {}
    text = act.get("text") if isinstance(act, dict) else str(act)
    if kind != "question" and not str(text or "").strip():
        out.append(P(10, "action is empty: give the numbered steps (1. ... 2. ...). Only a kind 'question' finding may have no action; "
                         "then put the question in questions."))
    if kind == "question" and not (f.get("questions") or str(text or "").strip()):
        out.append(P(10, "a question finding needs the question in questions"))
    return out


def _norm_title(t):
    return re.sub(r"[^a-z0-9]", "", str(t or "").lower())


def c_duplicate(ctx, f, key):
    """Check 11: one issue is one finding. Same key and same title, or same key and kind on a named subject, is a repeat."""
    for r in ctx.rows("findings.jsonl"):
        if r.get("status") == "removed" or r.get("insight_key") != key:
            continue
        if r.get("finding_id") in (f.get("related") or []):
            continue   # an explicit follow-up (an auditor's fix) names the finding it replaces
        same_title = _norm_title(r.get("title")) == _norm_title(f.get("title"))
        same_kind = (r.get("kind") or "") == (f.get("kind") or "") and norm_subject(f.get("subject")) != "general"
        if same_title or same_kind:
            return [P(11, f"this repeats {r.get('finding_id')} ({r.get('title')!r}, same area and subject). One issue is one finding: "
                          "do not propose it again. If you have a different issue, give it its own title and subject; if an auditor "
                          "asked for a fix, list the old finding in related.")]
    return []


STOCK = re.compile(r"(?i)\b(outstanding|balance|principal|sanction|total (?:debt|liab\w*|due|owed)|exposure|limit|loan amount|"
                   r"overdue|amount due|bill amount|liabilit\w*|co-?applicant)\b")
NONBASE = re.compile(r"(?i)(not new (?:cash|borrowing|money)|cross-[\w ]{0,20}sum|cumulative|re-?issued|"
                     r"renewals? of the same|sum across|aggregate of|lifetime total)")
RATE_ID = re.compile(r"(?i)^r_.*(rate|apr|interest|roi)")
SAVING_WORDS = re.compile(r"(?i)\b(save|saves|saving|savings of|cut|reduce|lower your|wasted|stop paying)\b")
TOTAL_FIELD = re.compile(r"(?i)\b(emi|instal+ment|dues?|outstanding|overdue|balance|premium|spend|spent|total|payments?|"
                         r"recharges?|bill|charges? paid|money out)\b")
FORMULA_IDS = re.compile(r"\b(f\d{4}[a-z]?|d\d{3}|w\d{3}|r_[a-z0-9_]+)\b")
ONLY_USER = re.compile(r"(?i)\b(only the (?:user|person) knows|ask (?:the )?(?:user|person)|if (?:this|it) is yours|"
                       r"whose|depends on)\b")


def _dossier_facts(ctx):
    rec = ctx.get("dossier/facts.json") or {}
    rows = rec.get("facts") or []
    return {r["fid"]: r for r in rows if r.get("fid")}, rows


def _cited_ids(f):
    ids = []
    for c in f.get("claims") or []:
        ids += [s for s in c.get("support") or [] if isinstance(s, str)]
    src = (f.get("money_at_stake") or {}).get("source") or ""
    if src:
        ids.append(src)
    formula = f.get("money_formula") or (f.get("money_at_stake") or {}).get("formula") or ""
    ids += FORMULA_IDS.findall(str(formula))
    return list(dict.fromkeys(ids))


TAX = re.compile(r"(?i)\b(tax|deduct\w*|80c|80d|80e|24\s*\(?b\)?|section 24|regime|rebate|exempt\w*)\b")
TAX_BASE = re.compile(r"(?i)\b(interest|premium|deduct\w*|limit|cap|paid|contribution|investment|principal|repaid|rent)\b")


def _tax_base_as_saving(ctx, f, formula):
    """A tax finding whose money is the interest, premium or deduction itself: the saving is that amount times the
    person's tax rate, not the amount."""
    blob = f"{f.get('title') or ''} {f.get('area') or ''} " + " ".join(c.get("text") or "" for c in f.get("claims") or [])
    if not TAX.search(blob):
        return []
    ids = [i for i in FORMULA_IDS.findall(formula)
           if dossier_kind(i) in ("dossier_fact", "dossier_derived") or i.startswith("r_")]
    if not ids or "*" in formula or "/" in formula:
        return []
    facts, _ = _dossier_facts(ctx)
    base = [i for i in ids if (i.startswith("r_") and re.search(r"(?i)limit|cap|deduct", i))
            or TAX_BASE.search(f"{(facts.get(i) or {}).get('field') or ''} {(facts.get(i) or {}).get('item') or ''}")]
    if base:
        return [P(12, f"the money is the interest, premium or deduction itself {base[:4]}: a deduction is not the "
                      "tax saved. Price the saving as the deductible amount times the tax rate (r_tax_slab_low, _mid or "
                      "_top, marked illustrative), or drop the money and keep the step")]
    return []


def c12_saving_not_stock(ctx, f, cache):
    """Check 12: a saving that is only a balance or a total is not a saving."""
    money = f.get("money_at_stake") or {}
    formula = str(f.get("money_formula") or money.get("formula") or "")
    tax = _tax_base_as_saving(ctx, f, formula) if formula else []
    if tax:
        return tax
    blob = f"{f.get('title') or ''} {f.get('kind') or ''} " + " ".join(c.get("text") or "" for c in f.get("claims") or [])
    if not SAVING_WORDS.search(blob) and f.get("kind") != "save":
        return []
    ids = [i for i in _cited_ids(f) if dossier_kind(i) in ("dossier_fact", "dossier_derived")]
    if formula:
        ids = [i for i in FORMULA_IDS.findall(formula) if dossier_kind(i) in ("dossier_fact", "dossier_derived")] or ids
        if re.search(r"[*/-]|emi\(|interest_total\(|min\(|max\(", formula):
            return []
    if not ids:
        return []
    facts, _ = _dossier_facts(ctx)
    stock = []
    for i in ids:
        r = facts.get(i) or (cache(i).get("record") or {})
        label = f"{r.get('field') or ''} {r.get('item') or ''} {r.get('name') or ''}"
        if STOCK.search(label) or TOTAL_FIELD.search(label):
            stock.append(i)
    if stock and (not formula or not re.search(r"[*/-]|emi\(|interest_total\(", formula)):
        return [P(12, f"money is just a balance, total or amount owed {stock[:4]}: that is not a saving. "
                      "Price what the move saves, recovers or avoids, or drop the money")]
    return []


def c13_rate_on_nonbase(ctx, f, cache):
    """Check 13: a rate applied to a running total, re-issue or 'not new cash'."""
    formula = str(f.get("money_formula") or (f.get("money_at_stake") or {}).get("formula") or "")
    if not formula:
        return []
    ids = FORMULA_IDS.findall(formula)
    rates = [i for i in ids if RATE_ID.match(i)] or ([1] if re.search(r"\*\s*0?\.\d|/\s*100\b", formula) else [])
    if not rates:
        return []
    facts, _ = _dossier_facts(ctx)
    bad = []
    for i in ids:
        if dossier_kind(i) not in ("dossier_fact", "dossier_derived"):
            continue
        r = facts.get(i) or (cache(i).get("record") or {})
        label = f"{r.get('field') or ''} {r.get('note') or ''} {r.get('name') or ''}"
        if NONBASE.search(label):
            bad.append(i)
    if bad:
        return [P(13, f"a rate is applied to {bad[:4]}, which its own label calls a running total, re-issue or "
                      "'not new cash': use the live outstanding principal, or drop the money")]
    return []


DMY = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")
FIELD_SOURCE = re.compile(r"\([^)]*\)")
FIELD_FILLER = re.compile(r"(?i)\b(principal|last|stated|current|latest|reported|as on|as of)\b")
# A state (a rate, a balance, a status) is replaced by its newer value; an amount over a period (interest paid in a
# year, spend in a month) is not, since two periods are two facts.
STATE_FIELD = re.compile(r"(?i)\b(rate|roi|apr|outstanding|balance|status|emi|instal+ment|tenure|emis? left|limit|"
                         r"overdue|score|principal)\b")
FLOW_FIELD = re.compile(r"(?i)\b(paid|total|spent|spend|charges?|received|credited|debited|for fy|per year|in the year|"
                        r"during|window|count|number of)\b")


def _same_value(a, b):
    try:
        return abs(float(str(a).replace(",", "")) - float(str(b).replace(",", ""))) < 1e-9
    except (TypeError, ValueError):
        return str(a).strip().lower() == str(b).strip().lower()


def _fact_date(r):
    """A fact's date: its as_of, else a date written in its item or field (a statement 'dated 24.12.2025')."""
    from smart_human.agent.dossier.facts import parse_date
    d = parse_date(r.get("as_of"))
    if d:
        return d
    for text in (r.get("item"), r.get("field")):
        m = DMY.search(str(text or ""))
        if m:
            try:
                return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            except ValueError:
                pass
        d = parse_date(text)
        if d:
            return d
    return None


def _fact_key(r):
    """(account, field) with the source label dropped: 'interest rate (bureau)' and 'interest rate (lender letter)'
    of account ..1234 are one field. The account is its last four digits when the item names them."""
    item = str(r.get("item") or "")
    tail = TAIL.search(item)
    acct = tail.group(1).lower() if tail else re.sub(r"\W+", " ", item.lower()).strip()
    field = FIELD_FILLER.sub(" ", FIELD_SOURCE.sub(" ", str(r.get("field") or "").lower()))
    return acct, re.sub(r"\s+", " ", field).strip()


def newer_values(ctx, ids):
    """For each cited dossier fact, the newest fact of the same account and field that is dated later and holds a
    different value: [{cited, cited_value, cited_as_of, newer, value, as_of, field}]. Any profile, any field."""
    facts, rows = _dossier_facts(ctx)
    if not rows:
        return []
    by_key = {}
    for o in rows:
        if o.get("section") == "newer_than_profile":
            continue
        k = _fact_key(o)
        if k[0] and k[1]:
            by_key.setdefault(k, []).append(o)
    out = []
    for sid in dict.fromkeys(ids or []):
        r = facts.get(sid)
        bare_field = FIELD_SOURCE.sub(" ", str((r or {}).get("field") or ""))
        if not r or not STATE_FIELD.search(bare_field) or FLOW_FIELD.search(bare_field):
            continue
        d0 = _fact_date(r)
        if not d0:
            continue
        best = None
        for o in by_key.get(_fact_key(r), []):
            if o.get("fid") == sid:
                continue
            if r.get("period") and o.get("period") and o.get("period") != r.get("period"):
                continue
            if _same_value(o.get("value"), r.get("value")):
                continue
            d1 = _fact_date(o)
            if d1 and d1 > d0 and (best is None or d1 > best[0]):
                best = (d1, o)
        if best:
            o = best[1]
            out.append(dict(cited=sid, cited_value=r.get("value"), cited_as_of=d0.isoformat(), newer=o["fid"],
                            value=o.get("value"), as_of=best[0].isoformat(), field=o.get("field")))
    return out


def c14_superseded(ctx, f, cache):
    """Check 14: a cited value superseded by a newer value of the same account and field (any source label). Citing
    both, the old and the new, is a comparison and passes; citing only the old one is stale."""
    cited = _cited_ids(f)
    out = []
    for n in newer_values(ctx, cited):
        if n["newer"] in cited:
            continue
        out.append(P(14, f"{n['cited']} ({n['cited_value']}, {n['cited_as_of']}) is out of date: {n['newer']} "
                         f"({n['value']}, {n['as_of']}) is a newer value of the same account and field. Use "
                         f"{n['newer']}, or cite both and say what changed"))
    return out


def c15_formula(ctx, f, cache):
    """Check 15: a money formula that does not compute from its cited ids."""
    formula = str(f.get("money_formula") or (f.get("money_at_stake") or {}).get("formula") or "")
    if not formula:
        return []
    from smart_human.agent.dossier.calc import CalcError, evaluate, ids_in
    period = (f.get("money_at_stake") or {}).get("period") or f.get("money_period") or ""
    bare = _bare_numbers(formula, period)
    if bare:
        return [P(15, f"money formula uses numbers that are not ids: {bare[:6]}. Build it only from fact, derived or "
                      "public-value ids (copy the formula dossier_calc used); a whole number 1 to 12 (months) or 100 "
                      "is allowed only as a multiplier or divisor, with the period set. A limit, cap or balance on its own is not money saved")]

    def resolve_n(ident):
        r = cache(ident)
        if not r.get("exists"):
            return None
        v = r.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
        rec = r.get("record") or {}
        n = rec.get("number") if rec.get("number") is not None else rec.get("value")
        try:
            return float(n)
        except (TypeError, ValueError):
            return None

    try:
        evaluate(formula, resolve_n)
    except CalcError as exc:
        return [P(15, f"money formula does not compute from its cited ids: {exc}")]
    missing = [i for i in ids_in(formula) if not cache(i).get("exists")]
    if missing:
        return [P(15, f"money formula cites ids that do not exist: {missing[:6]}")]
    ids = FORMULA_IDS.findall(formula)
    if ids and all(_is_rate(ctx, i, cache) for i in ids):
        return [P(15, f"the money is only a rate {ids[:4]}, not an amount: multiply the rate by the balance it "
                      "applies to (an outstanding, a balance moved) and divide by 100, or drop the money")]
    return []


def _is_rate(ctx, ident, cache):
    if ident.startswith("r_"):
        return bool(RATE_ID.match(ident))
    facts, _ = _dossier_facts(ctx)
    row = facts.get(ident)
    if row:
        return bool(re.search(r"(?i)\b(rate|roi|apr)\b", str(row.get("field") or "")))
    rec = (cache(ident) if cache else {}) or {}
    label = json.dumps(rec.get("record") or rec, default=str)[:400]
    return bool(re.search(r"(?i)\b(rate|roi|apr)\b", label)) and not re.search(r"(?i)\b(outstanding|balance|amount)\b", label)


COUNTS = frozenset(range(1, 13))


def bare_literals(formula, period):
    """Number literals in a money formula that are not allowed: every literal except, with a period set, a whole
    number 1 to 12 (months) or 100 used as a multiplier or divisor. A rate or amount typed in (emi(x, 8.0, n),
    x - 3599) is never allowed: it must be an id. The same rule as dossier_calc."""
    import ast
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError:
        return []
    scaling = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Div)):
            for side in (node.left, node.right):
                if isinstance(side, ast.Constant):
                    scaling.add(id(side))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            ok = period and id(node) in scaling and (node.value in COUNTS or node.value == 100)
            if not ok:
                out.append(node.value)
    return out


def _bare_numbers(formula, period):
    return bare_literals(formula, period)


PERIOD_YEAR = re.compile(r"(?i)\b(per[_ ]year|yearly|annual|a year|/year)\b")
PERIOD_MONTH = re.compile(r"(?i)\b(per[_ ]month|monthly|a month|/month|emi|instal+ment)\b")
TIMES_12 = re.compile(r"(?i)(\*\s*12\b|x\s*12\b|times\s*12\b|×\s*12\b)")
WINDOW_TOTAL = re.compile(r"(?i)\b(total|over the (?:year|window|period)|in the last \d+ months)\b")
TAIL = re.compile(r"(?:\.\.|XX|xx)(\w{4})\b")


def c17_money_period(ctx, f, cache):
    """Check 17: a monthly EMI, fee or interest times 12 is not a yearly saving; a window total is not a monthly figure."""
    money = f.get("money_at_stake") or {}
    period = str(money.get("period") or f.get("money_period") or "")
    formula = str(f.get("money_formula") or money.get("formula") or "")
    blob = f"{f.get('title') or ''} {period} " + " ".join(c.get("text") or "" for c in f.get("claims") or [])
    if TIMES_12.search(formula) or TIMES_12.search(blob):
        if PERIOD_YEAR.search(blob) or period in ("per_year", "yearly", "annual"):
            if PERIOD_MONTH.search(blob) or PERIOD_MONTH.search(formula) or "emi" in formula.lower():
                return [P(17, "an EMI, a fee or one month's interest times 12 is not a yearly saving: price the yearly figure from yearly facts, or keep the monthly period")]
    if (period in ("per_month", "monthly") or PERIOD_MONTH.search(blob)) and WINDOW_TOTAL.search(blob) and PERIOD_YEAR.search(blob):
        return [P(17, "a total over a window is not a monthly figure: set the period to the window the facts cover")]
    return []


def c18_account_attribution(ctx, f, cache):
    """Check 18: the account named in the claim must match the account on each cited fact."""
    blob = f"{f.get('title') or ''} {f.get('subject') or ''} " + " ".join(c.get("text") or "" for c in f.get("claims") or [])
    named = {m.group(1).lower() for m in TAIL.finditer(blob)}
    if not named:
        return []
    facts, _ = _dossier_facts(ctx)
    bad = []
    for i in _cited_ids(f):
        row = facts.get(i)
        if not row:
            got = cache(i) if cache else {}
            item = str((got or {}).get("item") or (got or {}).get("entity") or "")
        else:
            item = str(row.get("item") or "")
        tails = {m.group(1).lower() for m in TAIL.finditer(item)}
        if tails and named.isdisjoint(tails):
            bad.append(i)
    if bad:
        return [P(18, "the account named in the claim does not match the account on cited facts: " + ", ".join(bad[:6]))]
    return []


def c16_check_first(ctx, f):
    """Check 16: a check-first question when a claim is likely, the person is unknown, or the move depends on the user."""
    likely = any((c.get("strength") or "is") == "likely" for c in f.get("claims") or [])
    unknown = f.get("person") == "unknown"
    blob = f"{f.get('title') or ''} {(f.get('action') or {}).get('text') if isinstance(f.get('action'), dict) else f.get('action') or ''}"
    depends = bool(ONLY_USER.search(blob))
    if not (likely or unknown or depends):
        return []
    qs = f.get("questions") or []
    ask = f.get("ask_first") or ""
    if qs or str(ask).strip():
        return []
    why = []
    if likely:
        why.append("a claim is likely")
    if unknown:
        why.append("the person is unknown")
    if depends:
        why.append("the move depends on something only the user knows")
    return [P(16, "add a check-first question: " + "; ".join(why))]


HANDOFF = re.compile(r"(?i)^\s*(?:\d+[.)]\s*)?(?:please\s+|first,?\s+)?(check|verify|confirm|review|look (?:at|into|for|through|up)|"
                     r"identify|estimate|calculate|work out|find out|audit|assess|evaluate|go through|determine|"
                     r"document|list|figure out|see (?:if|whether)|locate|retrieve|download|gather|collect|obtain|extract|"
                     r"find|log (?:in|into)|note down)\b")
# "contact the lender to confirm ...": asking someone for what the records already show
CONTACT_ASK = re.compile(r"(?i)^\s*(?:\d+[.)]\s*)?(contact|call|ask|email|write to|inquire|enquire|speak)\b.*"
                         r"\b(?:to|and)\s+(?:confirm|verify|check|find out|learn|identify|get the|obtain the)\b")
RATE_ASK = re.compile(r"(?i)\b(interest rates?|rate of interest|roi|apr)\b")
# What the person's own records hold: balances, transactions, charges taken, income and credits, mandates, debts,
# messages and letters received, how much is spent or kept aside.
DATA_THING = re.compile(r"(?i)\b(statements?|balances?|transactions?|e-?mails?|sms|messages?|notifications?|fees?|"
                        r"charges? (?:taken|levied|applied|posted)|income|salary|take-home|inflows?|credits? received|"
                        r"debits?|mandates?|nach|autopays?|debts?|liabilit\w*|total (?:monthly )?(?:emis?|payments|spend)|"
                        r"spend\w*|expenses|emergency|buffer|surplus|usage|unused|payers?|receipts?|recoveries|"
                        r"outstanding|idle (?:cash|money|balance|funds)|letters?|notices?|certificates?|reward points?|"
                        r"emi (?:amount|dates?)|due dates?|premium amounts?|sum (?:insured|assured))\b")
# What only the person, the lender or a document they hold can show: terms, offers, policies, plans.
EXTERNAL = re.compile(r"(?i)\b(agreement|policy (?:document|wording|terms)|insurance policy|terms|offer|plans? (?:on|in) the|"
                      r"app for (?:the )?(?:plan|offer)|schedule of charges|website|portal for (?:the )?(?:plan|offer)|"
                      r"with (?:the )?(?:lender|bank|insurer) (?:on|about|whether)|quote)\b")
RECORDS_LACK = re.compile(r"(?i)(records? (?:have|has|hold|holds|show|shows) no|records? lack|not in (?:the|your) "
                          r"(?:data|records)|data (?:has|holds|shows) no|(?:data|records) (?:can'?t|cannot|do not|does not) "
                          r"show|no record of|only you know|only the (?:holder|person) knows)")


# "keep 3-6 months of expenses" without the amount: the buffer is the person's monthly spend times
# r_emergency_fund_months, worked out with dossier_calc and written as an amount with its id.
BUFFER = re.compile(r"(?i)\b(buffer|emergency (?:fund|reserve|corpus)|\d\s*(?:-|to)\s*\d+\s*months? of (?:\w+ ){0,3}"
                    r"(?:expenses|spend\w*|costs))\b")
BUFFER_SIZED = re.compile(r"(?i)(\bcalc:|r_emergency_fund_months|\b[fdw]\d{3,4}[a-z]?\s*(?:x|×|\*|times)\s*\w|"
                          r"\b\d+\s*(?:x|×|\*|times)\s*[fdw]\d{3,4})")


def _steps(f):
    steps = [str(s) for s in f.get("steps") or [] if str(s).strip()]
    if steps:
        return steps
    action = f.get("action")
    text = action.get("text") if isinstance(action, dict) else action
    return [ln for ln in str(text or "").splitlines() if re.match(r"\s*\d+[.)]", ln)]


def _dossier_has_rates(ctx):
    """True when the dossier holds an implied or stated loan rate (derived 'implied annual rate', or a rate fact)."""
    try:
        for d in (ctx.get("dossier/derived.json") or {}).get("derived") or []:
            if str(d.get("name") or "").startswith("implied annual rate"):
                return True
        for r in (ctx.get("dossier/facts.json") or {}).get("facts") or []:
            if re.match(r"(?i)^(interest rate|roi|apr)", str(r.get("field") or "")) and r.get("number"):
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


def c19_handoff(ctx, f):
    """Check 19: a step that hands the person a check the records can answer (the latest balance, whether a card is
    used or charges a fee, a total, a buffer, whether a letter came, who sent a credit). Run it with the tools and
    write the result into the claim or step; a step may still ask the person when it says what the records lack."""
    bad = []
    rates = _dossier_has_rates(ctx)
    for n, step in enumerate(_steps(f), 1):
        asks = HANDOFF.search(step) or CONTACT_ASK.search(step)
        if asks and DATA_THING.search(step) and not EXTERNAL.search(step) and not RECORDS_LACK.search(step):
            bad.append((n, step.strip()[:90]))
        elif asks and rates and RATE_ASK.search(step) and not re.search(r"\bd\d{3}\b", step):
            bad.append((n, step.strip()[:90]))   # the dossier already holds an implied or stated rate
        elif BUFFER.search(step) and not BUFFER_SIZED.search(step) and not RECORDS_LACK.search(step):
            bad.append((n, step.strip()[:90]))
    if not bad:
        return []
    shown = "; ".join(f"step {n}: '{t}'" for n, t in bad[:3])
    return [P(19, f"{shown} hands the person a check the records can answer. Run it with the tools (t1_search for "
                  "the newest balance, charges, letters or credits; the account's timeline; dossier_calc for totals, "
                  "buffers and the amount to move), put the result and its ids in the claim or step, and make the step "
                  "the move itself (which account, how much, by when). If the records cannot show it, say so in the "
                  "step ('the records have no ...') or put it in ask_first")]


NOTHING_TO_DO = re.compile(r"(?i)\b(no (?:further )?action (?:is )?(?:required|needed)|nothing (?:to do|needs to be done)|"
                           r"no discrepancy|no (?:issue|problem)s? (?:found|evident|visible)|is (?:active and )?current and|"
                           r"continue (?:as is|paying as usual)|no change (?:is )?needed)\b")


def c20_nothing_to_do(ctx, f):
    """Check 20: a 'finding' that says there is nothing to act on is the card's 'no', not an insight."""
    action = f.get("action")
    text = action.get("text") if isinstance(action, dict) else action
    blob = " ".join([str(f.get("title") or ""), str(text or "")] + [str(c.get("text") or "") for c in f.get("claims") or []])
    if NOTHING_TO_DO.search(blob):
        return [P(20, "this says there is nothing to act on: that is the card's answer no. Answer no, with the fact "
                      "that meets the kill condition in why_no, instead of a finding")]
    return []


# ---- check 21: a cash-flow direction read the wrong way
FLOW_VALUE = re.compile(r"(?i)\bin\s+([\d,]+(?:\.\d+)?)\s*;\s*out\s+([\d,]+(?:\.\d+)?)")
SPEND_WORDS = re.compile(r"(?i)\b(spend\w*|spent|outflows?|expens\w+|costs?|paid out|money out|budget|baseline)\b")
NUM_IN_TEXT = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _texts(f):
    out = [str(f.get("title") or "")] + [str(c.get("text") or "") for c in f.get("claims") or []]
    out += _steps(f)
    action = f.get("action")
    out.append(str(action.get("text") if isinstance(action, dict) else action or ""))
    return [t for t in out if t.strip()]


def _nums(text):
    vals = set()
    for m in NUM_IN_TEXT.findall(text):
        try:
            vals.add(float(m.replace(",", "")))
        except ValueError:
            pass
    return vals


def c21_direction(ctx, f, cache):
    """Check 21: a month's 'in A ; out B' line read the wrong way: A (money coming in) used as spending, or B as income."""
    facts, _ = _dossier_facts(ctx)
    flows = []
    for i in _cited_ids(f):
        r = facts.get(i)
        m = FLOW_VALUE.search(str((r or {}).get("value") or ""))
        if m:
            try:
                flows.append((i, float(m.group(1).replace(",", "")), float(m.group(2).replace(",", ""))))
            except ValueError:
                pass
    if not flows:
        return []
    for text in _texts(f):
        nums = _nums(text)
        for fid, inn, out in flows:
            if inn != out and inn in nums and out not in nums and SPEND_WORDS.search(text) \
                    and not re.search(r"(?i)\b(income|inflows?|credits?|received|deposits?|salary|money in|came in|coming in)\b", text):
                return [P(21, f"'{text.strip()[:80]}' uses {inn:g} from {fid} as spending, but in {fid} {inn:g} is the "
                              f"money that came in; the money that went out is {out:g}. Read the 'in' and 'out' parts "
                              "of the line the right way round")]
            if inn != out and out in nums and inn not in nums and re.search(r"(?i)\b(income|salary|earn\w*|inflows?)\b", text) \
                    and not SPEND_WORDS.search(text):
                return [P(21, f"'{text.strip()[:80]}' uses {out:g} from {fid} as income, but in {fid} {out:g} is the "
                              f"money that went out; the money that came in is {inn:g}")]
    return []


# ---- check 22: money that is only the gap between two stocks
STOCK_LABEL = re.compile(r"(?i)\b(outstanding|balance|principal|sanction\w*|limit|loan amount|overdue|amount due|total due|"
                         r"liabilit\w*|exposure)\b")


def c22_owed_money(ctx, f, cache):
    """Check 22: money worked out only by adding or subtracting balances, limits or sanctioned amounts is an amount owed,
    not something saved, recovered or avoided."""
    money = f.get("money_at_stake") or {}
    formula = str(f.get("money_formula") or money.get("formula") or "")
    if not formula or re.search(r"[*/]|\(|calc:|emi|interest_total|min|max", formula):
        return []
    ids = FORMULA_IDS.findall(formula)
    if len(ids) < 2 or any(i.startswith("r_") for i in ids):
        return []
    facts, _ = _dossier_facts(ctx)
    labels = []
    for i in ids:
        r = facts.get(i) or (cache(i).get("record") or {})
        labels.append(f"{r.get('field') or ''} {r.get('item') or ''} {r.get('name') or ''}")
    if all(STOCK_LABEL.search(l) for l in labels):
        return [P(22, f"money '{formula[:60]}' is only a difference or sum of balances, limits or sanctioned amounts: that "
                      "is an amount owed, not a saving or a cost avoided. Price what it costs (rate x amount x period, "
                      "a fee x count) or what the move saves, or drop the money")]
    return []


# ---- check 23: a deadline that has already passed, said as if it were ahead
ISO_ANY = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
DEADLINE_WORD = re.compile(r"(?i)\b(due|renew\w*|by|before|until|deadline|expires?|last date|file by|pay by)\b")
LAPSED_WORD = re.compile(r"(?i)\b(lapsed|expired|overdue|missed|was due|were due|past due|already|renewed|has passed|"
                         r"ago|was paid|were paid|as of|on or before)\b")


def c23_past_deadline(ctx, f):
    """Check 23: a due, renewal or by-date earlier than the data cut-off, written as still ahead."""
    cut = str(ctx.run.data_cutoff or "")[:10]
    if not cut:
        return []
    for text in _texts(f):
        if not DEADLINE_WORD.search(text) or LAPSED_WORD.search(text):
            continue
        for m in ISO_ANY.finditer(text):
            if m.group(1) < cut:
                return [P(23, f"'{text.strip()[:80]}' gives {m.group(1)} as a date still ahead, but the data runs to {cut}. "
                              "Say it lapsed or was missed and what to do now, or find the newer renewal or payment with "
                              "t1_search and use that date")]
    return []
