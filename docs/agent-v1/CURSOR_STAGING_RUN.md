# Cursor spec: deploy the insight agent to staging and run it end to end

Status: handover from Claude · 21 Dec 2026 · smart-human branch `agent-v1`, agent-platform branch `smart-human-insight-tools` · **nothing is committed or pushed in either repo**.

Goal: run made-up users TEST01, TEST02 and TEST03 through agent-platform on staging, using the published package `@arthvit/smart-human-client@0.3.0`: tools registered, plan and intents created, a run triggered, the result read back.

## 0. Rules (from the owner; they still apply)

- **Made-up data only.** The three staging users are invented. Never load a real user (13WF, 1Ztq or any other). Never send real data to Gemini or web search. `allow_real_users` stays `false`.
- **Ask the owner before:**
  - seeding staging (writing tools, agents, intents to the platform config);
  - merging, or pushing a branch;
  - exposing a service without authentication.
- **Commit only when asked.** No secrets or tokens in files, git or logs; pass them in environment variables.
- **Never print an access token.**

## 1. State at handover

### Done and verified (Claude)

| What | Evidence |
|---|---|
| Package `0.3.0` published, 37 operations | `node -e "import('@arthvit/smart-human-client')"` in agent-platform shows `info.version 0.3.0`; the 37 operationIds match `smart_human/agent/service/routes.py` exactly (including `insightInvestigateStart`, i.e. D2 option A) |
| agent-platform branch `smart-human-insight-tools` | `0.3.0` in `package.json`, `pnpm-lock.yaml` and `pnpm-workspace.yaml`; adapter `smart-human-insights` in `src/services/adapters/registry.ts`; package in `src/clients/tool-packages.ts`. `node_modules/.bin/gs typecheck` clean; `node_modules/.bin/gs test`: 99 suites, 1008 tests pass |
| Seed plan | `python -m smart_human.agent.platform_seed --dry-run`: 37 tools, 5 templates, 5 agents, 8 intents, 1 client, 1 channel, nothing skipped |
| smart-human tests | `python -m pytest tests/agent -q`: 167 passed, 1 skipped (venv: `/private/tmp/claude-502/s/238239153362/scratchpad/venv`; needs `pip install -r requirements.txt -r requirements-dev.txt`) |
| Three made-up users | `tests/agent/fixtures/make_staging_users.py` (new). TEST01 = the full fixture; TEST02 = SMS only (no emails, documents, credit report, app data; cut-off 10 Oct); TEST03 = no loan-app borrowing (5 app lenders removed). Each has its profile page re-rendered by the real N9 renderer and `_fixture.json`. All three build a context locally with `python -m smart_human.agent.trigger --user <U> --force` |
| `gs://` data source | `smart_human/agent/sources/__init__.py` `local_folder()` (new): `facts_v1:gs://bucket/prefix/{user}` copies the folder once into `$AGENT_SOURCE_CACHE` (default `<tmp>/agent_sources`). Test: `tests/agent/test_sources_gcs.py` |
| Staging config | `[agent]` block added to `smart_human/config/staging.toml`; `APP_ENV=staging` with `APP_SERVICE=agent` or `agent-worker` gives `missing() == []` |

### Not done

| What | Why |
|---|---|
| **Anything in the cloud** | `gcloud auth login` has expired and cannot be renewed non-interactively. There is no Docker on this machine. |
| Worker task signing (§3, step 1) | found, not fixed |
| `TOOL_BASE_URLS` entry for smart-human | needs the service URL and the exposure decision (§2) |
| Seeding, triggering | both need the above |
| `platform_api` in `staging.toml` | the right host is unknown (§3, step 7) |

## 2. Decisions needed from the owner

**E1. How agent-platform reaches the tool service.** The platform's non-legacy tool clients send **no Authorization header** (only `gs-user-id` and `idempotency-key`). Cloud Run IAM would reject every call. Options:

| Option | Notes |
|---|---|
| **A. `--allow-unauthenticated` on the staging tool service** | The quickest. The service refuses unknown users (`allowed_users`) and non-fixture data, and holds only invented data. It is still a public URL: tell the owner. Staging only; never prod. |
| B. Put the service in the same cluster as agent-platform (Facets), reached by an internal address | The right long-term shape; needs a deployment blueprint, and the owner's platform team |
| C. Add an identity-token header to agent-platform's tool client | A change to agent-platform's client code; the owner's call |

The worker (`smart-human-agent-worker`) is called only by Cloud Tasks, so it stays **authenticated** whichever option is chosen.

**E2. How the platform change reaches staging.** agent-platform's CI builds and deploys staging only on a push to `main` (`.github/workflows/ci.yml`), and `deploy/**` changes apply via `deploy-config.yml` on `main`. So the registered package (`tool-packages.ts`, the adapter) and the `TOOL_BASE_URLS` entry reach staging **only after the PR is merged**. Ask the owner whether to open a PR from `smart-human-insight-tools` and who merges.

## 3. Steps, in order

### 1. Fix worker task signing (smart-human, no cloud access needed)

File: `smart_human/agent/worker_tasks.py` (`enqueue_investigate`). Three problems:

1. The Cloud Task has **no OIDC token**, so the authenticated worker returns 403. The profile queue signs its tasks with the compute service account (`smart_human/storage/tasks.py` `CloudTasks.enqueue`: `"oidc_token": {"service_account_email": sa, "audience": audience}`). Do the same here:
   - the service account is `[profile_queue] service_account` (`settings().tasks_sa`); add it to `AgentConfig` (`smart_human/agent/context.py`) as `tasks_sa`, filled in `from_settings`;
   - the audience is the worker's base URL (scheme and host, no path).
2. The condition `url.startswith("http://") or url.startswith("https://") and not queue` mixes `or` and `and` without parentheses. Make it: when `queue` is empty and the URL is http(s), post directly; when `queue` is set, use Cloud Tasks.
3. No task name, so a retried `insight_investigate_start` enqueues the investigator twice. Name it `{queue}/tasks/<sha1 of context_id>` and ignore `AlreadyExists` (as `storage/tasks.py` does).

Test: extend the `tests/agent` test of `insight_investigate_start` with a fake `tasks_v2` client; assert the task has `oidc_token`, a stable name, and that a second enqueue for the same `context_id` does not raise.

### 2. Log in

Ask the owner to run `gcloud auth login` (and `gcloud auth application-default login` if a script needs it). Then check: `gcloud auth print-access-token >/dev/null && gcloud config get-value project` → `goodscore-stage`.

### 3. Upload the three users

```bash
cd ~/Documents/GitHub/smart-human
python -m tests.agent.fixtures.make_staging_users /tmp/staging_users
for u in TEST01 TEST02 TEST03; do
  gcloud storage cp -r /tmp/staging_users/$u gs://goodscore-profile-stage/smart-human/agent/users/
done
gcloud storage ls -r gs://goodscore-profile-stage/smart-human/agent/users/TEST01 | head
```

Check that each folder has `_fixture.json` and `n9/profile_v1.1.md`. No real data is in them; do not add any.

### 4. Create the queue

```bash
gcloud tasks queues create smart-human-insight --location asia-south1 --project goodscore-stage \
  --max-concurrent-dispatches=2 --max-attempts=1
```

`--max-attempts=1`: a failed investigator run should be looked at, not silently retried and billed again. (If the owner wants retries, the worker resumes from its stored transcript; see `agent_worker.py`.)

### 5. Build and deploy both services

Read the README section "Image and deploy" first (registry and tag convention). Docker is not installed here; use Cloud Build:

```bash
gcloud builds submit --project goodscore-stage --region asia-south1 --tag <registry>/smart-human:<tag> .
```

Deploy the **same image** twice. Name and URL: the project's existing services have the URL hash `lvtccjnlha` in `asia-south1` (for example `smart-human-profile-lvtccjnlha-el.a.run.app`), so these should come out as the URLs already in `staging.toml`:

