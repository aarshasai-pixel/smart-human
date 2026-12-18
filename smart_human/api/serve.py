"""The image's command: checks the settings, then starts one of the two APIs under gunicorn.

    python -m smart_human.api.serve          APP_ENV=staging|prod  APP_SERVICE=facts|profile

  facts    POST /v1/facts, GET /v1/facts/<batch_id>: one process; its worker threads run the facts jobs
           (config [facts] slots), each job in its own process
  profile  POST /v1/profile (called by Cloud Tasks): config [profile] workers processes x 2 threads

A required setting that is missing stops the start (exit 78) with the missing names, so a misconfigured deploy fails
at rollout instead of on the first user. A config file that does not parse, or has an unknown key, stops it too.
"""
import os
import sys

from smart_human.config import ConfigError, settings

EX_CONFIG = 78


def main():
    try:
        s = settings()
    except (ConfigError, OSError, ValueError) as e:
        print(f"smart-human: not starting, bad config: {e}", file=sys.stderr, flush=True)
        sys.exit(EX_CONFIG)
    miss = s.missing(s.service)
    if miss:
        print(f"smart-human {s.service}: not starting, missing settings: {', '.join(miss)}", file=sys.stderr, flush=True)
        sys.exit(EX_CONFIG)
    os.makedirs(s.work, exist_ok=True)
    common = ["gunicorn", "-b", f":{s.port}", "--graceful-timeout", "30", "--no-control-socket"]
    if s.service == "facts":
        argv = common + ["-w", "1", "--threads", "4", "--timeout", "120", "smart_human.api.facts:app"]
    else:
        argv = common + ["-w", str(s.profile_workers), "--threads", "2", "--timeout", "1800",
                         "smart_human.api.profile:app"]
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main()
