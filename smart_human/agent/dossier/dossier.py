"""The dossier: the whole profile as one compact document with ids, which every reasoning call reads."""
import re
from datetime import date

_BOILER = [re.compile(p, re.I) for p in (
    r";?\s*split from '[^']*'", r";?\s*unit of the combined cell: ?[^;]*", r";?\s*field as written: ?[^;]*",
    r";?\s*\(date: [^)]*\)")]


def _clean(note):
    for p in _BOILER:
        note = p.sub("", note or "")
    return note.strip(" ;")


def _md_profile(facts, note_chars):
    """v2.3: the profile in its own order and headings; each content line carries its id (f0041 = line 41)."""
    out, item, prev_note = [], None, None
    for entry in facts.md_order:
        if entry[0] == "head":
            out += ["", "#" * min(entry[1] + 1, 4) + " " + entry[2], ""]
            item, prev_note = None, None
            continue
        if entry[0] == "table":
            continue
        r = facts.get(entry[1])
        if r["field"] == "text":
            out.append(f"- {r['fid']} (text) {r['value']}")
            continue
        if r["item"] != item:
            item, prev_note = r["item"], None
            out.append(f"- {item or '(no item)'}" + (" {OWNER UNKNOWN}" if r["owner_unknown"] else "") + ":")
        note = _clean(r["note"])[:note_chars]
        # a note repeated on every row of one account is printed once (as the jsonl dossier did)
        show = note if note and note != prev_note else ""
        prev_note = note or prev_note
        line = facts.line(dict(r, note=show), with_note=True).replace(" {OWNER UNKNOWN}", "")
        out.append(f"  - {line}")
    return out


def build(facts, derived, reference, note_chars=400, today=None, state=None, extra_blocks=(), tail_blocks=()):
    today = today or date.today().isoformat()
    out = [
        "# Profile dossier",
        "",
        f"Today (the day the person reads this): {today}. A due date before today has passed: call it overdue or check it was paid, never 'upcoming'.",
        f"Report date (latest as-of in the profile): {facts.report_date.isoformat()}. Amounts are INR unless a unit says otherwise.",
        "Periods: a figure with 'period A to B' is a total for that window (often 6 months), not a monthly or yearly figure.",
        "Units: an amount 'as stored' or with 'unit not stated' / 'paise assumed' is not a verified rupee figure: do not price with it.",
        "Payees P### are people (UPI to individuals), not merchants or subscriptions.",
        ("Ids: f#### = line #### of profile.md (a letter, f0123b, = one value of a combined cell on that line), "
         if getattr(facts, "md_order", None) else "Ids: f#### = a profile fact, ") +
        "d### = a number code worked out from facts, r_* = a PUBLIC typical value (illustrative only, never this person's terms).",
        "{OWNER UNKNOWN} = the account may not be this person's: never advise on it without asking. <trust x> = weaker evidence.",
        "",
    ]
    if state is not None:
        out += [state.block(today=date.fromisoformat(today)), ""]
    for b in extra_blocks:
        if b:
            out += [b, ""]
    out += [
        "## Numbers worked out by code",
        "",
    ]
    out += [f"- {derived.line(d)}" for d in derived.rows] or ["- none"]
    if getattr(facts, "md_order", None):
        out += ["", "## The profile (profile.md, in its own order)"] + _md_profile(facts, note_chars)
    current = None if not getattr(facts, "md_order", None) else "__done__"
    entities = facts.entities.items() if current is None else []
    for (section, item), rows in entities:
        if section != current:
            part = rows[0].get("part") or ""
            out += ["", f"## {section}" + (f" — {part}" if part else ""), ""]
            current = section
        notes = [_clean(r["note"]) for r in rows]
        shared = notes[0] if notes and all(n == notes[0] for n in notes) and notes[0] else ""
        out.append(f"### {item or '(no item)'}" + (" {OWNER UNKNOWN}" if rows[0]["owner_unknown"] else ""))
        if shared:
            out.append(f"_note: {shared[:note_chars * 2]}_")
        prev = None
        for r, n in zip(rows, notes):
            line = facts.line(dict(r, note=""), with_note=False).replace(" {OWNER UNKNOWN}", "")
            if n and not shared and n != prev:
                line += f" — {n[:note_chars]}"
            prev = n
            out.append(f"- {line}")
    web = reference.get("web_checked")
    out += ["", "## Public reference values (typical market figures; illustrative only, say so when used)" +
            (f" — {web} refreshed by a web search on their stated date" if web else ""), ""]
    for rid, v in reference["values"].items():
        out.append(f"- {rid} = {v['value']} {v['unit']} — {v['label']}")
    for rule in reference.get("rules", []):
        out.append(f"- {rule['id']}: {rule['text']}")
    for b in tail_blocks:
        if b:
            out += ["", b]
    return "\n".join(out) + "\n"


def tokens_estimate(text):
    return len(text) // 4
