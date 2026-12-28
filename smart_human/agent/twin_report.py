"""Counts-only report of one platform twin run: cost, time, coverage, card outcomes, duplicates, routing.

    python -m smart_human.agent.twin_report --out runs/<twin-out>            print JSON
    python -m smart_human.agent.twin_report --out runs/<new> --base runs/<old>  also the change against a base run

It reads twin_log.jsonl and the context folder under <out>/runs/<user>/<context>/. It prints counts, ids of stages and
error codes only: never a claim, a title, an amount or any profile text, so the output can go in a PR.
"""
import argparse
import glob
import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime


def _load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _rows(folder):
    """findings.jsonl or findings.jsonl.d/*.json, latest version of each finding."""
    out = {}
    path = os.path.join(folder, "findings.jsonl")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    r = json.loads(line)
                    out[r.get("finding_id")] = r
    for p in sorted(glob.glob(os.path.join(folder, "findings.jsonl.d", "*.json"))):
        r = _load(p) or {}
        if r.get("finding_id"):
            out[r["finding_id"]] = r
    return list(out.values())


def _context_folder(out_dir):
    cands = [p for p in glob.glob(os.path.join(out_dir, "runs", "*", "r*")) if os.path.isdir(p)]
    return max(cands, key=os.path.getmtime) if cands else ""


def _words(text):
    return {w for w in re.findall(r"[a-z]+", (text or "").lower()) if len(w) > 2}


