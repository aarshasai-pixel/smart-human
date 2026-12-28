"""Runtime tools (BUILD_PLAN §4.7): small tools the LLM roles need beyond T1–T6.

  record_coverage  investigator: say what was done with an area (searched, nothing found, findings) - 00_SYSTEM §3.1
                   coverage check; the query IDs it cites must exist (they come from T1 results).
  record_candidate investigator (discovery): store one issue to investigate deeply; not a finding.
  drop_candidate   investigator (deep session): drop a candidate that does not hold up.
  get_finding      investigator / auditor / writer: read one finding of this run.
  submit_verdict   auditor: its done tool; stores the verdict on the finding and sets its status (pass -> passed,
                   fix -> proposed with the fix, hold -> held, remove -> removed). H14 adds claims, finding_checks
                   and reason_code, with code checks before anything is stored.
  submit_message   writer: its done tool; stores the message in messages.jsonl. H14 checks hook, reply_brief,
                   numbers_used and howto_ids against limits_local.toml [message].
"""
import re

from smart_human.agent.core import numbers
from smart_human.agent.core.errors import ToolError
from smart_human.agent.tools.base import I, L, O, S, clean_enum, schema
from smart_human.agent.tools.resolve import resolve

COVERAGE_STATUSES = ("findings", "nothing_found", "not_enough_data", "skipped")
DISMISS_REASONS = ("promo", "old_resolved", "duplicate", "not_users", "informational", "no_action")
DROP_REASONS = ("not_supported", "duplicate", "promo", "ask_user")
MIN_DISMISSED = 3   # items read in full (t1_get) before an area with items may be closed as nothing_found


def _read_in_full(ctx):
    """Item IDs the session opened with t1_get in this run."""
    out = set()
    for e in ctx.trace.read():
        if e.get("tool") == "t1_get" and not e.get("error"):
            out |= {str(i) for i in e.get("output_ids") or [] if not str(i).startswith("q:")}
    return out


def _dismissed_problem(ctx, area, entry, dismissed):
    """nothing_found on an area with items: the items looked at, each read in full and given a reason."""
    n_items = int(entry.get("evidence_count") or entry.get("items") or 0)
    need = min(MIN_DISMISSED, n_items)
    if need <= 0:
        return None
    rows = [d for d in dismissed or [] if isinstance(d, dict) and d.get("id")]
    bad_reason = [d["id"] for d in rows if d.get("reason") not in DISMISS_REASONS]
    if bad_reason:
        return f"each dismissed item needs a reason from: {', '.join(DISMISS_REASONS)} (wrong: {', '.join(bad_reason[:5])})"
    read = _read_in_full(ctx)
    in_area = set()
    if ctx.t1 is not None and rows:
        q = ",".join("?" * len(rows))
        in_area = {r[0] for r in ctx.t1.db.execute(f"select id from item_area where area=? and id in ({q})",
                                                    [area] + [d["id"] for d in rows])}
    ok = [d for d in rows if d["id"] in read and (ctx.t1 is None or d["id"] in in_area)]
    if len(ok) >= need:
        return None
    unread = [d["id"] for d in rows if d["id"] not in read]
    other = [d["id"] for d in rows if d["id"] in read and d["id"] not in in_area]
    sample = list(entry.get("sample_ids") or [])[:5]
    msg = (f"{area} has {n_items} items: before nothing_found, read at least {need} of them in full with t1_get and list them in "
           f"dismissed as {{id, reason}} ({' | '.join(DISMISS_REASONS)}). Counted so far: {len(ok)}.")
    if unread:
        msg += f" Not read with t1_get: {', '.join(unread[:5])}."
    if other:
        msg += f" Not in this area: {', '.join(other[:5])}."
    if sample:
        msg += f" Items to start with: {', '.join(sample)}."
    msg += " If one of them is worth telling the user, propose it instead."
    return msg
