"""Step 4 · Checkers (spec "exists, extended", not written). The interface and registry only: a Checker reads the data
through the tools and returns CheckerFindings with chk: IDs; the investigator sees them as triggers and may cite them.
No checker is ported yet (where the existing ones live is open), so the list is empty and the step says so."""
from dataclasses import dataclass, field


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


CHECKERS = []   # add Checker subclasses here


def run(ctx):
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
    return dict(status="done" if CHECKERS else "not_built", note="" if CHECKERS else "no checkers ported yet", findings=len(out))
