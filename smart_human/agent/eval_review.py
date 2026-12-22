"""A review sheet for one finished run, to compare by hand with an expert baseline (e.g. the blind Opus baseline of a
dev user). It reads only the run folder and writes one Markdown file; it never reads the baseline and sends nothing anywhere.

    python -m smart_human.agent.eval_review --run <runs>/<user>/<context_id> --out <local file outside the repo>

For a real user the run folder and the sheet hold personal data: keep both local, never in git or a shared drive.

The sheet has:
  1. every finding: id, area, depth, kind, status and verdict, title, money at stake and the calc behind it;
  2. automatic flags for the error types seen before:
     - money_x12        a yearly money_at_stake from a calc that is not per-month or per-year (a multi-month total × 12);
     - spend_as_saving  a saving-type finding (avoid, switch, claim ...) whose money_at_stake is a plain total (sum_evidence, fees_total);
     - no_calc          money_at_stake with no calc: source;
     - stale_today      a claim older than 60 days at send with no hedge word in its text;
  3. a table to fill in: baseline item -> found / partly / missed, and the finding IDs that cover it.
"""
import argparse
import glob
import json
import os
from datetime import date

PER_PERIOD_CALCS = {"yearly_from_window", "rate_cut_saving", "interest_saved_by_prepaying", "yearly_saving_switching",
                    "sweep_fd_gain", "money_at_stake", "short_loan_cost", "plan_cost_per_28_days", "payoff_amount"}
TOTAL_CALCS = {"sum_evidence", "fees_total"}
SAVING_KINDS = {"avoid", "switch", "use_existing", "claim", "entitlement", "protect", "plan"}   # a saving offered, not a cost shown
HEDGES = ("as of", "as on", "if you haven't", "if you have not", "on ", "in ")


def _rows(path):
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()] if os.path.exists(path) else []


def _calc(run, cid):
    n = str(cid).rsplit("/", 1)[-1]
    p = os.path.join(run, "calc", f"{n}.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}


def flags(run, f, send_date):
    out = []
    m = f.get("money_at_stake") or {}
    src = str(m.get("source") or "")
    if m:
        if not src.startswith("calc:"):
            out.append("no_calc")
        else:
            c = _calc(run, src).get("calculator", "")
            if m.get("period") == "year" and c and c not in PER_PERIOD_CALCS:
                out.append(f"money_x12 ({c})")
            if c in TOTAL_CALCS and (f.get("kind") or "") in SAVING_KINDS:
                out.append(f"spend_as_saving ({c}, kind {f.get('kind')})")
    for cl in f.get("claims") or []:
        try:
            age = (date.fromisoformat(send_date) - date.fromisoformat(str(cl.get("as_of"))[:10])).days
        except ValueError:
            continue
        if age > 60 and not any(h in (cl.get("text") or "").lower() for h in HEDGES):
            out.append(f"stale_today ({age} days)")
            break
    return out


def sheet(run):
    rj = json.load(open(os.path.join(run, "run.json"), encoding="utf-8"))
    send = rj.get("send_date") or rj.get("data_cutoff") or date.today().isoformat()
    finds = _rows(os.path.join(run, "findings.jsonl"))
    lines = [f"# Review sheet · {rj.get('run_id', '')}", "",
             f"Cut-off {rj.get('data_cutoff')} · send {send} · {len(finds)} findings. Local only: this file may hold personal data.", "",
             "## Findings", "",
             "| id | area | depth | kind | status / verdict | title | money at stake | flags |", "|---|---|---|---|---|---|---|---|"]
    counts = {}
    for f in finds:
        fl = flags(run, f, send)
        for x in fl:
            counts[x.split(" ")[0]] = counts.get(x.split(" ")[0], 0) + 1
        m = f.get("money_at_stake") or {}
        money = f"{m.get('amount')} / {m.get('period')} ({m.get('source')})" if m else ""
        verdict = (f.get("verification") or {}).get("verdict", "")
        title = str(f.get("title") or "").replace("|", "/")
        lines.append(f"| {f.get('finding_id')} | {f.get('area')} | {f.get('depth')} | {f.get('kind')} | {f.get('status')} / {verdict} "
                     f"| {title} | {money} | {', '.join(fl)} |")
    lines += ["", "## Flags", "", json.dumps(counts) if counts else "none", "",
              "## Against the baseline (fill in by hand, baseline open beside this file)", "",
              "| baseline item | high value? | found / partly / missed | finding IDs | note |", "|---|---|---|---|---|"]
    lines += ["|  |  |  |  |  |"] * 14
    lines += ["", "Also mark each sent or passed finding: correct / partly wrong / wrong, with the reason."]
    return "\n".join(lines) + "\n", counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", required=True, help="a run folder: <runs>/<user>/<context_id> (a local copy for gs:// runs)")
    ap.add_argument("--out", required=True, help="the sheet to write; keep it outside the repo for a real user")
    a = ap.parse_args(argv)
    if not glob.glob(os.path.join(a.run, "run.json")):
        raise SystemExit(f"no run.json in {a.run}")
    text, counts = sheet(a.run)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    open(a.out, "w", encoding="utf-8").write(text)
    print(a.out, counts or "no flags")


if __name__ == "__main__":
    main()