```bash
# tool service (E1: option A shown; drop --allow-unauthenticated if the owner picks B or C)
gcloud run deploy smart-human-agent --project goodscore-stage --region asia-south1 --image <image> \
  --set-env-vars APP_ENV=staging,APP_SERVICE=agent --memory 2Gi --cpu 2 --timeout 90 --allow-unauthenticated

# investigator worker: authenticated, one request at a time, 30 minutes
gcloud run deploy smart-human-agent-worker --project goodscore-stage --region asia-south1 --image <image> \
  --set-env-vars APP_ENV=staging,APP_SERVICE=agent-worker --memory 4Gi --cpu 2 --timeout 1800 --concurrency 1 \
  --no-allow-unauthenticated
gcloud run services add-iam-policy-binding smart-human-agent-worker --project goodscore-stage --region asia-south1 \
  --member serviceAccount:102679378158-compute@developer.gserviceaccount.com --role roles/run.invoker
```

Check the real URLs with `gcloud run services describe <name> --format 'value(status.url)'`. If they differ from `staging.toml` (`worker_url`), fix `staging.toml` and redeploy.

Service account access (the compute default service account, `102679378158-compute@developer.gserviceaccount.com`): read and write on `gs://goodscore-profile-stage/smart-human/agent/*`; `roles/aiplatform.user` (Vertex AI, Gemini); `roles/cloudtasks.enqueuer` on the queue; `roles/iam.serviceAccountUser` on itself (to sign Cloud Task tokens). Add only what a failing call shows is missing.

Smoke test (replace the URL):

```bash
curl -s https://smart-human-agent-lvtccjnlha-el.a.run.app/healthz
curl -s -X POST https://smart-human-agent-lvtccjnlha-el.a.run.app/v1/insight/context/get \
  -H 'gs-user-id: TEST01' -H 'content-type: application/json' -d '{}'      # expect {"error": ..., "reason": "no active context ..."} with 200, not 5xx
```

Then build a context for each user. This runs on your machine against staging storage, so it needs `APP_ENV=staging` and application-default credentials:

```bash
APP_ENV=staging python -m smart_human.agent.trigger --user TEST01
APP_ENV=staging python -m smart_human.agent.trigger --user TEST02
APP_ENV=staging python -m smart_human.agent.trigger --user TEST03
```

Each prints `status: built` and a `context_id`. (Locally this takes seconds; on staging it also copies the user from the bucket.)

### 6. Register the tool service with agent-platform (branch `smart-human-insight-tools`)

Edit `deploy/agent-platform-activity-worker/staging/configmap.yaml`: add one entry to the `TOOL_BASE_URLS` JSON, using the real tool-service URL:

```
"@arthvit/smart-human-client":"https://smart-human-agent-lvtccjnlha-el.a.run.app"
```

Keep the string valid JSON on one line. Run `gs typecheck` and `gs test` again. Then ask the owner about E2 (PR and merge). Until the PR is merged and deployed, the platform cannot call the tools.

### 7. Find the platform API and seed it

- The dashboard is `https://agt-platform-dash.stage.goodscore.io/`. The config API host is unknown: find it in the dashboard's network calls, or in `agent-platform/docs` and `api/openapi.yaml` (server URL) and `deploy/agent-platform-api/staging`. Put the answer in `platform_api` in `staging.toml`, and say how you found it.
- **Ask the owner for approval, then:**

```bash
python -m smart_human.agent.platform_seed --api <config API base> --dry-run        # review the 37 + 5 + 5 + 8 + 2 rows
AF_TOKEN=<token from the owner> python -m smart_human.agent.platform_seed --api <config API base>
```

  The script reads `models/<model>` first and refuses a URL containing "prod" without `--prod`: **never pass `--prod`**. It upserts (POST, then PUT on 409), so a rerun is safe. The platform checks the rows on write; fix any rejection in `platform_seed.py`, not in the platform.
- Open the dashboard and check that the tools, agents and intents appear.

### 8. Run it

Read-only and cheap first, then the full run, one user at a time.

