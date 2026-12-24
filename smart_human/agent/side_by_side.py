"""Run sessions and cards on the same users and write counts only.

    python -m smart_human.agent.side_by_side --users TEST01,TEST02 --source-dir <folder> --out /tmp/sbs --llm mock

Stage users are not the default. Pass --users with stage ids only after the owner merges and redeploys.
Prints counts and user ids. No amounts, names or message text.
"""
import argparse
import json
import os
import sys

from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.orchestrator import run_user
from smart_human.agent.platform_twin import summarise


def _cfg(base, mode, out, user):
    from smart_human.agent.context import AgentConfig
    cfg = AgentConfig(runs=os.path.join(out, mode, user, "runs"), shared=os.path.join(out, mode, "shared"),
                      memory=os.path.join(out, mode, "memory"), work=os.path.join(out, "work"),
                      llm=base.llm, allow_real_users=base.allow_real_users)
    cfg.extra["investigator_mode"] = mode
    return cfg


def run_one(user, source, cfg, llm=None):
    ctx = run_user(user, source, cfg, llm=llm)
    row = summarise(ctx)
    row["user"] = user
    return row


def compare(users, source_for, out, llm_name="mock", script=None, allow_real_users=False):
    os.makedirs(out, exist_ok=True)
    from smart_human.agent.context import AgentConfig
    base = AgentConfig(llm=llm_name, allow_real_users=allow_real_users)
    rows = []
    for user in users:
        source = source_for(user)
        pair = {}
        for mode in ("sessions", "cards"):
            llm = None
            if llm_name == "mock":
                llm = MockProvider(script or {})
            pair[mode] = run_one(user, source, _cfg(base, mode, out, user), llm=llm)
        rows.append(dict(user=user, sessions=_counts(pair["sessions"]), cards=_counts(pair["cards"])))
    path = os.path.join(out, "side_by_side.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(dict(users=len(rows), rows=rows), fh, indent=1)
    return rows


def _counts(s):
    return dict(findings=s.get("findings"), ready=s.get("ready"), held=s.get("held"), removed=s.get("removed"),
                did_not_finish=s.get("did_not_finish"), send=s.get("send"), cards=s.get("cards"),
                coverage=s.get("coverage"), llm_calls=s.get("llm_calls"), llm_cost=s.get("llm_cost"),
                cached_share=s.get("cached_share"), investigator_mode=s.get("investigator_mode"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Side-by-side sessions vs cards; counts only.")
    ap.add_argument("--users", required=True, help="comma-separated user ids")
    ap.add_argument("--source-dir", help="folder with one facts_v1 subfolder per user")
    ap.add_argument("--source", help="source spec with {user}; used when --source-dir is omitted")
    ap.add_argument("--out", required=True)
    ap.add_argument("--llm", default="mock")
    ap.add_argument("--script")
    ap.add_argument("--allow-real-users", action="store_true")
    a = ap.parse_args(argv)
    users = [u.strip() for u in a.users.split(",") if u.strip()]
    script = json.load(open(a.script)) if a.script else {}

    def source_for(user):
        if a.source_dir:
            return f"facts_v1:{os.path.join(a.source_dir, user)}"
        if a.source:
            return a.source.replace("{user}", user)
        raise SystemExit("pass --source-dir or --source")

    rows = compare(users, source_for, a.out, llm_name=a.llm, script=script, allow_real_users=a.allow_real_users)
    print(json.dumps(dict(users=len(rows), rows=rows), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
