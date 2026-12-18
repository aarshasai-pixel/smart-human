# smart-human: one image, two APIs, settings for each environment set here.
#
#   docker build -t smart-human:prod .                          # prod (the last stage is the default target)
#   docker build -t smart-human:staging --target staging .      # staging
#
#   Run the same image as two services, picked by SH_SERVICE:
#     SH_SERVICE=facts     POST /v1/facts, GET /v1/facts/<batch_id>  raw data -> facts, then one profile task per user
#     SH_SERVICE=profile   POST /v1/profile (called by Cloud Tasks)   facts -> profile (default)
#
# batch/serve.sh refuses to start (exit 78) and names what is missing if a required setting is empty, so a value that
# still has to be filled in (see "TO FILL" below) stops the rollout instead of failing users one by one.
# Any setting can still be overridden at deploy time (Cloud Run --set-env-vars, a k8s env block).

# ---------------------------------------------------------------------------------------------------------- base
FROM python:3.12-slim AS base

RUN apt-get update \
 && apt-get install -y --no-install-recommends poppler-utils \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY smart-human ./smart-human
COPY batch ./batch
# llm.py gets its Vertex AI token from `gcloud auth application-default print-access-token`; this stand-in answers that
# one command from the service account the container runs as, so the image needs no gcloud CLI.
RUN install -m 0755 batch/gcloud /usr/local/bin/gcloud

# Run as a non-root user. Scratch space (one folder per user per stage, removed after) lives in /scratch: give it a
# disk-backed volume in k8s (emptyDir), see README "Sizing". The shared libraries are not in the image: they live in
# BigQuery only (load once with batch/seed_library.py).
RUN useradd --system --uid 10001 --home-dir /scratch app \
 && mkdir -p /scratch \
 && chown app /scratch
USER app

# Settings that are the same everywhere. These are the values the code already defaults to, written out so the image
# says what it runs with.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080 \
    SH_WORK=/scratch \
    # storage: nodes talk through BigQuery, the profile goes to Firestore
    SH_BACKEND=bq \
    SH_BQ_DATASET=smart_human \
    SH_BQ_LOCATION=asia-south1 \
    SH_PROFILES=firestore \
    SH_PROFILE_COLLECTION=smartHumanProfiles \
    SH_FACTS_RUNS=smartHumanFactsRuns \
    SH_FACTS_RUNS_STORE=firestore \
    # who may call: Cloud Run IAM checks the caller's Google token before a request reaches the container, and does
    # not pass a usable token on, so the app's own check is off. Grant roles/run.invoker only to SH_TASKS_SA (both
    # services) and to whoever may call the facts API. (SH_AUTH=oidc is for hosts without such a check in front.)
    SH_AUTH=none \
    # hand-off from facts to profile: Cloud Tasks, first call 5 s after the facts are saved
    SH_ENQUEUE=tasks \
    SH_TASKS_DELAY=5 \
    # LLM: Gemini on Vertex AI
    SH_MODEL=gemini-3.1-flash-lite \
    SH_VERTEX_LOCATION=global \
    # GoodScore app APIs the facts job reads a user's data from (production services)
    SH_USERS_API=https://goodscore-zn6mbtczxq-el.a.run.app/users/ \
    SH_RUN_URL=https://{}-zn6mbtczxq-el.a.run.app/ \
    SH_USER_DETAILS_URL=https://getuserdetailsbyphone-zn6mbtczxq-el.a.run.app/ \
    SH_LOAN_OFFERS_URL=https://personal-loan.goodscore.io/loan/offers/get \
    # facts job sizing: 2 scripts at once, 4 users per group, save every 50 users, 2 h per script at most
    SH_PARALLEL=2 \
    SH_GROUP=4 \
    SH_FLUSH_USERS=50 \
    SH_STAGE_TIMEOUT=7200 \
    # facts API: 1 request runs at a time; a request whose worker stops heartbeating for 10 min is taken over, 3 tries
    SH_FACTS_SLOTS=1 \
    SH_FACTS_POLL=10 \
    SH_FACTS_STALE=600 \
    SH_FACTS_ATTEMPTS=3 \
    SH_FACTS_MAX_USERS=1000 \
    # profile API: 2 processes x 2 threads, 30 min per profile at most
    SH_PROFILE_WORKERS=2 \
    SH_PROFILE_TIMEOUT=1800

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '8080'), timeout=4)"
CMD ["batch/serve.sh"]

