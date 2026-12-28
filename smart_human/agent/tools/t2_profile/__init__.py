"""T2 · Profile and memory read (docs/agent-v1/T2_profile_memory_read.md): outline, section, fact, changes, memory,
current state. Pure code, read-only, masked like T1.

Profile v1.1 (this repo's N9) is read as it is. Its dated end is built_at; a profile built after the run's cut-off is
refused by every profile operation (T2 rule 3).
"""
from smart_human.agent.core.errors import ToolError
from smart_human.agent.core.memory import KINDS
from smart_human.agent.tools.base import I, L, S, schema

ROLES = ("investigator", "auditor", "writer")


def _reader(ctx):
    r = ctx.t2
    if r is None:
        if _page_text(ctx):
            raise ToolError("page_only", "this run has a profile page but no structured profile: read it with "
                            "t2_profile_page(section=<heading or number>); t2_outline, t2_section and t2_fact are not available")
        raise ToolError("no_profile", "no usable profile for this run (see missing_sources); use T1 for raw data")
    end = (r.meta.get("built_at") or "")[:10]
    if ctx.run.data_cutoff and end and end > ctx.run.data_cutoff:
        raise ToolError("profile_after_cutoff", f"the profile is dated {end}, after the run's cut-off {ctx.run.data_cutoff}")
    return r


def outline(ctx, args):
    return dict(_reader(ctx).outline(), query_id=ctx.counter.next("q"))


def section(ctx, args):
    r = _reader(ctx)
    try:
        out = r.section(args["section"], args.get("path") or "", int(args.get("offset") or 0), int(args.get("limit") or 20))
    except (KeyError, ValueError) as e:
        raise ToolError("not_found", f"no such path in section {args['section']}: {e}")
    return dict(out, query_id=ctx.counter.next("q"))


def fact(ctx, args):
    want = list(args.get("fact_ids") or [])
    if len(want) > 50:
        raise ToolError("too_many", "profile_fact takes up to 50 ids")
    # Dossier ids (f####, d###, r_*, w###) are read from the dossier, so a model that reaches for t2_fact with a
    # dossier id gets the fact, not page_only.
    from smart_human.agent.tools.t7_dossier import is_dossier_id, lookup_rows
    dossier_ids = [i for i in want if is_dossier_id(i)]
    want = [i for i in want if not is_dossier_id(i)]
    facts, missing = lookup_rows(ctx, dossier_ids, limit=50) if dossier_ids else ([], [])
    if not want:
        return dict(facts=facts, not_found=missing)
    r = _reader(ctx)
    for fid in want:
        try:
            facts.append(r.fact(fid))
        except (KeyError, ValueError, IndexError, TypeError):
            missing.append(fid)
    return dict(facts=facts, not_found=missing)


def previous_profile(ctx):
    """The profile stored with this user's most recent earlier run (00_SYSTEM §8), or (None, None)."""
    for key in reversed(ctx.runs.list(f"{ctx.run.user_id}/")):
        if key.endswith("/profile_snapshot.json") and f"/{ctx.run.run_id}/" not in key:
            snap = ctx.runs.get_json(key)
            return snap.get("profile"), f"profile of {snap.get('built_at') or key.split('/')[1]}", bool(snap.get("masked"))
    return None, None, False


def changes(ctx, args):
    r = _reader(ctx)
    since = args.get("since") or "previous_run"
    if since == "previous_run":
        old, label, masked = previous_profile(ctx)
    else:
        snap = ctx.runs.get_json(f"{ctx.run.user_id}/{since}/profile_snapshot.json")
        old, label, masked = (snap or {}).get("profile"), f"profile of run {since}", bool((snap or {}).get("masked"))
    if old is None:
        return dict(first_run=True)
    return r.changes(old, label, f"profile of {r.meta.get('built_at')}", old_masked=masked)


