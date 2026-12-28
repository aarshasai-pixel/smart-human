"""Write the insights of one twin run to a local review file (real-person data: runs/ only, never the repo).

    python -m smart_human.agent.twin_insights --out runs/<twin-out>

It writes <twin-out>/insights.md: every finding with status, route, verdict, area, kind, depth, title, claims (with
their cited ids), money formula, action and the auditor's reason, sent findings first. The file holds personal data:
it refuses to write anywhere but under a git-ignored runs/ folder.
"""
import argparse
import os
import subprocess
import sys

from smart_human.agent.twin_report import _context_folder, _rows

ORDER = {"passed": 0, "proposed": 1, "held": 2, "removed": 3}


def _ignored(path):
    try:
        r = subprocess.run(["git", "check-ignore", "-q", path], capture_output=True)
        return r.returncode == 0
    except OSError:
        return False


def render(findings, context_id):
    def key(f):
        return (0 if f.get("route") == "send" else 1, ORDER.get(f.get("status"), 9), f.get("finding_id") or "")
    lines = [f"# Insights · {context_id}", "", "Local review copy. Holds personal data: keep it out of the repo and chat.", "",
             f"Findings: {len(findings)}", ""]
    for f in sorted(findings, key=key):
        v = f.get("verification") or {}
        money = f.get("money_at_stake") or {}
        action = f.get("action")
        action = action.get("text") if isinstance(action, dict) else action
        lines += [f"## {f.get('finding_id')}", "",
                  f"- status: {f.get('status')} ({f.get('status_reason') or ''})",
                  f"- route: {f.get('route') or ''}",
                  f"- verdict: {v.get('verdict') or ''}",
                  f"- area / kind / depth: {f.get('area')} / {f.get('kind')} / {f.get('depth')}",
                  f"- title: {f.get('title')}", "", "Claims:"]
        for i, c in enumerate(f.get("claims") or []):
            lines.append(f"- [{i}] {c.get('text')}  (cites: {', '.join(c.get('support') or [])})")
        if money.get("formula"):
            lines.append(f"\nMoney: {money.get('formula')} · {money.get('period') or ''} · {money.get('kind') or ''}")
        lines += ["", f"Action: {action or ''}"]
        if v.get("reason"):
            lines += ["", f"Audit reason: {v.get('reason')}"]
        if f.get("related"):
            lines += ["", f"Related: {', '.join(f.get('related'))}"]
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Write a twin run's insights to <out>/insights.md (local only).")
    ap.add_argument("--out", required=True, help="the twin --out folder, under runs/")
    a = ap.parse_args(argv)
    target = os.path.join(a.out, "insights.md")
    if "runs" not in os.path.normpath(a.out).split(os.sep) or not _ignored(target):
        print("refused: write insights only under a git-ignored runs/ folder", file=sys.stderr)
        return 2
    folder = _context_folder(a.out)
    findings = _rows(folder)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(render(findings, os.path.basename(folder)))
    print(f"wrote {target}: {len(findings)} findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