def _jac(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def duplicate_pairs(findings, cut=0.7):
    """Pairs of live findings whose titles share most words, or whose claim text is the same."""
    live = [f for f in findings if f.get("status") not in ("removed",)]
    pairs = 0
    for i, a in enumerate(live):
        ca = " ".join(c.get("text") or "" for c in a.get("claims") or [])
        for b in live[i + 1:]:
            cb = " ".join(c.get("text") or "" for c in b.get("claims") or [])
            if (ca and ca == cb) or _jac(_words(a.get("title")), _words(b.get("title"))) >= cut:
                pairs += 1
    return pairs


def report(out_dir):
    log = []
    with open(os.path.join(out_dir, "twin_log.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                try:
                    log.append(json.loads(line))
                except ValueError:
                    pass
    times = [datetime.fromisoformat(r["at"]) for r in log if r.get("at")]
    wall = (max(times) - min(times)).total_seconds() if times else 0
    by_role = defaultdict(lambda: dict(calls=0, tokens=0, cost=0.0, model_seconds=0.0))
    per_request = defaultdict(lambda: dict(tokens=0, cost=0.0, calls=0))
    for r in log:
        if r.get("kind") != "model":
            continue
        role = r.get("role") or "?"
        by_role[role]["calls"] += 1
        by_role[role]["tokens"] += int(r.get("tokens") or 0)
        by_role[role]["cost"] += float(r.get("cost") or 0)
        by_role[role]["model_seconds"] += float(r.get("duration") or 0)
        if r.get("request"):
            pr = per_request[r["request"]]
            pr["tokens"] += int(r.get("tokens") or 0)
            pr["cost"] += float(r.get("cost") or 0)
            pr["calls"] += 1
    for v in by_role.values():
        v["cost"] = round(v["cost"], 4)
        v["model_seconds"] = round(v["model_seconds"])
    intents = Counter(r.get("intent") for r in log if r.get("kind") == "intent")
    tool_errors = Counter((r.get("role"), r.get("tool"), r.get("error")) for r in log
                          if r.get("kind") == "tool" and r.get("error"))
    problem_codes = Counter(c for r in log for c in r.get("problem_codes") or [])
    agent_ends = Counter((r.get("step", "")[:2], r.get("outcome"), bool(r.get("submitted")), r.get("reason"))
                         for r in log if r.get("kind") == "agent_end")
    card_cost = [v for k, v in per_request.items() if ":card-" in k]

    folder = _context_folder(out_dir)
    run = _load(os.path.join(folder, "run.json"), {}) or {}
    findings = _rows(folder)
    get = lambda name: _load(os.path.join(folder, name), {}) or {}
    catalogue = (_load(os.path.join(os.path.dirname(__file__), "assets", "catalogue.json"), {}) or {}).get("entries") or []
    sweep = get("cards/sweep.json").get("items") or []
    spec = get("cards/specialists.json").get("by_group") or {}
    gap = get("cards/gap.json")
    leads = _load(os.path.join(folder, "checker_findings.json"), []) or []
    answers = get("cards/answers.json")
    built = [c for k in ("cards/built.json", "cards/gap_built.json", "cards/fill_built.json")
             for c in (get(k).get("cards") or [])]
    reasons = Counter(re.sub(r"\b(h|a|k|n|s|f|i)\d{3}\b", "<id>", d.get("reason") or "").split(":")[0] + (
        ": " + (d.get("reason") or "").split(": ", 1)[1] if ": " in (d.get("reason") or "") else "")
        for d in run.get("didnt_finish") or [])
    out = dict(
        context_id=os.path.basename(folder),
        wall_seconds=round(wall),
        cost=round(sum(v["cost"] for v in by_role.values()), 4),
        tokens=sum(v["tokens"] for v in by_role.values()),
        by_role=dict(by_role),
        intents=dict(intents),
        cards=dict(built=len(built), by_group=dict(Counter(c.get("group") for c in built)),
                   answered=len(answers), answers=dict(Counter((a or {}).get("answer") for a in answers.values())),
                   avg_cost=round(sum(c["cost"] for c in card_cost) / len(card_cost), 5) if card_cost else 0,
                   avg_model_calls=round(sum(c["calls"] for c in card_cost) / len(card_cost), 2) if card_cost else 0),
        coverage=dict(catalogue_answered=len({i.get("catalogue_id") for i in sweep if i.get("catalogue_id")}),
                      catalogue_total=len(catalogue),
                      sweep_parts_stored=len(glob.glob(os.path.join(folder, "cards", "sweep", "*.json"))),
                      hunches_screened=sum(min(int((g or {}).get("screen") or 0), int((g or {}).get("library") or 0))
                                           for g in spec.values()),
                      hunches_served=sum(int((g or {}).get("library") or 0) for g in spec.values()),
                      specialist_groups=len(spec),
                      v1_leads=len(leads),
                      v1_accounted=len({x.get("v1") for k in ("v1_covered", "v1_not_used") for x in gap.get(k) or []
                                        if isinstance(x, dict)} & {lead.get("id") for lead in leads}),
                      coverage_rows=len(glob.glob(os.path.join(folder, "coverage.jsonl.d", "*.json")))),
        findings=dict(total=len(findings), by_status=dict(Counter(f.get("status") for f in findings)),
                      by_route=dict(Counter(f.get("route") or "" for f in findings)),
                      by_depth=dict(Counter(f.get("depth") for f in findings)),
                      areas=len({f.get("area") for f in findings}),
                      unmapped=sum(1 for f in findings if f.get("area") in ("unmapped", None, "")),
                      duplicate_pairs=duplicate_pairs(findings),
                      audited=sum(1 for f in findings if f.get("verification")),
                      verdicts=dict(Counter((f.get("verification") or {}).get("verdict") for f in findings
                                            if f.get("verification")))),
        depth=depth_report(folder, findings),
        didnt_finish=dict(total=len(run.get("didnt_finish") or []), by_reason=dict(reasons.most_common(20))),
        tool_errors={f"{k[0]}|{k[1]}|{k[2]}": v for k, v in tool_errors.most_common(20)},
        t6_problem_codes=dict(problem_codes.most_common(15)),
        agent_ends={f"{k[0]}|{k[1]}|submitted={k[2]}|{k[3]}": v for k, v in agent_ends.most_common(20)},
        model_turns=dict(empty=sum(1 for r in log if r.get("kind") == "model" and r.get("empty")),
                         by_finish=dict(Counter(r.get("finish") or "" for r in log if r.get("kind") == "model")),
                         empty_by_role=dict(Counter(r.get("role") for r in log if r.get("kind") == "model" and r.get("empty")))),
        handins=dict(Counter("error:" + str(r.get("error")) if r.get("error") else "ok"
                             for r in log if r.get("kind") == "tool" and r.get("tool") == "cards_submit"
                             and r.get("role") == "tool")),
        review_queued=intents.get("insight_review", 0) > 0,
        request_errors=sum(1 for r in log if r.get("kind") == "request_error"),
        run_status=run.get("status"),
    )
    return out


PERSONAL = re.compile(r"\b(f\d{4}[a-z]?|d\d{3}|w\d{3}|r_\w+|sms:|email:|bureau:|doc:)|\d[\d,]*(?:\.\d+)?|"
                      r"(?:\.\.|XX|xx)\w{4}\b")


class _FolderCtx:
    def __init__(self, folder):
        self.folder = folder

    def get(self, name, default=None):
        return _load(os.path.join(self.folder, name), default)


def depth_report(folder, findings):
    """How deep and how personal the live findings are (counts only): topics covered, findings priced, with an aha,
    steps in the person's own figures, steps that hand a records check to the person, stale cited values."""
    from smart_human.agent.tools.t6_propose import checks as C
    live = [f for f in findings if f.get("status") not in ("removed",)]
    fields = _load(os.path.join(folder, "cards", "finding_fields.json"), {}) or {}
    area_map = _load(os.path.join(folder, "area_map.json"), {}) or {}
    signal = {e.get("area") for e in area_map.get("areas") or [] if e.get("status") == "has_signal" or e.get("has_signal")}
    cov = set()
    for p in glob.glob(os.path.join(folder, "coverage.jsonl.d", "*.json")):
        row = _load(p, {}) or {}
        if row.get("area"):
            cov.add(row["area"])
    with_finding = {f.get("area") for f in live}
    steps = [s for f in live for s in C._steps(f)]
    ctx = _FolderCtx(folder)
    loops = [(_load(p, {}) or {}) for p in glob.glob(os.path.join(folder, "cards", "loops", "*.json"))]
    yes = [x for x in loops if str(x.get("answer") or "").lower() in ("yes", "uncertain")]
    return dict(
        live=len(live),
        d3_or_deeper=sum(1 for f in live if f.get("depth") in ("D3", "D4")),
        d4=sum(1 for f in live if f.get("depth") == "D4"),
        priced=sum(1 for f in live if (f.get("money_at_stake") or {}).get("formula") or f.get("money_formula")),
        with_aha=sum(1 for f in live if (fields.get(f.get("finding_id")) or {}).get("aha")),
        signal_areas=len(signal),
        signal_areas_with_live_finding=len(signal & with_finding),
        signal_areas_covered=len(signal & (with_finding | cov)),
        steps=len(steps),
        steps_personal=sum(1 for s in steps if PERSONAL.search(re.sub(r"^\s*\d+[.)]\s*", "", s))),
        findings_handing_off_checks=sum(1 for f in live if C.c19_handoff(None, f)),
        findings_with_stale_values=sum(1 for f in live if any(n["newer"] not in C._cited_ids(f)
                                                             for n in C.newer_values(ctx, C._cited_ids(f)))),
        own_questions_per_yes_card=round(sum(len(x.get("own_questions") or []) for x in yes) / len(yes), 2) if yes else 0,
    )


def delta(new, base):
    def flat(d, prefix=""):
        out = {}
        for k, v in d.items():
            if isinstance(v, dict):
                out.update(flat(v, f"{prefix}{k}."))
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                out[f"{prefix}{k}"] = v
        return out
    a, b = flat(new), flat(base)
    return {k: dict(base=b.get(k), new=a.get(k)) for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Counts-only report of a platform twin run.")
    ap.add_argument("--out", required=True, help="the twin --out folder")
    ap.add_argument("--base", help="an earlier twin --out folder to compare with")
    a = ap.parse_args(argv)
    rep = report(a.out)
    if a.base:
        rep = dict(new=rep, change=delta(rep, report(a.base)))
    print(json.dumps(rep, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
