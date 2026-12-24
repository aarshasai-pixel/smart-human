"""v1 rule checks as leads, plus the public-reference overlay.

ideas.topics_held is not in this repo (it was never committed on the source branch), so the public-rules
filter is left out. Checks still run on the dossier facts.
"""
import json
import os

from smart_human.agent.dossier.rule_checks import evaluate


def v1_checks(md_path, today, facts=None):
    """(checks, error). checks: [{id, check, title, entity, says, money, move, support}]."""
    try:
        if facts is None:
            from smart_human.agent.dossier.md_facts import load_md
            facts = load_md(md_path)
        hunches = []
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(here, "assets", "hunches_v1.json")
        if os.path.exists(path):
            hunches = json.load(open(path, encoding="utf-8")).get("hunches") or []
        hits = evaluate(facts, hunches, today)
        out = []
        for i, d in enumerate(hits, 1):
            out.append({"id": f"v{i:02d}", "check": d.get("hunch_id"), "title": d.get("title"),
                        "entity": d.get("entity"), "says": d.get("says") or "",
                        "money": d.get("money") or "", "move": d.get("move") or "",
                        "support": d.get("support") or []})
        return out, None
    except Exception as exc:  # context only: never stop the run
        return [], f"{type(exc).__name__}: {str(exc)[:200]}"


def checks_block(checks):
    lines = ["## Checks code ran (rule engine; each one FIRED on this profile)",
             "Each is a lead found by code from the same profile. Cite this profile's f#### / d### ids, not these v-ids.",
             ""]
    if not checks:
        return "\n".join(lines + ["- none fired"]) + "\n"
    for c in checks:
        bits = [f"- {c['id']} [{c['check']}] {c['title']}"]
        if c.get("entity"):
            bits.append(f"on {c['entity']}")
        if c.get("says"):
            bits.append(f"— {c['says'][:400]}")
        if c.get("move"):
            bits.append(f"· usual move: {c['move']}")
        lines.append(" ".join(bits))
    return "\n".join(lines) + "\n"


def overlay_reference(reference, path):
    """Values from a web search replace the placeholders, labelled with their date and named source."""
    try:
        web = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return reference, 0
    ref = json.loads(json.dumps(reference))
    n = 0
    for rid, v in (web.get("values") or {}).items():
        if rid in ref.get("values", {}) and isinstance(v.get("value"), (int, float)):
            old = ref["values"][rid]
            old["placeholder_was"] = old["value"]
            old["value"] = v["value"]
            src = v.get("source") or "source not named"
            old["label"] = f"{old['label']} (web search {v.get('as_of') or web.get('searched_on')}; {src})"
            n += 1
    ref["web_checked"] = n
    return ref, n
