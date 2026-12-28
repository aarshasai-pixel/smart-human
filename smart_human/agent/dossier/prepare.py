"""Build the dossier artifacts for a cards run. Deterministic: the same markdown gives byte-identical files."""
import json
import os
import re
from collections import Counter
from datetime import date

from smart_human.agent.dossier.dossier import build, tokens_estimate
from smart_human.agent.dossier.md_facts import load_md, load_md_text
from smart_human.agent.dossier.metrics import compute as compute_derived
from smart_human.agent.dossier.state import State
from smart_human.agent.dossier.v1_context import checks_block, overlay_reference, v1_checks


def investigator_mode(ctx):
    extra = (ctx.cfg.extra or {}).get("investigator_mode")
    if extra:
        return extra
    try:
        from smart_human.config import settings
        return getattr(settings(), "agent_investigator_mode", "") or "sessions"
    except Exception:
        return "sessions"


def _reference(assets):
    ref = assets.json("reference.json")
    path = assets.path("reference_web.json")
    if path:
        ref, _ = overlay_reference(ref, path)
    return ref


def _dump(obj):
    return json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=True, default=str) + "\n"


def counts(facts, derived=None):
    by_section = Counter(r["section"] for r in facts.rows)
    with_ref = sum(1 for r in facts.rows if r.get("ref"))
    return dict(facts=len(facts.rows), sections=dict(sorted(by_section.items())),
                with_page_ref=with_ref, derived=len(derived.rows) if derived is not None else 0,
                report_date=facts.report_date.isoformat())


def build_from_markdown(text, assets, today=None, md_path=None):
    """Return (facts, derived, state, dossier_text, meta)."""
    today = today or date.today().isoformat()
    if md_path:
        facts = load_md(md_path)
    else:
        facts = load_md_text(text)
    derived = compute_derived(facts)
    state = State(facts, derived)
    reference = _reference(assets)
    v1, v1_err = [], None
    if md_path:
        v1, v1_err = v1_checks(md_path, today, facts)
    extra = [checks_block(v1)] if v1 or md_path else []
    dossier = build(facts, derived, reference, today=today, state=state, extra_blocks=extra)
    meta = dict(counts(facts, derived), tokens=tokens_estimate(dossier), v1_error=v1_err, v1_checks=len(v1),
                today=today)
    return facts, derived, state, dossier, meta, v1


TERM_NUM = re.compile(r"[\d,]+(?:\.\d+)?")


def _term_number(text, monthly=False):
    """A bureau cell as a number: '22,031/Monthly' -> 22031; 'no data' or 0 -> None. With monthly=True a cell that
    names another frequency is dropped."""
    t = str(text or "").strip()
    if monthly and "/" in t and not t.lower().endswith("/monthly"):
        return None
    m = TERM_NUM.search(t)
    try:
        n = float(m.group(0).replace(",", "")) if m else None
    except ValueError:
        return None
    return n if n else None


def bureau_terms_md(ctx, md):
    """The profile page prints a loan's EMI, tenure or rate as 'blank' when the bureau file holds them. For every open
    non-card loan whose row lacks one, return extra table rows (appended after the page, so no fact id moves) that
    state it from the bureau record of the same account (last four digits, and the lender's first word when two
    accounts share the digits). The ordinary build then works out the implied rate from them. Any profile with a bureau
    file; nothing here names a user or lender."""
    from smart_human.agent.dossier.metrics import CARD, _pick
    try:
        bureau = ctx.source.bureau() if hasattr(ctx.source, "bureau") else {}
    except Exception:  # noqa: BLE001  the dossier stands without the extra terms
        return ""
    accounts = [a for a in (bureau or {}).get("accounts") or [] if str(a.get("status") or "").lower() != "closed"]
    if not accounts:
        return ""
    facts = load_md_text(md)
    rows = []
    for (section, item), frows in facts.entities.items():
        if section != "loans_and_cards" or CARD.search(item):
            continue
        tail = TAIL.search(item)
        if not tail:
            continue
        hits = [a for a in accounts if str(a.get("last4") or "") == tail.group(1)]
        if len(hits) > 1:
            first = (item.split() or [""])[0].lower()
            hits = [a for a in hits if str(a.get("lender") or "").lower().startswith(first)] or hits[:1]
        if len(hits) != 1:
            continue
        a = hits[0]
        asof = str(a.get("date_reported") or "")[:10] or next((r["as_of"] for r in frows if r.get("as_of")), "")
        for key, field, cell, monthly, unit in (("emi", "emi (bureau file)", a.get("emi"), True, "INR"),
                                                ("tenure", "tenure (bureau)", a.get("tenure"), False, "months"),
                                                ("rate", "interest rate (bureau)", a.get("interest_rate"), False, "%")):
            n = _term_number(cell, monthly)
            if n and not _pick(frows, key):
                rows.append(f"| | {item} | {field} | {n:g} | {unit} | {asof} | bureau file | proven | "
                            f"the page prints this as blank; the bureau record of ..{tail.group(1)} states it |")
    if not rows:
        return ""
    head = ["## 5c. Loan terms from the bureau file", "",
            "| fact | item | field | value | unit | as of (period) | source | trust | note |",
            "|---|---|---|---|---|---|---|---|---|"]
    return "\n".join(head + rows) + "\n"


