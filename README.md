# smart-human

Profile building as a service: a user's SMS, emails, PDFs and GoodScore app data in, one financial profile out
(nodes N1 to N9). The node logic and checks match the pipeline that lived in `instinct-ai/build`.

## Two services: facts, then profile

```
caller ──POST /v1/facts {user_ids, as_of, ...}──►  [1] facts service  (smart_human/api/facts.py, APP_SERVICE=facts)
          ◄── 202 {batch_id, status_url}              records the request (Firestore smartHumanFactsRuns); a worker
                                                      runs the facts job for it (jobs/facts_job.py):
                                                      n0_inputs: collect raw data (SMS table, GoodScore app APIs,
                                                      email export, unlocked PDFs), then n1_ingest ... n8_loans, coverage
                                                      every node: BigQuery in, BigQuery out
                                                      per user, when facts are complete: facts_ready row +
                                                      Cloud Tasks task ──POST /v1/profile {user_id, batch_id, as_of,
                                                                                          manifest_sha, files}──┐
                                                                                                                ▼
                                                   [2] profile service (smart_human/api/profile.py, APP_SERVICE=profile)
                                                      reads only the facts contract's files from BigQuery, checks
                                                      their sha256, runs n9_build_profile + n9_render, streams their
                                                      rows to BigQuery, saves the profile to Firestore
                                                      (smartHumanProfiles/<uid>)
caller ──GET /v1/facts/<batch_id>──► status and progress per stage, users handed to the profile service
```

The split is at the **facts contract** (`registry.FACTS_FILES`, contract `smart-human-facts-v1`): the files
`n9_build_profile` reads, and nothing else. The profile needs no raw data, no shared library and no LLM, so any
producer of facts can feed the profile service by supplying these files and queuing the same task. Both services ship
in one image; `APP_SERVICE` picks one.

## Code layout

```
smart_human/
  config/              settings: __init__.py (loader, constants, secrets), staging.toml, prod.toml, local.toml
  api/                 the two HTTP services (WSGI apps under gunicorn) and the image's start command
    serve.py           checks the settings for APP_SERVICE, then starts gunicorn (exit 78 if a setting is missing)
    facts.py           POST /v1/facts, GET /v1/facts/<batch_id>; request records and the worker threads
    profile.py         POST /v1/profile (called by Cloud Tasks)
  jobs/
    facts_job.py       FactsJob: a batch of users, stage by stage, BigQuery between stages, hand-off to profiles
    profile_job.py     build(): facts -> profile for one user
  pipeline/
    context.py         NodeContext (what a node is given) and NodeError
    registry.py        the nodes in run order, the facts contract
    runner.py          runs a node (or a whole job) in its own process: timeout, kill, memory back
    nodes/             one module per node, each with run(ctx): n1_ingest, n3_clean, n3_identity, n4_label,
                       n4_loop (+ n4_template_spec.md), n6_docs, n6_statements, n6_extract, n5_ledger, n8_bureau,
                       n7_counterparties, n8_loans, n9_build_profile, n9_render, coverage
    parsers/           deterministic email and document parsers (from email-service)
    importers/         readers for the sheet export and app-data tabs (used by n1_ingest)
  sources/             raw-data collection for n0_inputs: SMS from BigQuery, app APIs, identity details, email export
  llm/                 Gemini client on Vertex AI (budget cap, full call logs), name vetting, run log
  storage/             BigQuery / SQLite store, GCS blobs, file <-> row conversion, shared libraries, profile sinks,
                       Cloud Tasks hand-off, views.sql
  tools/               seed_library (load the libraries once), export_user (rebuild a user's folders), run_local
data/smart-human/      seed copies of the shared libraries (sender registry, merchants, templates, statement layouts)
```

How a node runs: the job writes the user's files (as earlier nodes left them, from BigQuery) and the shared libraries
into a scratch folder, then `runner.run_node()` starts the node's `run(ctx)` in its own process with that folder as
working directory. The node reads `ctx.user_dir` / `ctx.run_dir` and writes its outputs there; its last output line
and status go to `batch_runs`, the files it added or changed become rows in `node_<stage>`. Its own process means a
node that hangs is killed after 7200 s with everything it started, and its memory is returned when it ends.

## Facts service

`POST /v1/facts`

```json
{"user_ids": ["0fdQdgujCeHz32UQ44uQ"], "as_of": "2026-12-17", "batch_id": "optional, else <as_of>-<random>",
 "llm": true, "max_usd": 5, "received": "optional YYYY-MM-DD (default as_of)",
 "emails": "gs://<bucket>/<prefix>/{user_id}/", "unlocked": "gs://<bucket>/<prefix>/{user_id}/",
 "sms_start": "optional YYYY-MM-DD HH:MM:SS", "sms_end": "optional"}
```

