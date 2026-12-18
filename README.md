# smart-human

Profile building, from ingestion (N1) to the built profile (N9). Node scripts, checks and shared data match
the pipeline that lived in `instinct-ai/build`.

## Two APIs: facts, then profile

```
caller ──POST /v1/facts {user_ids, as_of, emails?, ...}──►  [1] facts API  (batch/facts_api.py, SH_SERVICE=facts)
          ◄── 202 {batch_id, status_url}                       records the request (Firestore smartHumanFactsRuns),
                                                               a worker runs the facts job for it:
                                                               collect raw data (SMS table, GoodScore app APIs,
                                                               email export, unlocked PDFs) -> n0 ... n8_loans, coverage;
                                                               every node: BigQuery in, BigQuery out
                                                               per user, when facts are complete: facts_ready row +
                                                               Cloud Tasks task  ──POST /v1/profile {user_id, batch_id,
                                                                                    as_of, manifest_sha, files}──┐
                                                                                                                 ▼
                                                            [2] profile API (batch/profile_api.py, SH_SERVICE=profile)
                                                               reads only the facts contract's files from BigQuery,
                                                               checks their sha256, runs n9_build_profile + n9_render,
                                                               streams their rows to BigQuery, saves the profile to
                                                               Firestore (smartHumanProfiles/<uid>)
caller ──GET /v1/facts/<batch_id>──► status and progress per stage, users handed to the profile API
```

The split is at the **facts contract** (`stages.FACTS_FILES`, contract `smart-human-facts-v1`): the files
`n9_build_profile.py` reads, and nothing else (n3 messages and identity, n4 labels and coverage, n5 ledger, events,
accounts and summary, n6 documents, doc facts, statement rows and document text, n7 categorised ledger and coverage,
n8 bureau, app data and loans, party codes). The profile needs no raw data, no shared library and no LLM. Any producer
of facts (this pipeline, or another team's data platform later) can feed the profile API by supplying these files
in the same shape and queuing the same task. Both APIs ship in one image (`SH_SERVICE` picks one); no script changes.

### Facts API

`POST /v1/facts`

```json
{"user_ids": ["0fdQdgujCeHz32UQ44uQ"], "as_of": "2026-12-17", "batch_id": "optional, else <as_of>-<random>",
 "llm": true, "max_usd": 5, "received": "optional YYYY-MM-DD (default as_of)",
 "emails": "gs://<bucket>/<prefix>/{user_id}/", "unlocked": "gs://<bucket>/<prefix>/{user_id}/",
 "sms_start": "optional YYYY-MM-DD HH:MM:SS", "sms_end": "optional"}
```

Answers `202 {"batch_id", "status": "queued", "status_url": "/v1/facts/<batch_id>"}` at once (facts take minutes per
user; with the LLM about 25 minutes go to template learning). Posting the same `batch_id` again returns its record
(200); the same `batch_id` for other users is 409; a bad body 400. `emails` / `unlocked` (or `SH_EMAILS` /
`SH_UNLOCKED`) point at the user's Gmail export (`*.eml` + `attachments/<message id>/…`) and unlocked PDFs; a user with
nothing there is collected without them. SMS come from the BigQuery SMS table, app data from the GoodScore app APIs
(the importer `smart-human/collect/profile_pipeline/ingest/n1_pull.py`, copied unchanged from profile-pipeline). If a
source fails, that user fails at `n0_inputs` (no facts from partial data).

`GET /v1/facts/<batch_id>`: `status` (queued, running, done, failed), attempts, start and finish times, the facts job's
summary, and `progress`: users ok / failed / skipped per stage, which users failed where, how many have complete facts,
and how many were handed to the profile API.

The request runs in the facts API's own worker threads (`SH_FACTS_SLOTS` per pod, default 1; the job itself runs
`SH_PARALLEL` scripts at once). A worker claims a request in a Firestore transaction and refreshes the claim every
minute; if the pod dies, another pod takes the request over after `SH_FACTS_STALE` seconds (600) and the job resumes
where it stopped. A job that exits non-zero is queued again, up to `SH_FACTS_ATTEMPTS` (3).

### Facts job (what the facts API runs)

`batch/run_facts.py` runs a batch of users stage by stage (also runnable on its own); every node reads its input from BigQuery and writes its
output to BigQuery.