VERDICTS = ("pass", "fix", "hold", "remove")
HOLD_CODES = ("sensitive_topic", "regulatory", "person_unknown", "evidence_conflict", "needs_user_answer")
REMOVE_CODES = ("wrong_fact", "not_this_user", "already_told", "not_material", "unsafe_advice", "stale")
CLAIM_RESULTS = ("supported", "partly", "unsupported", "contradicted")
SEVERITIES = ("none", "LOW", "MEDIUM", "HIGH")
FINDING_CHECKS = ("counter_evidence", "who", "time", "current_state", "fit", "action", "sensitive")
CHECK_RESULTS = ("ok", "issue")
LOCK_WORDS = ("overdue", "default", "legal", "court", "police", "collection", "hospital")
SPECIAL_SOURCES = ("action", "deadline", "money_at_stake")
MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
DATE_RX = [
    re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b"),
    re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b"),
    re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\s+" + MONTHS + r"(?:\s*,?\s*\d{2,4})?\b", re.I),
    re.compile(r"\b" + MONTHS + r"\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{4})?\b", re.I),
    re.compile(r"\b" + MONTHS + r"\b", re.I),
]
LAST4_RX = [
    re.compile(r"(?:…|\.{2,}|\*+|[xX]{2,}|#)\s*(\d{2,6})\b"),
    re.compile(r"\b(?:ending(?:\s+in)?|last\s*(?:4|four)(?:\s*digits)?|a/?c(?:\s*no\.?)?|card|loan|account|acct)\s*[:#]?\s*(?:no\.?\s*)?[xX*.…]*(\d{3,4})\b", re.I),
]


def _query_ids(ctx):
    """Query IDs from this run's trace. Always re-read: the HTTP service shares the context across requests, and
    platform mode shards the trace, so a cache or a single jsonl file would miss IDs from another process."""
    ids = set()
    for e in ctx.trace.read():
        for i in e.get("output_ids") or []:
            if str(i).startswith("q:"):
                ids.add(i)
    return ids


def _event_args(e):
    d = e.get("detail") or {}
    return d.get("args") or d.get("input") or {}


def _weak_check(ctx, area, query_ids):
    """I4: nothing_found needs a query that targeted the area."""
    am = ctx.get("area_map.json") or {}
    entry = next((e for e in am.get("areas") or [] if e.get("area") == area), {}) or {}
    words = [w.lower() for w in (entry.get("search_words") or [])]
    events = ctx.trace.read()
    by_q = {}
    for e in events:
        for i in e.get("output_ids") or []:
            if str(i).startswith("q:"):
                by_q[i] = e
    counted = []
    for q in query_ids:
        e = by_q.get(q)
        if not e:
            continue
        args = _event_args(e)
        if args.get("area") == area:
            return None
        if ctx.t1 is not None:
            for key in ("msg_type", "sender_type", "entity", "counterparty"):
                val = args.get(key)
                if not val:
                    continue
                vals = val if isinstance(val, list) else [val]
                for v in vals:
                    hit = ctx.t1.db.execute(
                        f"select 1 from items i join item_area a on a.id=i.id where a.area=? and i.{key}=? limit 1",
                        (area, v)).fetchone()
                    if hit:
                        return None
        texts = []
        for k in ("text_any", "text_all"):
            v = args.get(k) or []
            texts += list(v) if isinstance(v, list) else [v]
        if any(w and w in str(t).lower() for t in texts for w in words):
            return None
        counted.append(args)
    filters = ["area=" + area]
    if words:
        filters.append("a word search using one of: " + ", ".join(words[:8]))
    filters.append("a msg_type, sender_type, entity or counterparty that area discovery maps to this area")
    return ("nothing_found needs a query that targeted this area. Filters that count: " + "; ".join(filters)
            + (f". Cited queries used: {counted[:3]}" if counted else ""))


