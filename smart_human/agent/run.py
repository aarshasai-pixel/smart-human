"""CLI for one deep run.

    python -m smart_human.agent.run --user TEST01 --source facts_v1:<folder> [--llm mock|gemini|none] [--script mock.json]
                                    [--cutoff 2026-11-04] [--assets <folder>] [--from <step>] [--resume <run_id>]

Settings come from the environment config ([agent] in smart_human/config/<APP_ENV>.toml) when it loads; flags override.
Prints the run summary: steps, findings, didn't finish, placeholders in use. No personal data is printed.
"""
import argparse
import json
import sys

from smart_human.agent.context import AgentConfig
from smart_human.agent.orchestrator import run_user


def config(args):
    over = dict(llm=args.llm, llm_script=args.script, assets_dir=args.assets, runs=args.runs, shared=args.shared, memory=args.memory)
    try:
        from smart_human.config import Settings
        cfg = AgentConfig.from_settings(Settings.load(), **over)
    except Exception:  # no config file for this environment: defaults
        cfg = AgentConfig(**{k: v for k, v in over.items() if v is not None})
    if args.cutoff:
        cfg.extra["cutoff"] = args.cutoff
    if args.allow_real_users:
        cfg.allow_real_users = True
    if args.investigator_mode:
        cfg.extra["investigator_mode"] = args.investigator_mode
    return cfg


def model_usage(events):
    """Model calls per step and role: calls, input / cached / output / thinking tokens, cost. Counts only."""
    out, tot = {}, dict(calls=0, input=0, cached=0, output=0, thoughts=0, tokens=0, cost=0.0)
    for e in events:
        tool = e.get("tool") or ""
        if not (tool.startswith("llm:") or tool == "t4_search") or e.get("error"):
            continue
        u = (e.get("detail") or {}).get("usage") or {}
        row = out.setdefault(f"{e.get('step')} {tool}", dict(calls=0, input=0, cached=0, output=0, thoughts=0, tokens=0, cost=0.0))
        for t in (row, tot):
            t["calls"] += 1
            for k in ("input", "cached", "output", "thoughts"):
                t[k] += int(u.get(k) or 0)
            t["tokens"] += int(e.get("tokens") or 0)
            t["cost"] = round(t["cost"] + float(e.get("cost") or 0), 4)
    return dict(by_step=out, total=tot)


def summary(ctx):
    r = ctx.run
    return dict(run_id=r.run_id, user=r.user_id, status=r.status, data_cutoff=r.data_cutoff, send_date=r.send_date,
                steps=[f"{s['n']:>2} {s['step']:15} {s['status']:10} {s['note'][:90]}" for s in sorted(r.steps, key=lambda s: s["n"])],
                findings=len(ctx.rows("findings.jsonl")), coverage=len(ctx.rows("coverage.jsonl")),
                didnt_finish=r.didnt_finish, missing_sources=[m["text"] for m in r.missing_sources],
                placeholders=[p["file"] for p in r.placeholders], run_folder=ctx.key(""),
                model_usage=model_usage(ctx.trace.read()) if ctx.trace else None)


def main(argv=None):
    p = argparse.ArgumentParser(prog="smart_human.agent.run", description="Run the insight agent (deep run) for one user.")
    p.add_argument("--user", required=True)
    p.add_argument("--source", required=True, help="facts_v1:<user run folder>")
    p.add_argument("--llm", choices=("mock", "gemini", "none"))
    p.add_argument("--script", help="mock LLM script (JSON)")
    p.add_argument("--cutoff", help="override the data cut-off (YYYY-MM-DD)")
    p.add_argument("--assets", help="folder of asset overrides")
    p.add_argument("--runs"), p.add_argument("--shared"), p.add_argument("--memory")
    p.add_argument("--from", dest="from_step", help="start at this step (with --resume)")
    p.add_argument("--resume", help="run id to resume")
    p.add_argument("--investigator-mode", choices=("sessions", "single", "cards"),
                   help="sessions: one conversation per area group (default); single: the old one-conversation run; cards: the cards engine")
    p.add_argument("--allow-real-users", action="store_true", help="let a real LLM see a real user's (masked) data")
    a = p.parse_args(argv)
    cfg = config(a)
    ctx = run_user(a.user, a.source, cfg, from_step=a.from_step, resume_run_id=a.resume)
    print(json.dumps(summary(ctx), indent=1, ensure_ascii=False))
    return 0 if ctx.run.status == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