```
for each stage (n0_inputs, n1_ingest, n3_clean, ... n8_loans, coverage):
  for each group of users (--group, fetched in one query; --parallel scripts at once):
    1. scratch folder per user  <- the user's files as earlier stages left them (BigQuery rows; PDFs/zips from GCS)
                                 + shared libraries (library_entries table: their only copy)
    2. run the stage's script in that folder (unchanged; killed after --timeout)
    3. files it added / changed / removed -> rows for node_<stage>  (.jsonl: one row per line)
    4. delete the folder
  every --flush users: their rows (one load job), their library changes (one MERGE), then their batch_runs rows
  after n8_loans: per user, a profile task (named from batch, user and facts, so queuing twice is a no-op), then facts_ready
end: users with complete facts but no facts_ready row (a crash in between) are queued again
```

```bash
python batch/run_facts.py --batch-id 2026-12-17-a --users-file users.txt --as-of 2026-12-17 \
  --inputs gs://<bucket>/smart-human/inputs --blobs gs://<bucket>/smart-human/blobs [--llm --max-usd 5] \
  [--parallel 2] [--group 4] [--from n5_ledger] [--to n8_loans] [--timeout 7200] [--flush 50] [--redo] \
  [--enqueue tasks | --enqueue http://localhost:8080/v1/profile | --enqueue none]
```

### Profile API

