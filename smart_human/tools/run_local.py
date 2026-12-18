"""Run the pipeline locally for a few users, without the HTTP services: the facts job, then each user's profile.

  python -m smart_human.tools.run_local --batch-id B --users U1,U2 --as-of YYYY-MM-DD
         (--collect | --inputs <folder or gs:// prefix holding <uid>/ input folders>)
         [--received YYYY-MM-DD] [--llm --max-usd 5] [--from n5_ledger] [--to n8_loans] [--redo] [--no-profile]

Settings come from the environment as for the services (config.py). For a run on your machine without Google
services: SH_BACKEND=sqlite SH_SQLITE=run.db SH_BLOBS=<folder> SH_PROFILES=dir:<folder> SH_ENQUEUE=none, and load the
libraries once with python -m smart_human.tools.seed_library --src . (same settings).
"""
import argparse
import json

from smart_human.config import settings
from smart_human.jobs.facts_job import FactsJob, FactsRequest
from smart_human.jobs.profile_job import build
from smart_human.pipeline.registry import FACT_STAGES
from smart_human.storage.sinks import profile_sink
from smart_human.storage.store import open_blobs, open_store


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch-id", required=True)
    ap.add_argument("--users", required=True, help="comma-separated user ids")
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--received")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--collect", action="store_true", help="collect raw data from the sources (SMS table, app APIs)")
    src.add_argument("--inputs", help="folder or gs:// prefix holding <uid>/ input folders already in N1 layout")
    ap.add_argument("--emails", default="")
    ap.add_argument("--unlocked", default="")
    ap.add_argument("--sms-start")
    ap.add_argument("--sms-end")
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--max-usd", type=float, default=5.0)
    ap.add_argument("--from", dest="from_stage", default=FACT_STAGES[0], choices=FACT_STAGES)
    ap.add_argument("--to", dest="to_stage", default=FACT_STAGES[-1], choices=FACT_STAGES)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--no-profile", action="store_true", help="facts only")
    a = ap.parse_args()
    s = settings()
    users = [u.strip() for u in a.users.split(",") if u.strip()]
    store, blobs = open_store(s), open_blobs(s.blobs)
    req = FactsRequest(batch_id=a.batch_id, users=users, as_of=a.as_of, received=a.received, llm=a.llm, max_usd=a.max_usd,
                       collect=a.collect, inputs=a.inputs or "", emails=a.emails, unlocked=a.unlocked,
                       sms_start=a.sms_start, sms_end=a.sms_end, from_stage=a.from_stage, to_stage=a.to_stage, redo=a.redo)
    FactsJob(s, req, store=store, blobs=blobs).run()
    if a.no_profile:
        return
    sink = profile_sink(s.profiles, s.profile_collection)
    for u in users:
        print(json.dumps(build(store, blobs, sink, a.batch_id, u, a.as_of, work=s.work, timeout=s.profile_timeout, settings=s)), flush=True)


if __name__ == "__main__":
    main()