def record_coverage(ctx, args):
    area, status = args["area"], clean_enum(args["status"], COVERAGE_STATUSES)
    args = dict(args, status=status)
    if status not in COVERAGE_STATUSES:
        raise ToolError("bad_input", f"status must be one of {', '.join(COVERAGE_STATUSES)}")
    qs = list(args.get("query_ids") or [])
    known = _query_ids(ctx)
    bad = [q for q in qs if q not in known]
    if bad:
        raise ToolError("unknown_query", f"these query IDs were not returned by a T1 call in this run: {', '.join(bad[:10])}")
    finds = list(args.get("finding_ids") or [])
    have = {f.get("finding_id"): f for f in ctx.rows("findings.jsonl")}
    if [f for f in finds if f not in have]:
        raise ToolError("unknown_finding", "cite finding IDs returned by t6_propose_finding")
    if status == "findings":
        if not finds:
            raise ToolError("missing_input", "findings needs the finding IDs returned by t6_propose_finding for this area")
        wrong = [fid for fid in finds if (have.get(fid) or {}).get("area") != area]
        if wrong:
            raise ToolError("bad_input", "finding IDs must belong to this area")
    if status == "nothing_found" and not qs:
        raise ToolError("missing_input", "nothing_found needs the query IDs of the searches that found nothing")
    if status == "nothing_found":
        why = _weak_check(ctx, area, qs)
        if why:
            raise ToolError("weak_check", why)
        am = ctx.get("area_map.json") or {}
        entry = next((e for e in am.get("areas") or [] if e.get("area") == area), None) or {}
        why = _dismissed_problem(ctx, area, entry, args.get("dismissed"))
        if why:
            raise ToolError("not_read", why)
    if status in ("not_enough_data", "skipped"):
        am = ctx.get("area_map.json") or {}
        entry = next((e for e in am.get("areas") or [] if e.get("area") == area), None) or {}
        if int(entry.get("evidence_count") or 0) > 0:
            raise ToolError("bad_input", f"{area} has items: search it and record findings or nothing_found; "
                            f"{status} is only for an area with no items")
    row = dict(area=area, status=status, query_ids=qs, finding_ids=finds, note=args.get("note", ""), step=ctx.trace.step,
               dismissed=[dict(id=d.get("id"), reason=d.get("reason")) for d in args.get("dismissed") or [] if isinstance(d, dict)])
    ctx.append("coverage.jsonl", row)
    return dict(recorded=True, area=area, status=status)


def _area_ids(ctx):
    am = ctx.get("area_map.json") or {}
    if am.get("areas"):
        return {a["area"] for a in am["areas"]} | {"unmapped"}
    return {"unmapped"}


def record_candidate(ctx, args):
    """Discovery: store one issue for a later deep session. Not a finding."""
    area = str(args.get("area") or "").strip()
    issue = str(args.get("issue") or "").strip()
    why = str(args.get("why") or "").strip()
    subject = str(args.get("subject") or "general").strip() or "general"
    evidence = [str(i) for i in (args.get("evidence_ids") or []) if i]
    if not area:
        raise ToolError("missing_input", "area is required")
    if area not in _area_ids(ctx):
        raise ToolError("bad_input", f"area {area!r} is not on this run's area map")
    if not issue:
        raise ToolError("missing_input", "issue is required: one line saying what may be worth telling the user")
    if not why:
        raise ToolError("missing_input", "why is required: why this may matter to the user")
    if not evidence:
        raise ToolError("missing_input", "evidence_ids is required: the items you already read with t1_get, or page: lines")
    bad = _unknown_ids(ctx, evidence)
    if bad:
        raise ToolError("unknown_id", f"these evidence IDs do not exist: {', '.join(bad[:10])}")
    cid = ctx.counter.next("cand")
    row = dict(candidate_id=cid, area=area, subject=subject, issue=issue, why=why, evidence_ids=evidence,
               checker=str(args.get("checker") or ""), status="open", session=ctx.state.get("_session_name") or "",
               step=ctx.trace.step)
    ctx.append("candidates.jsonl", row)
    return dict(recorded=True, candidate_id=cid, area=area, status="open")