def write_run(ctx, today=None):
    """Write dossier/* into the run. No-op when there is no profile page."""
    md = ctx.source.profile_md() if hasattr(ctx.source, "profile_md") else None
    if not md:
        ctx.trace.event(tool="dossier", note="no profile page: dossier not built")
        return None
    today = today or (ctx.run.data_cutoff or date.today().isoformat())
    terms = bureau_terms_md(ctx, md)
    if terms:
        md = md.rstrip("\n") + "\n\n" + terms
    # line ids are line numbers of the page, so parse the page text through a temp path that load_md can also
    # hand to v1 checks
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".md")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(md)
        facts, derived, state, dossier, meta, v1 = build_from_markdown(md, ctx.assets, today=today, md_path=path)
    finally:
        os.unlink(path)
    ctx.put("dossier/facts.json", {"report_date": facts.report_date.isoformat(), "facts": facts.rows})
    ctx.put("dossier/derived.json", {"derived": derived.rows})
    ctx.put("dossier/state.json", {"block": state.block(today=date.fromisoformat(today[:10])),
                                   "data_end": state.data_end.isoformat() if state.data_end else "",
                                   "accounts": len(state.accounts)})
    ctx.runs.put_text(ctx.key("dossier/dossier.md"), dossier)
    ctx.put("dossier/v1_checks.json", {"checks": v1, "error": meta.get("v1_error")})
    ctx.put("dossier/meta.json", meta)
    ctx.state["_dossier"] = dict(facts=facts, derived=derived, state=state, text=dossier, v1=v1)
    ctx.trace.event(tool="dossier", facts=meta["facts"], derived=meta["derived"], tokens=meta["tokens"])
    added = add_latest_balances(ctx)
    if added:
        meta["latest_balances"] = added
        ctx.put("dossier/meta.json", meta)
    return meta


TAIL = re.compile(r"(?:\.\.|XX|xx|x{2,}|\*{2,})(\d{4})\b")
BAL_TEXT = re.compile(r"(?i)\b(?:avl\.?|avail(?:able)?|a/?c|clear(?:ed)?|total|closing)?\s*bal(?:ance)?\.?\s*(?:is|:|-)?\s*"
                      r"(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d{1,2})?)")
IN_WINDOW = re.compile(r"(?i)^last stated (?:available )?balance")