1. **`insight_probe`** on TEST01 (tools only: context, profile, facets, area brief, coverage). It calls the tool service end to end.
2. **`insight_profile_summary`** on TEST01 (one AGENT step reading `t2_profile_page`).
3. **`insight_user_run`**: `s1 insight_context`, `s2 insight_investigate_start`. Then the worker runs the investigator behind Cloud Tasks (up to 25 minutes). Watch `gcloud run services logs read smart-human-agent-worker --region asia-south1 --limit 50` and the run's trace in `gs://goodscore-profile-stage/smart-human/agent/runs/<context_id>/`.
4. When the worker finishes it sends `insight_review` to the platform: the auditor and writer steps, then close. Sending stays blocked while placeholders are in use (expected: the auditor and writer prompts, `limits_local.toml` and the crosswalk are `proposed`); `insight_send` must answer "blocked", never send.

Trigger with the CLI if the dashboard has no way to start a request:

```bash
APP_ENV=staging python -m smart_human.agent.trigger --user TEST01 --send --api <platform API base> --intent insight_user_run
```

(`--help` lists the flags. `--force` rebuilds the context if the pointer is busy.)

### 9. Report

For each of TEST01, TEST02, TEST03, write a short result to `docs/agent-v1/STAGING_RUN_RESULTS.md`:
- the `context_id`, the step statuses, the number of findings by status (proposed, passed, held, removed), the areas with no coverage, cost and tokens (from the trace), and the placeholders listed on the run;
- three findings read in full, each checked against the made-up user's facts: do the numbers match the fixture's `EXPECTED` (`tests/agent/fixtures/make_test_user.py`)?;
- what failed, with the error and where.

Expected differences between users (a sanity check on the variants):
- **TEST02** (no emails, documents, credit report): the credit areas come out partial, and the cut-off is 10 Oct, so findings should hedge stale data.
- **TEST03** (no loan apps): fewer than TEST01 in costly_loan and loan_applications, and no 26-repayment month.

## 4. Known risks (from the specs and Claude's checks)

- **Run length.** The investigator is one session behind Cloud Tasks (limit 30 minutes; `limits_local.toml` sets 1500 s). A TEST01 run on `gemini-3.1-flash-lite` has not been timed. If it hits the limit, the worker must stop cleanly and the run must go to the didn't-finish list, not hang. Report the real time.
- **Gemini behind the privacy guard.** The guard runs a real model only for fixture users (`_fixture.json` present). A 403 or "privacy_guard" in the trace means the folder in the bucket lacks `_fixture.json`.
- **Rows in the bucket are shared.** The tool service runs two processes; it writes one object per row (sharded mode). A "run not found" right after a write can mean eventual consistency; retry once before treating it as a bug.
- **Institution website domains** are not in the directory (see `CURSOR_SPEC_HANDOVER.md` H7), so citations from bank sites will label as aggregators. Expected, not a failure.
- **`platform_api`** in `staging.toml` currently holds the dashboard's host as a placeholder marked "TO CHECK".

## 5. Files changed by Claude in this task (all uncommitted)

- `smart_human/agent/sources/__init__.py`: `local_folder()` and the `gs://` support.
- `tests/agent/test_sources_gcs.py`: new.
- `tests/agent/fixtures/make_staging_users.py`: new.
- `smart_human/config/staging.toml`: `[agent]` block added.
- `smart_human/agent/core/assets.py` and `tests/agent/test_platform_seed.py`: from the earlier auditor and writer task (records `proposed` prompts and TOML files; see `CURSOR_SPEC_HANDOVER.md` H14).
- Everything else in `smart_human/agent`, `clients/`, `docs/` and `tests/` is from earlier work or from Cursor's pass on `CURSOR_SPEC_HANDOVER.md`.

## 6. Done means

- The tool service and the worker are deployed on staging, and the smoke test passes.
- The tools, agents and intents are on the staging platform (after owner approval) and visible on the dashboard.
- `insight_probe` and `insight_profile_summary` succeed for TEST01.
- `insight_user_run` completes for TEST01, TEST02 and TEST03, or each failure is explained in `STAGING_RUN_RESULTS.md`.
- No real user data was used, no token is in any file, and `insight_send` stayed blocked.