def drop_candidate(ctx, args):
    cid = str(args.get("candidate_id") or "").strip()
    reason = str(args.get("reason") or "").strip()
    if reason not in DROP_REASONS:
        raise ToolError("bad_input", f"reason must be one of {', '.join(DROP_REASONS)}")
    row = next((c for c in ctx.rows("candidates.jsonl") if c.get("candidate_id") == cid), None)
    if not row:
        raise ToolError("not_found", f"no candidate {cid} in this run")
    if row.get("status") not in ("open", "deepening"):
        raise ToolError("bad_input", f"candidate {cid} is already {row.get('status')}")
    row = dict(row, status="dropped", drop_reason=reason, drop_note=str(args.get("note") or ""))
    ctx.replace_row("candidates.jsonl", row)
    have = {d.get("item") for d in ctx.run.didnt_finish}
    if cid not in have:
        ctx.run.didnt_finish.append(dict(item=cid, reason=f"candidate dropped: {reason}"))
        ctx.save_run()
    return dict(dropped=True, candidate_id=cid, reason=reason)


def mark_candidate_proposed(ctx, finding_id):
    cid = ctx.state.get("_candidate_id")
    if not cid:
        return
    row = next((c for c in ctx.rows("candidates.jsonl") if c.get("candidate_id") == cid), None)
    if not row:
        return
    ctx.replace_row("candidates.jsonl", dict(row, status="proposed", finding_id=finding_id))


def drop_finding(ctx, args):
    fid = str(args.get("finding_id") or ctx.state.get("_finding_id") or "").strip()
    reason = str(args.get("reason") or "").strip()
    if reason not in DROP_REASONS:
        raise ToolError("bad_input", f"reason must be one of {', '.join(DROP_REASONS)}")
    row = next((f for f in ctx.rows("findings.jsonl") if f.get("finding_id") == fid), None)
    if not row:
        raise ToolError("not_found", f"no finding {fid} in this run")
    if row.get("status") not in ("draft", "proposed"):
        raise ToolError("bad_input", f"finding {fid} is already {row.get('status')}")
    ctx.replace_row("findings.jsonl", dict(row, status="removed", status_reason=reason,
                                           drop_note=str(args.get("note") or "")))
    have = {d.get("item") for d in ctx.run.didnt_finish}
    if fid not in have:
        ctx.run.didnt_finish.append(dict(item=fid, reason=f"finding dropped: {reason}"))
        ctx.save_run()
    return dict(dropped=True, finding_id=fid, reason=reason)


def get_finding(ctx, args):
    fid = args["finding_id"]
    f = next((r for r in ctx.rows("findings.jsonl") if r.get("finding_id") == fid), None)
    if not f:
        raise ToolError("not_found", f"no finding {fid} in this run")
    return _with_cited_facts(ctx, f)


def _with_cited_facts(ctx, f):
    """The finding plus the dossier rows its claims and money formula cite, so a reader (auditor, writer) sees
    every f####/d###/r_*/w### value without a lookup tool."""
    import re
    from smart_human.agent.tools.t7_dossier import is_dossier_id, lookup_rows
    ids = [s for c in f.get("claims") or [] for s in c.get("support") or []]
    formula = str((f.get("money_at_stake") or {}).get("formula") or "")
    ids += re.findall(r"\b(?:f\d{3,}[a-z]?|d\d{3,}|r_[A-Za-z0-9_]+|w\d{3,})\b", formula)
    ids = [i for i in ids if is_dossier_id(i)]
    if not ids:
        return f
    try:
        rows, missing = lookup_rows(ctx, ids)
    except Exception:  # noqa: BLE001  a finding is still returned when the dossier cannot be read
        return f
    out = dict(f, cited_facts=rows, cited_missing=missing)
    try:
        from smart_human.agent.tools.t6_propose.checks import newer_values
        newer = newer_values(ctx, ids)
    except Exception:  # noqa: BLE001
        newer = []
    if newer:
        out["newer_values"] = newer
    return out


# verdict -> the finding's status after the audit (00_SYSTEM §5.6 statuses). fix keeps it proposed, with the fix to apply.
VERDICT_STATUS = {"pass": "passed", "fix": "proposed", "hold": "held", "remove": "removed"}


