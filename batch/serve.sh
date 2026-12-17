#!/bin/sh
# Starts one of the two APIs (the image's command). SH_SERVICE=facts | profile (default profile).
#   facts    POST /v1/facts, GET /v1/facts/<batch_id>: one process; its worker threads run the facts job (SH_FACTS_SLOTS)
#   profile  POST /v1/profile (called by Cloud Tasks): SH_PROFILE_WORKERS processes x 2 threads
set -e
case "${SH_SERVICE:-profile}" in
  facts)   exec gunicorn --chdir batch -b ":${PORT:-8080}" -w 1 --threads 4 --timeout 120 facts_api:app ;;
  profile) exec gunicorn --chdir batch -b ":${PORT:-8080}" -w "${SH_PROFILE_WORKERS:-2}" --threads 2 --timeout 1800 profile_api:app ;;
  *) echo "SH_SERVICE must be facts or profile" >&2; exit 2 ;;
esac