def add_latest_balances(ctx):
    """The profile states a bank balance at the end of its window; messages after that date often state a newer one.
    For every account with a 'last stated balance' fact, add the newest balance a message states after that date
    (same account by its last four digits) as a fact of the same field, so readers and check 14 see the newer value.
    Any profile: needs only the raw index and the account's last four digits."""
    t1 = getattr(ctx, "t1", None)
    rec = ctx.get("dossier/facts.json") or {}
    rows = list(rec.get("facts") or [])
    if t1 is None or not rows:
        return 0
    nums = [int(r["fid"][1:5]) for r in rows if re.match(r"^f\d{4}", str(r.get("fid") or ""))]
    nxt = (max(nums) if nums else 0) + 1
    added = []
    for r in rows:
        if r.get("section") != "accounts_and_balances" or not IN_WINDOW.match(str(r.get("field") or "")):
            continue
        tail = TAIL.search(str(r.get("item") or ""))
        as_of = str(r.get("as_of") or "")[:10]
        if not tail or not as_of:
            continue
        try:
            hits = t1.rows(dict(sources=["sms"], date_from=as_of, text_any=[tail.group(1)]))
        except Exception:  # noqa: BLE001  the dossier stands without the newer balance
            continue
        best = None
        for h in hits:
            day = str(h["event_date"] or "")[:10]
            if day <= as_of or tail.group(1) not in str(h["text"] or ""):
                continue
            m = BAL_TEXT.search(str(h["text"] or ""))
            if not m:
                continue
            try:
                val = float(m.group(1).replace(",", ""))
            except ValueError:
                continue
            if best is None or day >= best[0]:
                best = (day, val, h["id"])
        if not best:
            continue
        fid = f"f{nxt:04d}"
        nxt += 1
        added.append(dict(fid=fid, section=r.get("section"), part=r.get("part") or "", item=r.get("item"),
                          field="last stated balance (newest message)", value=f"{best[1]:.2f}", number=best[1],
                          unit=r.get("unit") or "INR", as_of=best[0], period="", trust="message",
                          note=f"newer than {r['fid']} ({as_of}); read from {best[2]}", source="sms", ref=best[2],
                          owner_unknown=bool(r.get("owner_unknown"))))
    if not added:
        return 0
    ctx.put("dossier/facts.json", dict(rec, facts=rows + added))
    lines = ["", "## Newer balances (from messages after the profile window)"]
    lines += [f"- {a['fid']} {a['item']} | {a['field']} = {a['value']} @{a['as_of']} ({a['note']})" for a in added]
    key = ctx.key("dossier/dossier.md")
    text = ctx.runs.get_text(key) if ctx.runs.exists(key) else ""
    ctx.runs.put_text(key, text.rstrip() + "\n" + "\n".join(lines) + "\n")
    ctx.state.pop("_dossier", None)
    ctx.trace.event(tool="dossier", latest_balances=len(added))
    return len(added)


def add_newer_facts(ctx):
    """Add raw items dated after the profile as-of as facts in section 'Newer than the profile'."""
    rec = ctx.get("dossier/facts.json") or {}
    rows = list(rec.get("facts") or [])
    as_of = rec.get("report_date") or ctx.run.data_cutoff or ""
    if not as_of or not getattr(ctx, "index", None):
        ctx.put("dossier/newer.json", {"accounts": [], "facts": 0})
        return
    newer, accounts = [], []
    n = 0
    try:
        hits = ctx.call("t1_search", dict(date_from=as_of, sources=["bureau", "email", "doc", "sms"], limit=50))
    except Exception:
        hits = {}
    for it in (hits.get("items") or []) if isinstance(hits, dict) else []:
        day = it.get("event_date") or ""
        if not day or day <= as_of:
            continue
        n += 1
        fid = f"n{n:03d}"
        item = it.get("entity") or it.get("counterparty") or it.get("id")
        newer.append(dict(fid=fid, section="newer_than_profile", part="", item=item, field="newer record",
                          value=(it.get("text") or "")[:200], number=None, unit="", as_of=day, period="",
                          trust="", note="", source=it.get("source") or "", ref=it.get("id") or "",
                          owner_unknown=False))
        if item and item not in accounts:
            accounts.append(item)
    if newer:
        ctx.put("dossier/facts.json", dict(rec, facts=rows + newer))
        ctx.state.pop("_dossier", None)
    ctx.put("dossier/newer.json", {"accounts": accounts, "facts": len(newer)})


def load_run(ctx):
    """Reload dossier objects from the run files (or rebuild)."""
    cached = ctx.state.get("_dossier")
    if cached:
        return cached
    rec = ctx.get("dossier/facts.json")
    if not rec:
        write_run(ctx)
        return ctx.state.get("_dossier")
    from smart_human.agent.dossier.facts import Facts
    from smart_human.agent.dossier.metrics import Derived
    facts = Facts(rec.get("facts") or [])
    facts.report_date = facts.report_date
    der = Derived()
    for row in (ctx.get("dossier/derived.json") or {}).get("derived") or []:
        der.rows.append(row)
        der.by_id[row["did"]] = row
    state = State(facts, der)
    text = ""
    key = ctx.key("dossier/dossier.md")
    if ctx.runs.exists(key):
        text = ctx.runs.get_text(key)
    v1 = (ctx.get("dossier/v1_checks.json") or {}).get("checks") or []
    ctx.state["_dossier"] = dict(facts=facts, derived=der, state=state, text=text, v1=v1)
    return ctx.state["_dossier"]