def _checked_ids(args):
    ids = list(args.get("checked_ids") or [])
    for row in list(args.get("claims") or []) + list(args.get("finding_checks") or []):
        if isinstance(row, dict):
            ids += list(row.get("checked_ids") or [])
    out, seen = [], set()
    for i in ids:
        if i and i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _unknown_ids(ctx, ids):
    bad = []
    for i in ids:
        rec = resolve(ctx, i)
        if not rec.get("exists"):
            bad.append(i)
    return bad


def submit_verdict(ctx, args):
    args = dict(args)
    args["verdict"] = clean_enum(args.get("verdict"), VERDICTS)
    if args.get("reason_code"):
        args["reason_code"] = clean_enum(args.get("reason_code"), HOLD_CODES + REMOVE_CODES)
    claims = []
    for row in args.get("claims") or []:
        if isinstance(row, dict):
            row = dict(row)
            if row.get("result"):
                row["result"] = clean_enum(row.get("result"), CLAIM_RESULTS)
            if row.get("severity"):
                row["severity"] = clean_enum(row.get("severity"), SEVERITIES)
        claims.append(row)
    args["claims"] = claims
    checks = []
    for row in args.get("finding_checks") or []:
        if isinstance(row, dict):
            row = dict(row)
            if row.get("check"):
                row["check"] = clean_enum(row.get("check"), FINDING_CHECKS)
            if row.get("result"):
                row["result"] = clean_enum(row.get("result"), CHECK_RESULTS)
            if row.get("severity"):
                row["severity"] = clean_enum(row.get("severity"), SEVERITIES)
        checks.append(row)
    args["finding_checks"] = checks
    if args["verdict"] not in VERDICTS:
        raise ToolError("bad_input", f"verdict must be one of {', '.join(VERDICTS)}")
    if args["verdict"] == "fix" and not str(args.get("fix") or "").strip():
        if not str(args.get("reason") or "").strip():
            raise ToolError("missing_input", "a fix verdict needs the fix in words")
        args["fix"] = str(args["reason"])   # the reason already says what to change: do not lose the whole verdict
    code = str(args.get("reason_code") or "").strip()
    if args["verdict"] == "hold" and code not in HOLD_CODES:
        raise ToolError("bad_input", f"hold needs reason_code in {', '.join(HOLD_CODES)}")
    if args["verdict"] == "remove" and code not in REMOVE_CODES:
        raise ToolError("bad_input", f"remove needs reason_code in {', '.join(REMOVE_CODES)}")
    f = get_finding(ctx, dict(finding_id=args["finding_id"]))
    claims = list(f.get("claims") or [])
    got = list(args.get("claims") or [])
    indexes = []
    for row in got:
        if not isinstance(row, dict) or row.get("index") is None:
            raise ToolError("claims_incomplete", "each claim entry needs an index")
        indexes.append(int(row["index"]))
        if row.get("result") and row["result"] not in CLAIM_RESULTS:
            raise ToolError("bad_input", f"claim result must be one of {', '.join(CLAIM_RESULTS)}")
        sev = str(row.get("severity") or "none")
        if sev not in SEVERITIES:
            raise ToolError("bad_input", f"severity must be one of {', '.join(SEVERITIES)}")
    if sorted(indexes) != list(range(len(claims))) or len(indexes) != len(set(indexes)):
        raise ToolError("claims_incomplete", f"claims[] needs one entry per finding claim (indexes 0..{max(len(claims) - 1, 0)})")
    checks = list(args.get("finding_checks") or [])
    high = False
    for row in got + checks:
        if not isinstance(row, dict):
            continue
        if str(row.get("severity") or "") == "HIGH":
            high = True
        if row in checks:
            if row.get("check") and row["check"] not in FINDING_CHECKS:
                raise ToolError("bad_input", f"finding check must be one of {', '.join(FINDING_CHECKS)}")
            if row.get("result") and row["result"] not in CHECK_RESULTS:
                raise ToolError("bad_input", f"finding check result must be one of {', '.join(CHECK_RESULTS)}")
            sev = str(row.get("severity") or "none")
            if sev not in SEVERITIES:
                raise ToolError("bad_input", f"severity must be one of {', '.join(SEVERITIES)}")
    if args["verdict"] == "pass" and high:
        raise ToolError("high_needs_fix", "a HIGH severity cannot pass; use fix, hold or remove")
    ids = _checked_ids(args)
    bad = _unknown_ids(ctx, ids)
    if bad:
        raise ToolError("unknown_id", f"these checked_ids do not exist: {', '.join(bad[:10])}")
    verification = dict(verdict=args["verdict"], reason=args.get("reason", ""), reason_code=code, fix=args.get("fix", ""),
                        claims=got, finding_checks=checks, checked_ids=list(args.get("checked_ids") or []),
                        step=ctx.trace.step)
    f = dict(f, verification=verification, status=VERDICT_STATUS[args["verdict"]], status_reason=f"auditor: {args['verdict']}")
    ctx.replace_row("findings.jsonl", f)
    try:
        from smart_human.agent.tools.insight import review_when_audited
        review_when_audited(ctx)
    except Exception as e:  # noqa: BLE001  the verdict is saved; a failed review request is retried by the next verdict or by hand
        ctx.trace.event(tool="review_request", error=f"{type(e).__name__}: {e}"[:200])
    return dict(received=True, finding_id=f["finding_id"], status=f["status"])


