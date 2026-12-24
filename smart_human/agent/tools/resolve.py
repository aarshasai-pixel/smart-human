"""Open any cited ID and return what it holds: used by T3 (cited inputs), T6 (IDs exist, numbers traced) and Tier 0.

resolve(ctx, any_id) -> {kind, id, exists, text, value, record} or {exists: False, reason}
  sms/email/doc/bureau/app  the masked item (T1 get) and its structured record
  txn                       the ledger row
  fact                      the profile value (T2)
  page                      one line of the rendered profile page: page:<section key>#L<n>
  calc, count               this run's stored calculator result / count record
  ref                       a T4 lookup or one of its sentences (ref:<id>#s<n>)
  howto                     a T5 entry
  chk                       a checker finding (step 4) stored in the run
  user                      a user answer from memory
  find                      a finding of this run
  f#### / d### / r_* / w###  dossier fact, derived number, public reference, web lookup (cards runs)
"""
import re

from smart_human.agent.model.ids import RAW_PREFIXES, prefix

DOSSIER_ID = re.compile(r"^(f\d{4}[a-z]?|d\d{3}|w\d{3}|r_[a-z0-9_]+)$")


def dossier_kind(any_id):
    m = DOSSIER_ID.match(str(any_id or ""))
    if not m:
        return ""
    s = m.group(1)
    if s.startswith("f"):
        return "dossier_fact"
    if s.startswith("d"):
        return "dossier_derived"
    if s.startswith("w"):
        return "dossier_web"
    return "dossier_ref"


def resolve(ctx, any_id):
    p = prefix(any_id)
    no = lambda why: dict(id=any_id, kind=p, exists=False, reason=why)
    try:
        kind = dossier_kind(any_id)
        if kind:
            return _resolve_dossier(ctx, any_id, kind, no)
        if p in RAW_PREFIXES:
            if ctx.t1 is None:
                return no("raw index not built")
            items, missing = ctx.t1.get([any_id])
            if missing:
                return no("no such item for this user and cut-off")
            it = items[0]
            return dict(id=any_id, kind=p, exists=True, text=(it.get("subject") or "") + " " + it["text"], value=it["amounts"],
                        record=ctx.t1.record(any_id), item=it)
        if p == "txn":
            row = next((r for r in ctx.source.ledger() if r["id"] == any_id), None)
            if not row or (ctx.run.data_cutoff and row["date"] > ctx.run.data_cutoff):
                return no("no such ledger row")
            return dict(id=any_id, kind=p, exists=True, text="", value=row["amount"], record=row)
        if p == "fact":
            if ctx.t2 is None:
                return no("no profile")
            f = ctx.t2.fact(any_id)
            return dict(id=any_id, kind=p, exists=True, text="", value=f["value"], record=f)
        if p == "page":
            from smart_human.agent.tools.t2_profile import page_line
            body = any_id.split(":", 1)[1]
            key, _, ln = body.partition("#L")
            line = page_line(ctx, key, int(ln)) if ln.isdigit() else None
            if line is None:
                return no("no such profile page line: open the section with t2_profile_page and cite page:<key>#L<n>")
            return dict(id=any_id, kind=p, exists=True, text=line, value=None, record=dict(section=key, line=int(ln), text=line))
        if p in ("calc", "count"):
            run_part, _, n = any_id.split(":", 1)[1].rpartition("/")
            if run_part != ctx.run.run_id:
                return no(f"{p} IDs are only valid within their run")
            rec = ctx.get(f"{'calc' if p == 'calc' else 'counts'}/{n}.json")
            return dict(id=any_id, kind=p, exists=bool(rec), text="", value=rec, record=rec) if rec else no("not found")
        if p == "ref":
            from smart_human.agent.tools.t4_reference import get_ref_record
            rec = get_ref_record(ctx, any_id)
            if not rec:
                return no("no such reference")
            return dict(id=any_id, kind=p, exists=True, text=rec.get("text", "") + " " + " ".join(
                c.get("cited_text") or "" for c in rec.get("citations", [])), value=None, record=rec)
        if p == "howto":
            from smart_human.agent.tools.t5_howto import library
            e = library(ctx).get(any_id)
            return dict(id=any_id, kind=p, exists=True, text="", value=None, record=e) if e else no("no such how-to")
        if p == "chk":
            rec = next((c for c in ctx.get("checker_findings.json", []) or [] if c.get("id") == any_id), None)
            return dict(id=any_id, kind=p, exists=True, text="", value=rec, record=rec) if rec else no("no such checker finding")
        if p == "user":
            rec = next((a for a in ctx.memory.read("answers") if a.get("id") == any_id), None)
            return dict(id=any_id, kind=p, exists=True, text=rec.get("text", ""), value=None, record=rec) if rec else no("no such answer")
        if p == "find":
            rec = next((f for f in ctx.rows("findings.jsonl") if f.get("finding_id") == any_id), None)
            return dict(id=any_id, kind=p, exists=True, text="", value=rec, record=rec) if rec else no("no such finding")
    except (KeyError, ValueError, IndexError, TypeError) as e:
        return no(f"bad id: {e}")
    return no(f"unknown ID prefix {p!r}")


def _resolve_dossier(ctx, any_id, kind, no):
    if kind == "dossier_fact":
        rec = ctx.get("dossier/facts.json") or {}
        row = next((r for r in rec.get("facts") or [] if r.get("fid") == any_id), None)
        if not row:
            from smart_human.agent.dossier.prepare import load_run
            d = load_run(ctx)
            row = d["facts"].get(any_id) if d else None
        if not row:
            return no("no such dossier fact")
        return dict(id=any_id, kind=kind, exists=True, text=f"{row.get('item')} {row.get('field')} {row.get('value')}",
                    value=row.get("number") if row.get("number") is not None else row.get("value"), record=row)
    if kind == "dossier_derived":
        rec = ctx.get("dossier/derived.json") or {}
        row = next((r for r in rec.get("derived") or [] if r.get("did") == any_id), None)
        if not row:
            return no("no such derived number")
        if not row.get("formula") or not row.get("sources"):
            return no("a d### id must carry its formula and input ids")
        return dict(id=any_id, kind=kind, exists=True, text=f"{row.get('name')} = {row.get('formula')}",
                    value=row.get("value"), record=row)
    if kind == "dossier_ref":
        try:
            ref = ctx.assets.json("reference.json")
        except Exception:
            ref = {}
        row = (ref.get("values") or {}).get(any_id)
        if not row:
            return no("no such public reference value")
        rec = dict(row, illustrative=True, id=any_id)
        return dict(id=any_id, kind=kind, exists=True, text=f"{row.get('label')} {row.get('value')} {row.get('unit')}",
                    value=row.get("value"), record=rec)
    rec = next((r for r in (ctx.get("dossier/web.json") or {}).get("values") or [] if r.get("id") == any_id), None)
    if not rec:
        rec = (ctx.get("dossier/web.json") or {}).get(any_id) if isinstance(ctx.get("dossier/web.json"), dict) else None
    if not rec:
        return no("no such web lookup value")
    return dict(id=any_id, kind=kind, exists=True, text=str(rec.get("text") or rec.get("value") or ""),
                value=rec.get("value"), record=rec)
