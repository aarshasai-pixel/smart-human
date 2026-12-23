"""The exact checks of T6 (§6). Each returns problems in plain words the model can act on (§9), tagged with its check
number for the trace (P11). Judgment checks are not here (K3): cause words -> auditor, URLs and app paths -> Tier 0,
current-state contradictions -> safety and consistency."""
import re
from datetime import date

from smart_human.agent.core import numbers
from smart_human.agent.model.ids import RAW_PREFIXES, prefix
from smart_human.agent.model.objects import CLAIM_TYPES, DEPTHS, PERSONS, STRENGTHS

DATA_PREFIXES = set(RAW_PREFIXES) | {"fact", "page", "txn", "chk", "user"}
KINDS = ("act", "fix", "save", "check", "question")
OPPORTUNITY_KINDS = ("avoid", "recover", "switch", "use_existing", "claim", "entitlement", "protect")
DERIVED_PREFIXES = {"calc", "count"}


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
        t = c.get("type")
        if t == "data" and not kinds & DATA_PREFIXES:
            out.append(P(2, f"claim {i}: a data claim needs raw evidence, a fact:, page:, txn: or chk: ID"))
        if t == "knowledge" and "ref" not in kinds:
            out.append(P(2, f"claim {i}: a knowledge claim needs a reference sentence (ref:...#sN from t4_lookup)"))
        if t == "derived" and not kinds & DERIVED_PREFIXES:
            out.append(P(2, f"claim {i}: a derived claim needs a calc: or count: ID (A1: numbers only from code)"))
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