def _finding_ids(f):
    ids = {f.get("finding_id")} if f.get("finding_id") else set()
    for c in f.get("claims") or []:
        ids.update(c.get("support") or [])
        for n in c.get("numbers") or []:
            if n.get("source"):
                ids.add(n["source"])
    money = f.get("money_at_stake") or {}
    if money.get("source"):
        ids.add(money["source"])
    deadline = f.get("deadline") or {}
    if deadline.get("source"):
        ids.add(deadline["source"])
    action = f.get("action") or {}
    if isinstance(action, dict):
        ids.update(action.get("cites") or [])
    return {i for i in ids if i}


def _norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _tokens_in_message(text):
    """Numbers (T6 extract), dates, months and last-4s the message states."""
    blob = str(text or "")
    out = []
    for n in numbers.extract(blob):
        out.append(n["raw"])
    for rx in DATE_RX:
        for m in rx.finditer(blob):
            out.append(m.group(0))
    for rx in LAST4_RX:
        for m in rx.finditer(blob):
            out.append(m.group(1) if m.lastindex else m.group(0))
    seen, uniq = set(), []
    for t in out:
        k = _norm(t)
        if k and k not in seen:
            seen.add(k)
            uniq.append(t)
    return uniq


def _covered(token, used):
    t = _norm(token)
    for v in used:
        u = _norm(v)
        if t == u or t in u or u in t:
            return True
    return False