`batch/profile_api.py` (`SH_SERVICE=profile`, the image's default; `gunicorn` on `$PORT`, 8080).

`POST /v1/profile` with the task body `{"user_id", "batch_id", "as_of", "manifest_sha", "files": {path: sha256}}`
(`GET /healthz` for probes). It is idempotent: a task whose facts already have a profile (same `manifest_sha` in
Firestore) answers `already_done`; a task whose facts were rebuilt after it was queued answers `superseded` (the
newer task builds it). Answers: 200 for every final outcome (`ok`, `already_done`, `superseded`, `failed`, the
last recorded in `batch_runs`); 400 bad body; 401/403 bad token; 503 transient BigQuery/GCS/Firestore error (Cloud
Tasks tries again). Requests carry the queue's OIDC token, checked against `SH_PROFILE_AUDIENCE` and `SH_TASKS_SA`
(`SH_AUTH=none` only for local runs or behind Cloud Run IAM). The same work by hand:
`python batch/build_profile.py --batch-id B --user U --as-of D [--force]`.

Cloud Tasks queue (once per environment): `gcloud tasks queues create smart-human-profile --location asia-south1
--max-dispatches-per-second 5 --max-concurrent-dispatches 10 --max-attempts 10 --min-backoff 10s --max-backoff 600s`.
The facts job's service account needs `roles/cloudtasks.enqueuer` on the queue and `roles/iam.serviceAccountUser` on
`SH_TASKS_SA`; the profile service must be reachable over https from Cloud Tasks.

| Setting | Flag / env | Default |
|---|---|---|
| Scripts running at once (facts) | `--parallel` / `SH_PARALLEL` | 2 (run 2-4) |
| Users fetched and held on disk together (facts) | `--group` / `SH_GROUP` | 4 |
| Seconds one script may run for one user | `--timeout` / `SH_STAGE_TIMEOUT` (facts), `SH_PROFILE_TIMEOUT` (profile) | 7200, 1800 |
| Users per save to BigQuery (facts) | `--flush` / `SH_FLUSH_USERS` | 50 |
| Which API the image serves | `SH_SERVICE` | `profile` (or `facts`) |
| Facts API: workers per pod, request store, stale claim, attempts | `SH_FACTS_SLOTS`, `SH_FACTS_RUNS` (Firestore collection), `SH_FACTS_STALE`, `SH_FACTS_ATTEMPTS` | 1, `smartHumanFactsRuns`, 600, 3 |
| Facts API callers | `SH_FACTS_AUDIENCE`, `SH_FACTS_CALLERS` (service account emails) | - |
| Default email export / unlocked PDFs | `SH_EMAILS`, `SH_UNLOCKED` (gs:// with `{user_id}`) | - |
| SMS table, and the project its BigQuery query runs in | `SH_SMS_TABLE`, `BQ_PROJECT` | the 10K-user dump, `goodscore-stage` |
| SMS window (transaction time, IST; end excluded) | `SH_SMS_START`, `SH_SMS_END` (or per request `sms_start`/`sms_end`) | 2026-04-01 to 2026-10-01 |
| GoodScore app APIs read for a user | `SH_USERS_API`, `SH_RUN_URL` (`{}` = function name), `SH_USER_DETAILS_URL`, `SH_LOAN_OFFERS_URL` | production services |
| Hand-off | `--enqueue` / `SH_ENQUEUE` | `tasks` |
| Cloud Tasks queue, profile URL, OIDC service account, audience | `SH_TASKS_QUEUE` (`projects/<p>/locations/<l>/queues/<q>`), `SH_PROFILE_URL` (`https://…/v1/profile`), `SH_TASKS_SA`, `SH_PROFILE_AUDIENCE` | audience = URL |
| Wait before the queue first calls the profile API | `SH_TASKS_DELAY` (seconds) | 0 (5 in the image) |
| Profile service: store, blobs, sink, auth, workers | `SH_BACKEND`, `SH_BLOBS`, `SH_PROFILES`, `SH_AUTH`, `SH_PROFILE_WORKERS` | `bq`, -, `firestore`, `oidc`, 2 |
| BigQuery dataset / location | `SH_BQ_DATASET`, `SH_BQ_LOCATION` | `smart_human`, `asia-south1` |
| Firestore collection for profiles | `SH_PROFILE_COLLECTION` | `smartHumanProfiles` |
| Vertex AI project / location / model (LLM steps) | `SH_VERTEX_PROJECT`, `SH_VERTEX_LOCATION`, `SH_MODEL` | `goodscore-stage`, `global`, `gemini-3.1-flash-lite` (read by `llm.py`) |
| Scratch folder (disk-backed volume) | `SH_WORK` | `/scratch` in the image |
| Inputs | `--inputs` | folder or `gs://` prefix with one `<uid>/` folder per user, laid out as N1 expects (`sms.jsonl`, `emails.jsonl`, `attachments/…`, `unlocked/…`, credit data) |

### Failures, crashes and reruns

- A user whose stage fails (script error, `--timeout`, or its output could not be saved) stops there, as in
  `run_user_v2.py`; the reason is in `batch_runs`. The other users go on (in the profile service, each user is its own
  request anyway).
- Calls to BigQuery, GCS and Firestore are retried on transient errors (rate limits, 5xx, concurrent DML, dropped
  connections). Load jobs have fixed ids and `batch_runs` rows insert ids, so a retry never writes rows twice.
- Exit code 0: the batch ran to the end, even if some users failed. Non-zero: the runner itself stopped (a Google
  service kept failing, the pod was killed). Run the same command again (a Kubernetes Job retry does this): it resumes.
- Resume: a user's stage already `ok` in `batch_runs` for this `--batch-id` is not run again, unless an earlier stage
  was run again for that user. Users who failed are tried again from the stage that failed. A crash loses at most the
  last `--flush` users' work on the stage it was in. `--redo` runs everything again.
- With `--from`, users who failed a stage before it in this batch are not run (they would be built on missing files).
- LLM steps on the pod: `llm.py` gets its Vertex AI token by running `gcloud auth application-default
  print-access-token`. The image has no gcloud CLI; `batch/gcloud` (installed as `gcloud`) answers that one command
  from the pod's service account, which needs Vertex AI access in `SH_VERTEX_PROJECT`.

Tables: `node_<stage>` (one per stage), `library_entries`, `batch_runs`, `facts_ready`; analysis views in
`batch/views.sql`. The facts job loads its rows with load jobs; the profile service streams its rows in (one user per
request), and readers take each user's newest write per file, so a retried attempt replaces the earlier one.

### Shared libraries: BigQuery is the only copy

The sender registry, SMS templates, merchants and statement layouts live only in `library_entries`, one row per line
(`file, seq, line, deleted, version, updated_at`). The image carries no library data. Load them once before the first
batch (the runner refuses to start on an empty library):

```bash
python batch/seed_library.py --src <folder holding data/smart-human/{registry,templates}>
```

During a batch, the learning steps (`n4_loop`, `n6_statements`, `n7_counterparties`, only with `--llm`) change their
copy; after each stage the lines a run dropped are marked deleted and the lines it added are appended (once, if
several runs learn the same line), in one MERGE per save. Lines are split on `\n` only (learned names may hold
U+2028 or U+0085, which must stay inside their line). Rows are never rewritten as whole files, so concurrent
batches cannot overwrite each other. `version` says which batch and stage added or dropped a line. To replace a file
with a reviewed version from the repo: `seed_library.py --src … --files <path> --reseed`.
The copies under `data/smart-human/` in this repo are the seed and the input for local single-user runs only.
`batch/export_user.py` rebuilds one user's folders from BigQuery for debugging.

Sizing (measured locally): one user takes about 16 s without LLM steps, about 250 MB peak memory per script, about
100 MB of scratch disk, and writes about 27 MB of text to BigQuery and 51 MB of PDFs to GCS. Files are turned into
rows while being read from disk, so a large mail export does not have to fit in memory (a 600 MB file: 67 MB).
Scratch disk: about `--group` x (user's inputs and outputs, unzipped) + the rows of up to `--flush` users;
a user with a 1 GB zip of mail needs about 2-4 GB.

## Image and deploy

`Dockerfile` builds one image with every setting written in it: a `base` stage with what is the same everywhere,
then a `staging` and a `prod` stage with each environment's projects, bucket, queue, URLs and service accounts.

```bash
docker build -t smart-human:prod .                       # prod (default target)
docker build -t smart-human:staging --target staging .   # staging
```

Deploy the image twice per environment, as `smart-human-facts` (`SH_SERVICE=facts`) and `smart-human-profile`
(`SH_SERVICE=profile`), in asia-south1. The URLs in the Dockerfile assume those Cloud Run names. Anything can still be
overridden at deploy time. The container runs as a non-root user and writes only to `/scratch` (give it a
disk-backed volume, see Sizing). `batch/serve.sh` checks the settings each service needs and exits with code 78,
naming the missing ones, instead of starting half-configured.

- Facts service: Cloud Run "CPU always allocated" and at least 1 minimum instance (it answers 202 and works in
  background threads), request timeout 120 s is enough.
- Profile service: request timeout 1800 s; Cloud Tasks calls it with the OIDC token of `SH_TASKS_SA`, audience
  `SH_PROFILE_AUDIENCE` (the service's base URL).
- Callers are checked by Cloud Run IAM, not by the app (`SH_AUTH=none` in the image): Cloud Run verifies the token
  and does not pass a usable one on, so an in-app check would reject every request. Grant `roles/run.invoker` only
  to `SH_TASKS_SA` on both services and to the callers of `POST /v1/facts`; requests without it get 403 from Cloud
  Run. `/healthz` is for the container's own probes; Cloud Run does not route paths ending in `z` from outside.

Before the first prod deploy (project `rupiseva`), create what the `prod` stage names, or change the names there:
bucket `gs://goodscore-smart-human-prod`; queue `smart-human-profile` (command above); service account
`smart-human@rupiseva.iam.gserviceaccount.com` running both services, with BigQuery data editor + job user, Storage
object admin on the bucket, Datastore user, Vertex AI user, Cloud Tasks enqueuer, Service Account User on itself,
read access to the SMS table, and Cloud Run invoker on both services; BigQuery dataset `smart_human`
(asia-south1), then `batch/views.sql` (replace `PROJECT`) and `python batch/seed_library.py --src .` from this
repository. One value is left empty in the `prod` stage on purpose, and the facts service will not start until
it is set: `SH_SMS_TABLE` (the live SMS table, same columns as the 10K dump). Who may call `POST /v1/facts` is set
with Cloud Run invoker on `smart-human-facts`. `SH_EMAILS`/`SH_UNLOCKED` are optional (a request can also name them).

## Single user (local)

```bash
# from the repository root
python3 smart-human/run_user_v2.py <uid> --as-of YYYY-MM-DD [--llm --max-usd 5]
```
Reads `data/smart-human/users/<uid>/`, writes `runs/smart-human/v2/<uid>/`. Needs `pdftotext`/`pdfinfo` (poppler)
and the python `regex` module.

## Layout

`smart-human/scripts` (steps), `smart-human/agent/lib` (LLM client, name vetting, LLM run log),
`data/smart-human/registry` and `data/smart-human/templates` (shared sender registry, merchants, SMS templates,
statement layouts; no personal data), `smart-human/collect` (raw data importer), `batch/` (facts API `facts_api.py` and job
`run_facts.py`, profile API `profile_api.py` + `build_profile.py`, hand-off `tasks.py`, auth, BigQuery/GCS/Firestore I/O).
