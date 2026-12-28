"""Step 1 · Run prep (docs/agent-v1/W2_01_run_prep.md). Code only; no LLM.

1. load the adapter's items; report the copies N3 already removed (§3.1: copies are folded upstream, so prep reports them)
2. mask and build the T1 index over items up to the cut-off
3. missing_sources[]: each source, locked or unreadable PDFs (by file hash and sender), no profile, no bureau report
4. the run clock: data_cutoff = newest item date across all sources, capped at started_at; send_date; freshness + stale flags
5. CurrentState: account status, loans (closed recently / about to close), life changes, already said, user answers,
   data warnings; at most 40 lines, each with source and as-of (rules: assets/current_state_rules.json)
6. prep report (trace + prep_report.json); profile snapshot for the next run's T2 changes

Only a hard failure stops the run (raw data unreadable); everything else is a flag (§6).
"""
import re
from datetime import date, datetime, timedelta

from smart_human.agent.core.errors import HardFail
from smart_human.agent.model.objects import CurrentState, StateLine
from smart_human.agent.tools.t1_raw.index import open_index

SOURCE_NAMES = dict(sms="SMS", email="email", bureau="bureau report", app="app records", doc="documents")


def _d(s):
    return date.fromisoformat(str(s)[:10])


def _days(a, b):
    return (_d(b) - _d(a)).days


def _fmt(s):
    return _d(s).strftime("%-d %b %Y")


def clock(items, started_at, override=None):
    """data_cutoff: newest item date across all sources, capped at started_at (W2-01 §3.3)."""
    if override:
        return str(override)[:10]
    cap = str(started_at)[:10]
    dates = [it["event_date"][:10] for it in items if it.get("event_date") and it["event_date"][:10] <= cap]
    return max(dates) if dates else cap


def send_date(started_at, rules):
    s = rules.get("send", {})
    t = datetime.fromisoformat(str(started_at).replace("Z", "+00:00")) + timedelta(hours=s.get("expected_run_hours", 2))
    d = t.date()
    return (d if t.hour < s.get("hour", 10) else d + timedelta(days=1)).isoformat()


def freshness(items, cutoff, rules):
    newest = {}
    for it in items:
        d = (it.get("event_date") or "")[:10]
        if d and d <= cutoff and d > newest.get(it["source"], ""):
            newest[it["source"]] = d
    out = []
    for src in rules["sources"]:
        if src not in newest:
            continue
        age = _days(newest[src], cutoff)
        lim = rules["stale_days"].get(src)
        out.append(dict(source=src, newest=newest[src], age_days=age, stale=bool(lim is not None and age > lim), stale_after_days=lim))
    return out


def missing_sources(ctx, items, has_profile, bureau, has_page=False):
    out = []
    present = {it["source"] for it in items}
    for src in ("sms", "email", "app", "doc"):
        if src not in present:
            out.append(dict(source=src, reason="no data", text=f"{SOURCE_NAMES[src]}: no data"))
    if not bureau or "bureau" not in present:
        out.append(dict(source="bureau", reason="no bureau report", text="no bureau report: no credit-report claims possible this run"))
    by_id = {it["id"]: it for it in items}
    seen = set()
    for it in items:
        if it["source"] != "doc":
            continue
        h = (it.get("doc") or {}).get("sha1") or it["id"]
        bad = "locked PDF" if it.get("locked") else ("unreadable PDF" if it.get("text_quality") == "garbled" else None)
        if not bad or h in seen:
            continue
        seen.add(h)
        em = by_id.get(it.get("email_item") or "")
        sender = (em or {}).get("sender") or it.get("entity") or "unknown sender"
        out.append(dict(source="doc", reason=bad, file_hash=h, sender=sender, item_id=it["id"],
                        text=f"{bad}: file {h} from {sender}"))
    if not has_profile and has_page:
        out.append(dict(source="profile", reason="page only",
                        text="profile page only: no structured profile, so t2_outline, t2_section and t2_fact are not available"))
    elif not has_profile:
        out.append(dict(source="profile", reason="no profile", text="no profile: the run works on raw data only"))
    return out


# ---------------------------------------------------------------- CurrentState


def _words_rx(words):
    return re.compile(r"(?<!\w)(" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")(?!\w)", re.I)