def _message_failures(ctx, args, finding):
    from smart_human.agent.tools.t5_howto import PATH, PHONE, URL, library, specifics
    lim = ctx.limits("message")
    hook, text = str(args.get("hook") or ""), str(args.get("text") or "")
    fails = []
    hook_max = int(lim.get("hook_max_chars") or 90)
    text_max = int(lim.get("text_max_chars_d4") or 1000) if finding.get("depth") == "D4" else int(lim.get("text_max_chars") or 700)
    if len(hook) > hook_max:
        fails.append(dict(error="hook_too_long", reason=f"hook is {len(hook)} characters; max {hook_max}"))
    if len(text) > text_max:
        fails.append(dict(error="text_too_long", reason=f"text is {len(text)} characters; max {text_max}"))
    brief = list(args.get("reply_brief") or [])
    lo, hi = int(lim.get("reply_brief_min") or 2), int(lim.get("reply_brief_max") or 4)
    if not (lo <= len(brief) <= hi):
        fails.append(dict(error="reply_brief_count", reason=f"reply_brief needs {lo} to {hi} entries; got {len(brief)}"))
    used = list(args.get("numbers_used") or [])
    values = [str(u.get("value") or "") for u in used if isinstance(u, dict)]
    allowed_ids = _finding_ids(finding)
    for u in used:
        if not isinstance(u, dict):
            fails.append(dict(error="numbers_used", reason="each numbers_used entry needs value and source"))
            continue
        src = str(u.get("source") or "")
        if src not in allowed_ids and src not in SPECIAL_SOURCES:
            fails.append(dict(error="unknown_source", reason=f"numbers_used source {src!r} is not an ID in the finding, or action/deadline/money_at_stake"))
    for tok in _tokens_in_message(hook + " " + text):
        if not _covered(tok, values):
            fails.append(dict(error="number_missing", reason=f"{tok!r} is in the hook or text but not in numbers_used"))
    howto_ids = list(args.get("howto_ids") or [])
    cited = set()
    action = finding.get("action") or {}
    if isinstance(action, dict):
        cited.update(i for i in (action.get("cites") or []) if str(i).startswith("howto:"))
    cited.update(i for c in finding.get("claims") or [] for i in (c.get("support") or []) if str(i).startswith("howto:"))
    allowed_urls, allowed_phones, allowed_paths = set(), set(), set()
    lib = library(ctx)
    for hid in howto_ids:
        if hid not in cited:
            fails.append(dict(error="howto_not_cited", reason=f"{hid} is not cited by the finding's action"))
            continue
        entry = lib.get(hid) or {}
        spec = specifics(entry) if entry else dict(urls=[], phones=[], paths=[])
        allowed_urls.update(spec.get("urls") or [])
        allowed_phones.update(spec.get("phones") or [])
        allowed_paths.update(p.lower() for p in (spec.get("paths") or []))
    blob = text
    for u in URL.findall(blob):
        key = u.lower().rstrip("./")
        if key not in allowed_urls and not any(key in a or a in key for a in allowed_urls):
            fails.append(dict(error="url_not_from_howto", reason=f"URL {u} is not from a cited how-to"))
    for p in PHONE.findall(blob):
        digits = re.sub(r"\D", "", p)
        if len(digits) >= 4 and digits not in allowed_phones:
            fails.append(dict(error="phone_not_from_howto", reason=f"phone {p} is not from a cited how-to"))
    for path in PATH.findall(blob):
        if path.strip().lower() not in allowed_paths:
            fails.append(dict(error="path_not_from_howto", reason=f"path {path!r} is not from a cited how-to"))
    if re.search(r"\d", hook):
        fails.append(dict(error="hook_has_digits", reason="the hook must not contain digits"))
    low = hook.lower()
    for w in LOCK_WORDS:
        if re.search(r"\b" + w + r"\b", low):
            fails.append(dict(error="hook_lock_word", reason=f"the hook must not contain {w!r}"))
    return fails


def submit_message(ctx, args):
    if not str(args.get("text", "")).strip():
        raise ToolError("missing_input", "text is empty")
    if not str(args.get("hook", "")).strip():
        raise ToolError("missing_input", "hook is empty")
    if "numbers_used" not in args or args.get("numbers_used") is None:
        raise ToolError("missing_input", "numbers_used is required")
    have = {f.get("finding_id"): f for f in ctx.rows("findings.jsonl")}
    fids = list(args.get("finding_ids") or [])
    bad = [i for i in fids if i not in have]
    if bad:
        raise ToolError("unknown_finding", f"no such finding in this run: {', '.join(bad[:5])}")
    finding = have[fids[0]]
    fails = _message_failures(ctx, args, finding)
    if fails:
        reason = "; ".join(f"{x['error']}: {x['reason']}" for x in fails)
        raise ToolError("message_refused", reason, failures=fails)
    ctx.append("messages.jsonl", dict(text=args["text"], hook=args.get("hook", ""), finding_ids=fids,
                                      question_ids=list(args.get("question_ids") or []), language=args.get("language", ""),
                                      reply_brief=list(args.get("reply_brief") or []),
                                      numbers_used=list(args.get("numbers_used") or []),
                                      howto_ids=list(args.get("howto_ids") or []),
                                      step=ctx.trace.step))
    return dict(received=True)


