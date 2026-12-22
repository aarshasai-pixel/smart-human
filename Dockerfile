# smart-human: one image for every environment and both APIs.
#
#   docker build -t smart-human .
#
# The deployment sets only these environment variables (smart_human/config/__init__.py explains each):
#   APP_ENV       staging | prod     picks smart_human/config/<env>.toml (resource names and tuning, checked in)
#   APP_SERVICE   facts | profile | agent
#                                    facts:   POST /v1/facts, GET /v1/facts/<batch_id>  raw data -> facts, then one
#                                             profile task per user
#                                    profile: POST /v1/profile (called by Cloud Tasks)  facts -> profile
#                                    agent:   POST /v1/insight/* (called by agent-platform)  the insight agent's tools;
#                                             reachable from agent-platform only (it sends no credentials)
#   PORT                             set by Cloud Run
# Secrets: none today (Google APIs use the service's own service account). A future secret comes from Secret Manager
# at deploy time (Cloud Run --set-secrets), never from this file.
#
# The service refuses to start (exit 78) and names what is missing if APP_ENV is unset, the config file is invalid,
# or a required value in it is empty, so a bad deploy stops at rollout instead of failing users one by one.

FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends poppler-utils \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY smart_human ./smart_human

# Run as a non-root user. Scratch space (one folder per user per stage, removed after) lives in /scratch: give it a
# disk-backed volume in k8s (emptyDir), see README "Sizing". The shared libraries are not in the image: they live in
# BigQuery only (load once with python -m smart_human.tools.seed_library).
RUN useradd --system --uid 10001 --home-dir /scratch app \
 && mkdir -p /scratch \
 && chown app /scratch
USER app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PORT=8080

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '8080'), timeout=4)"
CMD ["python", "-m", "smart_human.api.serve"]
