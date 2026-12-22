"""Step 15 · Close (00_SYSTEM §3, A8). Every finding ends held, removed or sent, or is listed in didnt_finish with the
reason; cost and tokens per step from the trace; the run record is closed."""
from collections import defaultdict
from datetime import datetime, timezone

from smart_human.agent.model.objects import END_STATUSES


def run(ctx):
    open_ = [f for f in ctx.rows("findings.jsonl") if f.get("status") not in END_STATUSES]
    have = {d.get("item") for d in ctx.run.didnt_finish}
    not_built = [s["step"] for s in ctx.run.steps if s.get("status") in ("not_built", "blocked", "skipped")]
    for f in open_:
        if f["finding_id"] not in have:
            ctx.run.didnt_finish.append(dict(item=f["finding_id"], reason=f"status {f.get('status')}: steps after the investigator not built "
                                                                               f"({', '.join(not_built) or 'none'})"))
    totals = defaultdict(lambda: dict(tokens=0, cost=0.0, calls=0))
    for e in ctx.trace.read():
        t = totals[e["step"]]
        t["tokens"] += e.get("tokens", 0)
        t["cost"] = round(t["cost"] + e.get("cost", 0.0), 6)
        t["calls"] += 1
    ctx.put("costs.json", dict(totals))
    ctx.run.ended_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if ctx.run.status == "running":
        ctx.run.status = "done"
    n = len(ctx.rows("findings.jsonl"))
    return dict(status="done", note=f"{n} findings; {len(ctx.run.didnt_finish)} on didnt_finish (A8)", findings=n)
