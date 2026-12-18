#!/bin/sh
# Starts one of the two APIs (the image's command). SH_SERVICE=facts | profile (default profile).
#   facts    POST /v1/facts, GET /v1/facts/<batch_id>: one process; its worker threads run the facts job (SH_FACTS_SLOTS)
#   profile  POST /v1/profile (called by Cloud Tasks): SH_PROFILE_WORKERS processes x 2 threads
# Before starting, it checks that the settings the service needs are present, and refuses to start (exit 78) if any
# is missing, so a misconfigured deploy fails at rollout instead of on the first user.
set -e

missing=""
need() {
  for v in "$@"; do
    eval "val=\${$v:-}"
    [ -n "$val" ] || missing="$missing $v"
  done
}
need_gs() {
  eval "val=\${$1:-}"
  case "$val" in gs://*) ;; *) missing="$missing $1(gs://...)" ;; esac
}

service="${SH_SERVICE:-profile}"
case "$service" in
  facts)
    need GOOGLE_CLOUD_PROJECT BQ_PROJECT SH_SMS_TABLE SH_VERTEX_PROJECT
    if [ "${SH_BACKEND:-bq}" = bq ]; then need_gs SH_BLOBS; fi
    if [ "${SH_ENQUEUE:-tasks}" = tasks ]; then need SH_TASKS_QUEUE SH_PROFILE_URL SH_TASKS_SA; fi
    if [ "${SH_AUTH:-oidc}" != none ]; then need SH_FACTS_AUDIENCE SH_FACTS_CALLERS; fi
    ;;
  profile)
    need GOOGLE_CLOUD_PROJECT
    if [ "${SH_BACKEND:-bq}" = bq ]; then need_gs SH_BLOBS; fi
    if [ "${SH_AUTH:-oidc}" != none ]; then
      need SH_TASKS_SA
      [ -n "${SH_PROFILE_AUDIENCE:-}${SH_PROFILE_URL:-}" ] || missing="$missing SH_PROFILE_AUDIENCE|SH_PROFILE_URL"
    fi
    ;;
  *) echo "SH_SERVICE must be facts or profile" >&2; exit 2 ;;
esac
if [ -n "$missing" ]; then
  echo "smart-human $service: not starting, missing settings:$missing" >&2
  exit 78
fi
mkdir -p "${SH_WORK:-/scratch}"

case "$service" in
  facts)   exec gunicorn --chdir batch -b ":${PORT:-8080}" -w 1 --threads 4 --timeout 120 --graceful-timeout 30 --no-control-socket facts_api:app ;;
  profile) exec gunicorn --chdir batch -b ":${PORT:-8080}" -w "${SH_PROFILE_WORKERS:-2}" --threads 2 --timeout 1800 --graceful-timeout 30 --no-control-socket profile_api:app ;;
esac
