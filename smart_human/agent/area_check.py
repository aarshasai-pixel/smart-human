"""Check the area rules on one run folder, locally, with no model: steps 0-2 (start, run prep, area discovery).

    python -m smart_human.agent.area_check --folder <run folder> [--user <id>] [--json <out.json>]

The folder is a pipeline run folder (v3: n4/facts.jsonl, n6/facts.jsonl, n5/ledger.jsonl, n7/...; older layouts work too,
through the item lookups). Prints counts only: facts by outcome, the no-area share with and without unknown payees
against the 5% target, facts with no area by label, items by area, rules used. Example IDs (fact IDs) go to --json
only. No message text, name, amount or account number is printed or written, so the output can be shared.
The work folder is a temporary one and is deleted at the end.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from collections import Counter

from smart_human.agent.context import AgentConfig
from smart_human.agent.orchestrator import make_context, run_step
from smart_human.agent.steps import registry


def check(folder, user=None):
    user = user or os.path.basename(os.path.normpath(folder))
    tmp = tempfile.mkdtemp(prefix="area_check_")
    try:
        cfg = AgentConfig(runs=os.path.join(tmp, "runs"), shared=os.path.join(tmp, "shared"), memory=os.path.join(tmp, "memory"),
                          work=os.path.join(tmp, "work"), llm="none", assets_dir="")
        ctx = make_context(user, f"facts_v1:{folder}", cfg, llm=None)
        for n in (0, 1, 2):
            run_step(ctx, registry.by_ref(n))
        am = ctx.get("area_map.json") or {}
        rows = ctx.rows("fact_areas.jsonl")
        cov = am.get("fact_coverage") or {}
        return dict(
            folder_layout="v3 facts" if cov else "no fact rows (item lookups only)",
            rules_version=am.get("rules_version"), areas_version=am.get("areas_version"),
            facts={k: cov.get(k) for k in ("facts", "with_area", "no_area_on_purpose", "unknown_payee", "no_area",
                                          "pct_no_area", "pct_no_area_excluding_unknown_payee", "pct_no_area_of_facts_without_unknown_payee", "target_pct", "meets_target")} if cov else None,
            no_area_by_label=[dict(label=r["label"], n=r["n"]) for r in cov.get("no_area_by_label") or []],
            no_area_examples={r["label"]: r["examples"] for r in cov.get("no_area_by_label") or []},
            unknown_payee_examples=cov.get("unknown_payee_examples") or [],
            rules_used=len(cov.get("rule_hits") or {}), top_rules=list((cov.get("rule_hits") or {}).items())[:20],
            facts_by_step=dict(Counter(str(r.get("step")) for r in rows)),
            not_spent=sum(1 for r in rows if r.get("not_spent")),
            items=am.get("counts"),
            items_by_area={e["area"]: e["evidence_count"] for e in am.get("areas") or [] if e.get("evidence_count")},
            report=am.get("report"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--folder", required=True)
    ap.add_argument("--user")
    ap.add_argument("--json", help="write the full result (with example fact IDs) here")
    a = ap.parse_args(argv)
    out = check(a.folder, a.user)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    shown = {k: v for k, v in out.items() if k not in ("no_area_examples", "unknown_payee_examples")}
    print(json.dumps(shown, indent=1, default=str))
    f = out.get("facts") or {}
    return 0 if (f.get("meets_target") in (True, None)) else 2


if __name__ == "__main__":
    sys.exit(main())