Answers `202 {"batch_id", "status": "queued", "status_url": "/v1/facts/<batch_id>"}` at once (facts take minutes per
user; with the LLM about 25 minutes go to template learning). Posting the same `batch_id` again returns its record
(200); the same `batch_id` for other users is 409; a bad body 400. `sms_start`/`sms_end` set the SMS window for this
request (send a rolling window, e.g. the last 6 months, for live users). If a source fails, that user fails at
`n0_inputs` (no facts from partial data).

`GET /v1/facts/<batch_id>`: `status` (queued, running, done, failed), attempts, start and finish times, the job's
summary, and `progress`: users ok / failed / skipped per stage, which users failed where, how many have complete facts,
and how many were handed to the profile service.

A worker thread claims a request in a Firestore transaction and runs the facts job in its own process, refreshing the
claim every minute. If the instance dies, another takes the request over after 600 seconds and the job
resumes where it stopped. A failed job is queued again, up to 3 attempts.

The facts job, stage by stage:

```
for each stage (n0_inputs, n1_ingest, n3_clean, ... n8_loans, coverage):
  for each group of users (facts.group fetched in one query; facts.parallel nodes at once):
    1. scratch folder per user  <- the user's files as earlier stages left them (BigQuery rows; PDFs/zips from GCS)
                                 + shared libraries (library_entries table: their only copy)
    2. run the node in that folder, in its own process (killed after 7200 s)
    3. files it added / changed / removed -> rows for node_<stage>  (.jsonl: one row per line)
    4. delete the folder
  every facts.flush_users users: their rows (one load job), their library changes (one MERGE), then their batch_runs rows
  after n8_loans: per user, a profile task (named from batch, user and facts, so queuing twice is a no-op), then facts_ready
end: users with complete facts but no facts_ready row (a crash in between) are queued again
```

## Profile service

`POST /v1/profile` with the task body `{"user_id", "batch_id", "as_of", "manifest_sha", "files": {path: sha256}}`.
It is idempotent: a task whose facts already have a profile (same `manifest_sha` in Firestore) answers
`already_done`; a task whose facts were rebuilt after it was queued answers `superseded`. Answers: 200 for every final
outcome (`ok`, `already_done`, `superseded`, `failed`, the last recorded in `batch_runs`); 400 bad body; 503 transient
BigQuery/GCS/Firestore error (Cloud Tasks tries again).

Cloud Tasks queue (once per environment): `gcloud tasks queues create smart-human-profile --location asia-south1
--max-dispatches-per-second 5 --max-concurrent-dispatches 10 --max-attempts 10 --min-backoff 10s --max-backoff 600s`.

## Settings

Three kinds, kept apart (`smart_human/config/__init__.py` reads all of them; nothing else reads the environment):

**1. Environment variables: only what the deployment decides.**

| Variable | What it does |
|---|---|
| `APP_ENV` | `staging` or `prod`: which config file is read. Required in the image (the service will not start without it). `local` (the default) outside it. |
| `APP_SERVICE` | `facts` or `profile`: which API this container serves. Set on each Cloud Run service. |
| `PORT` | HTTP port. Cloud Run sets it. |
| `APP_CONFIG` | Optional, local runs and tests: read this TOML file instead of `config/<APP_ENV>.toml`. |

**2. Config files: `smart_human/config/{staging,prod,local}.toml`.** Checked in and reviewed like code; an unknown key
or a wrong type stops the service at start.

| Key | What it does |
|---|---|
| `gcp.project` | The project for everything: BigQuery (node tables, SMS query), GCS, Firestore, Cloud Tasks, Vertex AI |
| `sources.sms_table` | BigQuery table of users' raw SMS (`user_id, sender_id, sms_txn_timestamp_ist, ...`). Required by facts; **empty in prod.toml until filled** |
| `sources.sms_start` / `sms_end` | Default SMS window (IST, end excluded) when a request sends none |
| `sources.emails` / `unlocked` | Default `gs://...{user_id}/` of the email export / unlocked PDFs; empty = SMS and app data only |
| `storage.blobs` | `gs://bucket/prefix` for the binary files (PDFs, zips) nodes pass on |
| `profile_queue.queue` | Cloud Tasks queue, `projects/<p>/locations/<l>/queues/<q>` |
| `profile_queue.profile_url` | The profile service URL the queue calls (its origin is the token audience) |
| `profile_queue.service_account` | The account whose token the queue attaches (and the only invoker of the profile service) |
| `llm.model` | Gemini model on Vertex AI for the LLM nodes |
| `facts.parallel` | Nodes running at once in one facts request (each about 1 CPU and 250 MB, plus scratch) |
| `facts.group` | Users read from BigQuery together and held in scratch together (keep >= parallel) |
| `facts.flush_users` | Users per save to BigQuery: a crash loses at most this many users' work on the current stage |
| `facts.slots` | Facts requests one instance runs at once |
| `profile.workers` | Profile service processes (2 threads each) |
| `local.*` | `local.toml` only: `store` (`sqlite:<file>`), `profiles` (`dir:<folder>`), `requests` (`file:<json>`), `handoff` (`none` or a local profile URL), `work`, `llm_mock` (tests) |

