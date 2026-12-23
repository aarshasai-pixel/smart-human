"""Step 3 · Who is this about (spec not written; BUILD_PLAN §7). Code-only first version:
an account number (last 4) owned in the N5 account registry -> holder (SELF) or family (H1...); a ledger row's owner the
same way; credit-report and app items -> holder (rules holder_sources); everything else unknown. Written back to T1 `person`; per-area counts as AreaMap person_tags.
Rules: assets/person_rules.json."""
import re
from collections import Counter, defaultdict


def person_of(code, rules):
    if not code:
        return None
    if code in rules["owner_codes"]:
        return rules["owner_codes"][code]
    if any(str(code).startswith(p) for p in rules["family_code_prefixes"]):
        return "family"
    return None


def run(ctx):
    rules = ctx.assets.json("person_rules.json")
    owners = {}
    for k, a in (ctx.source.accounts() or {}).items():
        p = person_of(a.get("owner"), rules)
        if p and a.get("last4"):
            owners[str(a["last4"])] = p
    rx = [re.compile(p, re.I) for p in rules["last4_patterns"]]
    by_msg = {}
    for r in ctx.source.ledger():
        p = person_of(r.get("owner"), rules)
        if p:
            for m in r.get("message_ids") or []:
                by_msg[m] = p
    mapping = {}
    holder_sources = set(rules.get("holder_sources") or [])
    for iid, text in ctx.t1.db.execute("select id, text from items"):
        p = by_msg.get(iid)
        if not p:
            found = {owners[m.group(1)] for x in rx for m in x.finditer(text or "") if m.group(1) in owners}
            p = found.pop() if len(found) == 1 else None
        if not p and iid.split(":", 1)[0] in holder_sources:
            p = "holder"
        if p:
            mapping[iid] = p
    ctx.t1.set_person(mapping)
    am = ctx.get("area_map.json")
    if am:
        tags = defaultdict(Counter)
        for iid, area, person in ctx.t1.db.execute("select a.id, a.area, i.person from item_area a join items i on i.id = a.id"):
            tags[area][person] += 1
        for e in am["areas"]:
            e["person_tags"] = dict(tags.get(e["area"], {}))
        ctx.put("area_map.json", am)
    c = Counter(mapping.values())
    ctx.trace.event(tool="step:person", tagged=dict(c), accounts=len(owners))
    return dict(status="done", note=", ".join(f"{k} {v}" for k, v in sorted(c.items())) + " items tagged; the rest unknown")