def register(reg):
    reg.tool("record_coverage", "Record what you did with an area: findings (with the finding IDs for that area), nothing_found (with the T1 query IDs "
             "of the searches that targeted it, and, when the area has items, at least 3 of them read in full with t1_get listed in "
             "dismissed with a reason), not_enough_data, or skipped (only for an area with no items). Every area on the map needs one.",
             schema(dict(area=S(), status=S(" | ".join(COVERAGE_STATUSES)), query_ids=L(S()), finding_ids=L(S()), note=S(),
                         dismissed=L(O(dict(id=S("an item ID read with t1_get"), reason=S(" | ".join(DISMISS_REASONS)))),
                                     "items looked at and why none is worth telling the user")),
                    ["area", "status"]), roles=("investigator", "card"))(record_coverage)
    reg.tool("record_candidate", "Discovery only: store one issue that may be worth telling the user. This is not a finding. "
             "Give the area, subject, a one-line issue, why it may matter, and the evidence IDs you already read. "
             "A later deep session investigates it and proposes the finding.",
             schema(dict(area=S(), subject=S("copied from a tool result, or general"), issue=S("one line"),
                         why=S("why this may matter"), evidence_ids=L(S(), "IDs already read"),
                         checker=S("optional checker finding ID")),
                    ["area", "issue", "why", "evidence_ids"]), roles=("investigator",))(record_candidate)
    reg.tool("drop_candidate", "Deep session: drop this candidate when the evidence does not support a finding. "
             "reason is not_supported, duplicate, promo or ask_user.",
             schema(dict(candidate_id=S(), reason=S(" | ".join(DROP_REASONS)), note=S()),
                    ["candidate_id", "reason"]), roles=("investigator",))(drop_candidate)
    reg.tool("drop_finding", "Investigation session: drop this finding when the evidence does not support it. "
             "reason is not_supported, duplicate, promo or ask_user.",
             schema(dict(finding_id=S(), reason=S(" | ".join(DROP_REASONS)), note=S()),
                    ["finding_id", "reason"]), roles=("investigator",))(drop_finding)
    reg.tool("get_finding", "Read one finding of this run by its ID.", schema(dict(finding_id=S()), ["finding_id"]),
             roles=("investigator", "auditor", "writer", "card"))(get_finding)
    claim = O(dict(index=I("0-based index of the finding claim"), result=S(" | ".join(CLAIM_RESULTS)),
                   severity=S(" | ".join(SEVERITIES)), reason=S(), checked_ids=L(S()), rewrite=S()),
              req=("index", "result", "severity", "reason"))
    fcheck = O(dict(check=S(" | ".join(FINDING_CHECKS)), result=S(" | ".join(CHECK_RESULTS)),
                    severity=S(" | ".join(SEVERITIES)), reason=S(), checked_ids=L(S())),
               req=("check", "result", "severity", "reason"))
    reg.tool("submit_verdict", "Your answer for the finding: pass, fix (with the fix in words), hold or remove, with the reason, "
             "reason_code for hold/remove, one claims[] entry per finding claim, finding_checks[], and the IDs you checked.",
             schema(dict(finding_id=S(), verdict=S(" | ".join(VERDICTS)), reason=S(), reason_code=S(), fix=S(),
                         claims=L(claim), finding_checks=L(fcheck), checked_ids=L(S())),
                    ["finding_id", "verdict", "reason"]), roles=("auditor",))(submit_verdict)
    brief = O(dict(**{"if": S("the user's likely reply"), "say": S("what we answer or do")}), req=("if", "say"))
    used = O(dict(value=S("as written in the text"), source=S("an ID in the finding, or action / deadline / money_at_stake")),
             req=("value", "source"))
    reg.tool("submit_message", "Your message for the user: hook, text, reply_brief, numbers_used, howto_ids, with the finding IDs it covers.",
             schema(dict(text=S(), hook=S(), finding_ids=L(S()), question_ids=L(S()), language=S(),
                         reply_brief=L(brief), numbers_used=L(used), howto_ids=L(S())),
                    ["text", "hook", "finding_ids", "reply_brief"]),
             roles=("writer",))(submit_message)