**3. Secrets: none.** Every Google API is called as the service's own service account, and the GoodScore app APIs
take no token. A secret added later goes in Secret Manager, reaches the container as an environment variable through
Cloud Run `--set-secrets`, and is declared in `SECRETS` in `config/__init__.py`; never in a config file or the image.

**Constants (in code, the same everywhere):** BigQuery dataset `smart_human` and region `asia-south1`, Firestore
collections `smartHumanProfiles` and `smartHumanFactsRuns`, Vertex location `global`, scratch folder `/scratch`, the
GoodScore app API URLs (`sources/raw_pull.py`, `sources/user_details.py`), and the limits: 7200 s per node, 1800 s per
profile node, takeover after 600 s without a heartbeat, 3 attempts per request, 1000 users per request, a 10 s poll,
and a 5 s delay before the first profile call.

Request fields (`llm`, `max_usd`, `sms_start`/`sms_end`, `emails`/`unlocked`) are per request, not settings.

## Failures, crashes and reruns

- A user whose stage fails (node error, timeout, or its output could not be saved) stops there; the reason is in
  `batch_runs`. The other users go on.
- Calls to BigQuery, GCS and Firestore are retried on transient errors. Load jobs have fixed ids and `batch_runs` rows
  insert ids, so a retry never writes rows twice.
- Resume: a user's stage already `ok` in `batch_runs` for the batch is not run again, unless an earlier stage was run
  again for that user. A crash loses at most the last `facts.flush_users` users' work on the stage it was in.

Tables: `node_<stage>` (one per stage), `library_entries`, `batch_runs`, `facts_ready`; analysis views in
`smart_human/storage/views.sql`.

## Shared libraries: BigQuery is the only copy

The sender registry, SMS templates, merchants and statement layouts live only in `library_entries`, one row per line.
The image carries no library data. Load them once before the first batch (a job refuses to start on an empty library):

```bash
python -m smart_human.tools.seed_library --src .      # from the repository root, with the environment's settings
```

The learning nodes (`n4_loop`, `n6_statements`, `n7_counterparties`, only with the LLM) change their copy; after each
stage the lines a run dropped are marked deleted and the lines it added are appended, in one MERGE per save, so
concurrent batches cannot overwrite each other. To replace a file with a reviewed version: `--files <path> --reseed`.

Sizing (measured locally): one user takes about 16 s without LLM steps, about 250 MB peak memory per node, about
100 MB of scratch disk, and writes about 27 MB of text to BigQuery and 51 MB of PDFs to GCS.

## Image and deploy

```bash
docker build -t smart-human .            # one image for staging and prod
```

Deploy the same image twice per environment, as `smart-human-facts` (`APP_ENV=<env> APP_SERVICE=facts`) and
`smart-human-profile` (`APP_ENV=<env> APP_SERVICE=profile`), in asia-south1. The URLs in the config files assume those
Cloud Run names. The image that passed staging is the one promoted to prod. The container runs as
a non-root user and writes only to `/scratch`.

- Facts service: CPU always allocated, minimum and maximum 1 instance (it answers 202 and works in background).
- Profile service: request timeout 1800 s.
- Callers are checked by Cloud Run IAM: grant `roles/run.invoker` only to `profile_queue.service_account` on both services and to the
  callers of `POST /v1/facts`. `/healthz` is for the container's own probes (Cloud Run does not route paths ending in
  `z` from outside).

Before the first prod deploy (project `rupiseva`), create what `prod.toml` names: bucket
`gs://goodscore-smart-human-prod`; queue `smart-human-profile`; service account
`smart-human@rupiseva.iam.gserviceaccount.com` running both services, with BigQuery data editor + job user, Storage
object admin on the bucket, Datastore user, Vertex AI user, Cloud Tasks enqueuer, Service Account User on itself, read
access to the SMS table, and Cloud Run invoker on the profile service; BigQuery dataset `smart_human` (asia-south1),
then `smart_human/storage/views.sql` (replace `PROJECT`) and the library seed. `sources.sms_table` is empty in
`prod.toml` on purpose: the facts service does not start until it is set.

## Local runs

```bash
pip install -r requirements.txt          # and poppler (pdftotext, pdfinfo)
# settings: smart_human/config/local.toml (SQLite and folders under ./.local; Google login for the SMS table)
python -m smart_human.tools.seed_library --src .
python -m smart_human.tools.run_local --batch-id local-1 --users <uid> --as-of 2026-12-17 --inputs <folder with <uid>/>
python -m smart_human.api.facts --port 8080        # or a service, without gunicorn
```