def account_status_lines(items, rules, cutoff):
    r = rules["account_status"]
    lines, seen = [], set()
    for status, words in r["words"].items():
        rx = _words_rx(words)
        for it in sorted(items, key=lambda x: x.get("event_date") or "", reverse=True):
            if it["source"] not in ("sms", "email") or it.get("sender_type") not in r["sender_types"]:
                continue
            if it.get("msg_class") in ("offer", "marketing") or (it.get("event_date") or "") > cutoff:
                continue
            if rx.search(it.get("text") or ""):
                k = (status, it.get("entity") or it.get("sender"))
                if k in seen:
                    continue
                seen.add(k)
                lines.append(StateLine(text=f"{it.get('entity') or it.get('sender')} account: {status} (message of {it['event_date']})",
                                       source=it["id"], as_of=it["event_date"], section="account status"))
    return lines


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def loan_lines(items, bureau, rules, cutoff):
    lines = []
    b_items = {it["id"]: it for it in items if it["source"] == "bureau"}
    by_last4 = {}
    for iid, it in b_items.items():
        rec = it.get("record") or {}
        if rec.get("last4"):
            by_last4[str(rec["last4"])] = (iid, rec)
    # closed recently: bureau closed date within N days, or a no-dues / closure document
    nd = _words_rx(rules["no_dues_words"])
    for iid, rec in by_last4.values():
        closed = str(rec.get("closed") or "")
        if re.match(r"\d{4}-\d{2}-\d{2}", closed) and 0 <= _days(closed, cutoff) <= rules["closed_recently_days"]:
            lines.append(StateLine(text=f"{rec.get('lender')} {rec.get('type')} …{rec.get('last4')} closed on {closed} (credit report)",
                                   source=iid, as_of=b_items[iid]["event_date"], section="loans: closed recently"))
    docs_seen = set()
    for it in items:
        if it["source"] != "doc" or it.get("locked") or not it.get("event_date") or it["event_date"] > cutoff:
            continue
        h = (it.get("doc") or {}).get("sha1") or it["id"]
        if h in docs_seen:
            continue
        sub = (it.get("doc") or {}).get("subtype") or ""
        if (nd.search(it.get("text") or "") or nd.search(sub)) and _days(it["event_date"], cutoff) <= rules["closed_recently_days"]:
            m = re.search(r"(?:ending|a/c|account|loan)[^0-9]{0,20}(?:x+|…|\*+)?(\d{4})\b", it.get("text") or "", re.I)
            l4 = m.group(1) if m else ""
            docs_seen.add(h)
            lines.append(StateLine(text=f"{it.get('entity') or 'a lender'} loan{(' …' + l4) if l4 else ''}: no-dues / closure letter "
                                        f"(document of {it['event_date']})", source=it["id"], as_of=it["event_date"], section="loans: closed recently"))
    # about to close: <= N EMIs left (outstanding <= N x EMI), active non-card tradelines
    for iid, rec in by_last4.values():
        out, emi = _num(rec.get("outstanding")), _num(rec.get("emi"))
        if str(rec.get("status", "")).lower() != "active" or "card" in str(rec.get("type", "")).lower():
            continue
        if out and emi and 0 < out <= rules["emis_left_max"] * emi:
            n = int(-(-out // emi))
            lines.append(StateLine(text=f"{rec.get('lender')} {rec.get('type')} …{rec.get('last4')}: about {n} EMI{'s' if n > 1 else ''} left "
                                        f"(outstanding {out:g}, EMI {emi:g}, credit report)", source=iid, as_of=b_items[iid]["event_date"],
                                   section="loans: about to close"))
    return lines


def life_change_lines(ledger, rules, cutoff):
    r = rules["salary"]
    sal = [x for x in ledger if x.get("payee_type") in r["payee_types"] and x.get("direction") == "credit" and x["date"] <= cutoff]
    lines = []
    if len(sal) >= r["min_credits"]:
        last = sal[-1]
        if _days(last["date"], cutoff) > r["gap_days"]:
            lines.append(StateLine(text=f"salary stopped: last salary credit on {last['date']} ({_days(last['date'], cutoff)} days before the cut-off)",
                                   source=last["id"], as_of=cutoff, section="life changes"))
        recent = [x for x in sal if _days(x["date"], cutoff) <= r["new_source_days"]]
        older = {x.get("counterparty") for x in sal if x not in recent and x.get("counterparty")}
        new = [x for x in recent if x.get("counterparty") and x["counterparty"] not in older]
        if older and new:
            lines.append(StateLine(text=f"new salary source from {new[0]['date']} ({new[0]['counterparty']})", source=new[0]["id"],
                                   as_of=new[0]["date"], section="life changes"))
    return lines


def memory_lines(ctx, rules, cutoff):
    since = (_d(cutoff) - timedelta(days=rules["already_said_days"])).isoformat()
    lines = []
    for m in ctx.memory.read("messages_sent", cutoff=cutoff):
        at = str(m.get("sent_at") or "")[:10]
        if at >= since:
            lines.append(StateLine(text=f"told on {at}: {m.get('topic') or m.get('insight_key') or 'a message'}",
                                   source=m.get("id") or m.get("message_id") or "memory:messages_sent", as_of=at, section="already said"))
    for q in ctx.memory.read("open_questions", cutoff=cutoff):
        lines.append(StateLine(text=f"open question asked {str(q.get('asked_at') or '')[:10]}: {q.get('text')}",
                               source=q.get("question_id") or q.get("id") or "memory:open_questions", as_of=str(q.get("asked_at") or "")[:10],
                               section="already said"))
    for fb in ctx.memory.read("feedback", cutoff=cutoff):
        if fb.get("kind") in rules["stop_topic_kinds"]:
            lines.append(StateLine(text=f"do not raise: {fb.get('topic')}", source=fb.get("id") or "memory:feedback",
                                   as_of=str(fb.get("at") or "")[:10], section="already said"))
    answers = [StateLine(text=f"user said: \"{a.get('text')}\"", source=a.get("id"), as_of=str(a.get("date") or a.get("at") or "")[:10],
                         section="user answers") for a in ctx.memory.read("answers", cutoff=cutoff)]
    return answers, lines


def warning_lines(missing, fresh, cutoff):
    lines = [StateLine(text=m["text"], source=m.get("item_id") or f"run:missing_sources/{m['source']}", as_of=cutoff, section="data warnings")
             for m in missing]
    for f in fresh:
        if f["stale"]:
            lines.append(StateLine(text=f"{SOURCE_NAMES[f['source']]} ends {_fmt(f['newest'])}, {f['age_days']} days before the cut-off; "
                                        f"absence of {SOURCE_NAMES[f['source']]} after that is not evidence",
                                   source=f"run:source_freshness/{f['source']}", as_of=cutoff, section="data warnings"))
    return lines


def current_state(ctx, items, ledger, bureau, missing, fresh, rules, cutoff):
    answers, said = memory_lines(ctx, rules, cutoff)
    ordered = (warning_lines(missing, fresh, cutoff) + answers + account_status_lines(items, rules, cutoff)
               + loan_lines(items, bureau, rules, cutoff) + life_change_lines(ledger, rules, cutoff) + said)
    m = ctx.masker
    lines = [StateLine(text=m.text(l.text), source=l.source, as_of=l.as_of, section=l.section) for l in ordered]
    cap = rules["cap_lines"]
    sections = ["data warnings", "user answers", "account status", "loans: closed recently", "loans: about to close", "life changes",
                "already said"]
    return CurrentState(lines=[l.to_dict() for l in lines[:cap]]), [l.to_dict() for l in lines[cap:]], sections


def run(ctx):
    rules = ctx.assets.json("current_state_rules.json")
    src = ctx.source
    try:
        items = src.items()
        ledger = src.ledger()
    except Exception as e:  # raw data unreadable: the only hard failure here
        raise HardFail(f"raw data cannot be read: {type(e).__name__}: {e}")
    if not items:
        raise HardFail("no raw data for this user")
    bureau = src.bureau()
    prof, pmeta = src.profile()

    cutoff = clock(items, ctx.run.started_at, ctx.cfg.extra.get("cutoff"))
    ctx.run.data_cutoff = cutoff
    ctx.run.send_date = send_date(ctx.run.started_at, rules)
    fresh = freshness(items, cutoff, rules)
    ctx.run.source_freshness = fresh
    has_page = prof is None and bool(src.profile_md() if hasattr(src, "profile_md") else None)
    missing = missing_sources(ctx, items, prof is not None, bureau, has_page=has_page)
    ctx.run.missing_sources = missing

    idx = open_index(ctx.workdir)
    built = idx.build(items, ctx.masker, cutoff)
    ctx.set_t1(idx)

    cs, overflow, sections = current_state(ctx, items, ledger, bureau, missing, fresh, rules, cutoff)
    ctx.put("current_state.json", dict(cs.to_dict(), sections=sections, as_of=cutoff, overflow=len(overflow)))

    counts = {}
    for it in items:
        if (it.get("event_date") or "") <= cutoff or not it.get("event_date"):
            counts[it["source"]] = counts.get(it["source"], 0) + 1
    report = dict(data_cutoff=cutoff, send_date=ctx.run.send_date, started_at=ctx.run.started_at, freshness=fresh,
                  items_per_source=counts, after_cutoff=built["after_cutoff"], copies_removed=src.dedupe(),
                  masking=dict(ctx.masker.counts), missing_sources=missing, current_state_lines=len(cs.lines),
                  current_state_overflow=overflow, profile=pmeta, ledger_rows=len([r for r in ledger if r["date"] <= cutoff]))
    ctx.put("prep_report.json", report)
    if prof is not None:
        ctx.put("profile_snapshot.json", dict(built_at=pmeta.get("built_at"), contract=pmeta.get("contract"), masked=True,
                                             profile=ctx.masker.obj(prof)))
    ctx.trace.event(tool="step:run_prep", data_cutoff=cutoff, items=counts, missing=[m["text"] for m in missing],
                    stale=[f["source"] for f in fresh if f["stale"]], cs_lines=len(cs.lines), overflow=len(overflow))
    stale = [f["source"] for f in fresh if f["stale"]]
    note = (f"cut-off {cutoff}; {sum(counts.values())} items; {len(missing)} missing source(s)"
            f"{'; stale: ' + ', '.join(stale) if stale else ''}; current state {len(cs.lines)} lines")
    from smart_human.agent.dossier.prepare import investigator_mode, write_run
    if investigator_mode(ctx) in ("cards", "platform_cards"):
        meta = write_run(ctx, today=cutoff)
        if meta:
            note += f"; dossier {meta['facts']} facts, {meta['derived']} derived"
    return dict(status="done", note=note, items=sum(counts.values()), missing=len(missing), current_state=len(cs.lines))
