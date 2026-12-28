"""Step 4 · Checkers. In sessions mode the list stays empty (same as before). In cards mode the v1-style
rule checks run on the dossier facts; each hit is a lead with chk: IDs, not a finding."""
from dataclasses import dataclass, field

from smart_human.agent.dossier.prepare import investigator_mode, load_run
from smart_human.agent.dossier.rule_checks import evaluate


@dataclass
class CheckerFinding:
    id: str                  # chk:<run>/<n>
    checker: str
    area: str
    text: str
    support: list = field(default_factory=list)
    as_of: str = ""
    numbers: dict = field(default_factory=dict)


class Checker:
    name = ""
    version = ""

    def run(self, ctx):
        """-> [CheckerFinding] (use ctx.counter.next("chk") for IDs)."""
        raise NotImplementedError


CHECKERS = []   # sessions mode: no checkers ported (unchanged)


def _area_for(hunch, hunches):
    for h in hunches:
        if h.get("id") == hunch:
            return h.get("area") or "unmapped"
    return "unmapped"


def run(ctx):
    if investigator_mode(ctx) not in ("cards", "platform_cards"):
        out = []
        for cls in CHECKERS:
            out += [f.__dict__ for f in cls().run(ctx)]
        ctx.put("checker_findings.json", out)
        am = ctx.get("area_map.json")
        if am:
            for e in am["areas"]:
                e["checker_findings"] = [f["id"] for f in out if f["area"] == e["area"]]
            ctx.put("area_map.json", am)
        ctx.trace.event(tool="step:checkers", checkers=[c.name for c in CHECKERS], findings=len(out))
        return dict(status="done" if CHECKERS else "not_built", note="" if CHECKERS else "no checkers ported yet",
                    findings=len(out))

    dossier = load_run(ctx)
    hunches = (ctx.assets.json("hunches_v1.json") or {}).get("hunches") or []
    facts = dossier["facts"] if dossier else None
    leads = evaluate(facts, hunches, ctx.run.data_cutoff) if facts else []
    out = []
    for lead in leads:
        cid = ctx.counter.next("chk")
        rec = CheckerFinding(id=cid, checker=lead.get("hunch_id") or "rule", area=_area_for(lead.get("hunch_id"), hunches),
                             text=lead.get("title") or "", support=lead.get("support") or [],
                             as_of=ctx.run.data_cutoff or "")
        out.append(rec.__dict__)
    ctx.put("checker_findings.json", out)
    am = ctx.get("area_map.json")
    if am:
        for e in am["areas"]:
            e["checker_findings"] = [f["id"] for f in out if f["area"] == e["area"]]
        ctx.put("area_map.json", am)
    ctx.trace.event(tool="step:checkers", checkers=["dossier_rules"], findings=len(out))
    return dict(status="done", note=f"{len(out)} rule-check lead(s)", findings=len(out))