def memory(ctx, args):
    kinds = args.get("kinds") or list(KINDS)
    bad = [k for k in kinds if k not in KINDS]
    if bad:
        raise ToolError("bad_input", f"unknown memory kinds {bad}; kinds: {', '.join(KINDS)}")
    return {k: ctx.masker.obj(ctx.memory.read(k, cutoff=ctx.run.data_cutoff)) for k in kinds}


def current_state(ctx, args):
    cs = ctx.get("current_state.json")
    if cs is None:
        raise ToolError("not_ready", "run prep has not built the current state yet")
    return cs


PAGE_BUDGET = 40 * 1024
PAGE_SECTION_BUDGET = 12_000


def _page_text(ctx):
    src = ctx.source
    text = src.profile_md() if src is not None and hasattr(src, "profile_md") else None
    if text:
        return ctx.masker.text(text)   # an uploaded page may carry names and numbers: masked like every other tool result
    if getattr(ctx.cfg, "profile_from_firestore", False) and src is not None:
        try:
            from smart_human.storage.sinks import profile_sink
            # tests and local runs keep the page on disk; Firestore is only for deployed folders without the file
        except Exception:
            pass
    return None


def cut_page(text, budget=PAGE_BUDGET):
    """Keep every ## heading and Known limits; shorten the longest sections first. Never cut silently."""
    if text is None:
        return None, []
    raw = text.encode("utf-8")
    if len(raw) <= budget:
        return text, []
    parts, cur, title = [], [], None
    for line in text.splitlines():
        if line.startswith("## "):
            if title is not None or cur:
                parts.append((title, cur))
            title, cur = line, [line]
        else:
            cur.append(line)
    if title is not None or cur:
        parts.append((title, cur))
    truncated = []
    keep = 41
    def size(ps):
        return len("\n".join("\n".join(ls) for _, ls in ps).encode("utf-8"))
    def body_lines(ls):
        if ls and "lines cut:" in ls[-1]:
            return ls[:-1]
        return ls
    while size(parts) > budget:
        # A cut section is `keep` lines plus the cut note. Recutting at the same keep never shrinks it.
        ranked = sorted(((len(body_lines(ls)), i) for i, (t, ls) in enumerate(parts)
                         if t and "Known limits" not in (t or "") and len(body_lines(ls)) > keep), reverse=True)
        if not ranked:
            if keep <= 2:
                break
            keep = max(2, keep // 2)
            continue
        _, i = ranked[0]
        t, ls = parts[i]
        ls = body_lines(ls)
        cut = len(ls) - keep
        parts[i] = (t, ls[:keep] + [f"… ({cut} lines cut: use t2_profile_page)"])
        if t not in truncated:
            truncated.append(t)
    return "\n".join("\n".join(ls) for _, ls in parts), truncated


def section_key(title):
    """The citable key of a ## section: its number ('5', '4b') when the heading starts with one, else a slug of the title."""
    import re as _re
    t = str(title or "").strip().lstrip("#").strip()
    first = t.split(" ", 1)[0].rstrip(".").lower()
    if _re.fullmatch(r"\d+[a-z]?", first):
        return first
    return _re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-") or "page"


def page_sections(text):
    """[(key, title, lines)] of the page's ## sections, in order. Line 1 is the heading line. Text before the first ##
    is the section 'top'."""
    out, cur, title = [], [], None
    for line in (text or "").splitlines():
        if line.startswith("## "):
            if title is not None or cur:
                out.append((section_key(title) if title else "top", title or "top", cur))
            title, cur = line[3:].strip(), [line]
        else:
            cur.append(line)
    if title is not None or cur:
        out.append((section_key(title) if title else "top", title or "top", cur))
    return out


def find_section(text, want):
    want = str(want or "").strip().lstrip("#").strip().lower()
    for key, title, lines in page_sections(text):
        if want in (key, title.lower()) or title.lower().startswith(want) or title.split(" ", 1)[0].rstrip(".").lower() == want:
            return key, title, lines
    return None


def numbered(key, lines, start=1):
    """Each line prefixed with its citable number: 'L12| text'. Cite a line as page:<key>#L12."""
    return "\n".join(f"L{i}| {l}" for i, l in enumerate(lines, start) if l.strip() or i == start)


def page_line(ctx, key, n):
    text = _page_text(ctx)
    hit = find_section(text, key) if text else None
    if not hit or n < 1 or n > len(hit[2]):
        return None
    return hit[2][n - 1]


CITE_NOTE = ("Cite a line as page:<key>#L<n> (the number before the bar). A page line is the profile's reading of the data: "
             "confirm amounts and dates in the raw items when you can, and cite those too.")


def profile_page(ctx, args):
    text = _page_text(ctx)
    if not text:
        raise ToolError("no_profile_page", "this run has no n9/profile_v1.1.md; use t2_outline and t2_section")
    section = (args.get("section") or "").strip().lstrip("#").strip()
    if not section:
        body, truncated = cut_page(text)
        return dict(page=body, truncated=truncated, sections=[dict(key=k, title=t, lines=len(ls)) for k, t, ls in page_sections(text)],
                    note="open a section with section=<key> to get numbered, citable lines", query_id=ctx.counter.next("q"))
    hit = find_section(text, section)
    if not hit:
        raise ToolError("not_found", f"no profile page section {section!r}; keys: "
                        + ", ".join(k for k, _, _ in page_sections(text))[:400])
    key, title, lines = hit
    body = numbered(key, lines)
    offset = max(0, int(args.get("offset") or 0))
    chunk = body[offset:offset + PAGE_SECTION_BUDGET]
    nxt = offset + len(chunk)
    out = dict(section=title, key=key, page=chunk, total_chars=len(body), offset=offset,
               next_offset=str(nxt) if nxt < len(body) else "", cite_as=f"page:{key}#L<n>", note=CITE_NOTE,
               query_id=ctx.counter.next("q"))
    if nxt < len(body):
        out["note"] = "section cut: call again with the same section and offset=next_offset. " + CITE_NOTE
    return out


def register(reg):
    reg.tool("t2_outline", "What is in the user's profile: each section with its status, why, size and warnings. "
             "'not_built' means the profile does not model it (go to raw data), not that there is nothing.",
             schema({}), roles=ROLES)(outline)
    reg.tool("t2_section", "Read one profile section, or one part of it (path, same syntax as fact IDs). Lists come in pages "
             "(offset, limit up to 100) with an id on every item; anything over 12,000 characters returns too_large with its sub-paths.",
             schema(dict(section=S(), path=S("inside the section, e.g. loans[0] or months.2026-09"), offset=I(), limit=I()), ["section"]),
             roles=ROLES)(section)
    reg.tool("t2_fact", "Exact profile values by fact ID (fact:<section>.<path>), up to 50, each with as-of date, evidence IDs and warnings.",
             schema(dict(fact_ids=L(S())), ["fact_ids"]), roles=ROLES)(fact)
    reg.tool("t2_changes", "What changed in the profile since the previous run (changed, added, removed); first_run on a user's first run.",
             schema(dict(since=S("previous_run (default) or a stored run id")), []), roles=ROLES)(changes)
    reg.tool("t2_memory", "What we have said to the user and what they told us: answers (verbatim; their answer wins on meaning, the data on "
             "amounts and dates), messages_sent, open_questions, follow_ups, feedback.",
             schema(dict(kinds=L(S(), "any of " + ", ".join(KINDS))), []), roles=ROLES)(memory)
    reg.tool("t2_current_state", "What is true right now (account statuses, loans just closed, life changes, already said, data warnings), "
             "each line with source and as-of. Every finding must respect it.", schema({}), roles=ROLES)(current_state)
    reg.tool("t2_profile_page", "The rendered profile page (n9/profile_v1.1.md), whole or one ## section by number or title. "
             "A section comes with numbered lines; cite a line as page:<key>#L<n>. A long section pages: follow next_offset. "
             "When a structured profile exists, prefer fact: IDs from t2_fact.",
             schema(dict(section=S("section number or title, e.g. '9 Income' or '9'"),
                         offset=I("character offset from a previous next_offset; default 0")), []), roles=ROLES)(profile_page)
