# docs-service profile building: one image, two APIs. Build from docs-service/: docker build -t sh-profile .
#   SH_SERVICE=facts     facts API: POST /v1/facts (raw data -> facts; queues a profile task per user), GET /v1/facts/<id>
#   SH_SERVICE=profile   profile API: POST /v1/profile (called by Cloud Tasks; facts -> profile)        (the default)
# The facts job can also run on its own: python batch/run_facts.py --batch-id ... --users-file ... --collect
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY smart-human ./smart-human
COPY batch ./batch
# llm.py gets its Vertex AI token from `gcloud auth application-default print-access-token`; this stand-in answers that
# one command from the pod's service account, so the image needs no gcloud CLI.
RUN install -m 0755 batch/gcloud /usr/local/bin/gcloud
# No library data in the image: the shared libraries live only in BigQuery (load once with batch/seed_library.py).
# Scratch folders go here; mount a disk-backed volume (emptyDir on disk), see README "Sizing".
ENV SH_WORK=/scratch PYTHONUNBUFFERED=1 PORT=8080
EXPOSE 8080
CMD ["batch/serve.sh"]
