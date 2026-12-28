"""Build the dossier artifacts for a cards run. Deterministic: the same markdown gives byte-identical files."""
import json
import os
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


def write_run(ctx, today=None):
    """Write dossier/* into the run. No-op when there is no profile page."""
    md = ctx.source.profile_md() if hasattr(ctx.source, "profile_md") else None
    if not md:
        ctx.trace.event(tool="dossier", note="no profile page: dossier not built")
        return None
    today = today or (ctx.run.data_cutoff or date.today().isoformat())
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
    return meta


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