# ------------------------------------------------------------------------------------------------------- staging
# Project goodscore-stage. These are the values of the deployed staging services (end-to-end run
# cloudrun-stage3-0fdQ-2026-12-18): Cloud Run smart-human-facts and smart-human-profile in asia-south1 (URL hash
# lvtccjnlha), running as the compute default service account.
FROM base AS staging
ENV SH_ENV=staging \
    GOOGLE_CLOUD_PROJECT=goodscore-stage \
    BQ_PROJECT=goodscore-stage \
    SH_VERTEX_PROJECT=goodscore-stage \
    SH_BLOBS=gs://goodscore-profile-stage/smart-human/blobs \
    # SMS: test users copied from the prod 10K-user dump (the staging service account cannot read prod tables)
    SH_SMS_TABLE=goodscore-stage.smart_human_test.raw_sms \
    SH_EMAILS=gs://goodscore-profile-stage/smart-human/raw/emails/{user_id}/ \
    SH_UNLOCKED=gs://goodscore-profile-stage/smart-human/raw/unlocked/{user_id}/ \
    SH_TASKS_QUEUE=projects/goodscore-stage/locations/asia-south1/queues/smart-human-profile \
    SH_PROFILE_URL=https://smart-human-profile-lvtccjnlha-el.a.run.app/v1/profile \
    SH_PROFILE_AUDIENCE=https://smart-human-profile-lvtccjnlha-el.a.run.app \
    SH_TASKS_SA=102679378158-compute@developer.gserviceaccount.com

# ---------------------------------------------------------------------------------------------------------- prod
# Project rupiseva (the GoodScore production project; its Cloud Run URL hash is zn6mbtczxq).
# Resources this expects (create them before the first deploy, or change the names here):
#   bucket gs://goodscore-smart-human-prod, queue smart-human-profile (asia-south1),
#   service account smart-human@rupiseva.iam.gserviceaccount.com (runs both services; the queue signs with it),
#   Cloud Run services smart-human-facts and smart-human-profile (asia-south1), roles/run.invoker on both for that
#   service account, and on smart-human-facts for whoever calls POST /v1/facts,
#   BigQuery dataset smart_human (asia-south1): batch/views.sql, then batch/seed_library.py.
# TO FILL (left empty on purpose; the facts service will not start until it is set):
#   SH_SMS_TABLE       the live SMS table (same columns as the 10K dump: user_id, sender_id, sms_txn_timestamp_ist, ...)
# Optional: SH_EMAILS / SH_UNLOCKED, the prod email export and unlocked PDFs (gs://...{user_id}...); without them a
# user's facts come from SMS and the app APIs only, unless the request names them.
FROM base AS prod
ENV SH_ENV=prod \
    GOOGLE_CLOUD_PROJECT=rupiseva \
    BQ_PROJECT=rupiseva \
    SH_VERTEX_PROJECT=rupiseva \
    SH_BLOBS=gs://goodscore-smart-human-prod/blobs \
    SH_SMS_TABLE= \
    SH_TASKS_QUEUE=projects/rupiseva/locations/asia-south1/queues/smart-human-profile \
    SH_PROFILE_URL=https://smart-human-profile-zn6mbtczxq-el.a.run.app/v1/profile \
    SH_PROFILE_AUDIENCE=https://smart-human-profile-zn6mbtczxq-el.a.run.app \
    SH_TASKS_SA=smart-human@rupiseva.iam.gserviceaccount.com
