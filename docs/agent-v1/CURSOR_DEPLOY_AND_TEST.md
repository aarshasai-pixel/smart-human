# Cursor spec: redeploy the insight agent to staging and test it on five made-up users

Status: handover from Claude · 22 Dec 2026 · smart-human branch `agent-v1`, agent-platform branch `smart-human-insight-tools` · **nothing is committed or pushed in either repo**.

This follows `CURSOR_STAGING_RUN.md` and `STAGING_RUN_RESULTS.md` (the first run, TEST01–03). Since that run, Claude reviewed the tools, the plan and the prompts, fixed four defects, rewrote parts of the three prompts and added two edge-case users. Nothing below is on staging yet: the services run the old code and the platform holds the old prompts.

Goal: put the changes on staging, re-run TEST01–TEST03, run the two new users TEST04 and TEST05, and check that each defect from the first run is gone.

## 0. Rules (from the owner; they still apply)

- **Made-up data only.** The five staging users are invented. Never load a real user (13WF, 1Ztq or any other) and never send real data to Gemini or web search. `allow_real_users` stays `false`. Real users are §6, and only after the owner says yes in writing.
- **Ask the owner before:**
  - seeding staging (it writes tools, agents and intents to the shared platform config);
  - pushing a branch or merging a PR;
  - exposing a service without authentication;
  - turning `allow_real_users` on.
- **Never pass `--prod`** to the seed script.
- **Commit only when asked.** No secrets or tokens in files, git or logs; use environment variables. Never print an access token.
- `insight_send` must still answer `blocked` (placeholders in use). Don't "fix" that.

## 1. What changed since the first run

### Code (smart-human, all uncommitted)

| # | Defect in the first run | Fix | Where |
|---|---|---|---|
| 1 | The review closed in the same second the audits were queued, so every finding was still `proposed_not_audited` | The last audit verdict now asks the platform for `insight_review`. The worker sets the run pointer to `ready` before it queues audits, and sends the review itself only when there is nothing to audit. The request ID `<context_id>:review` is the same every time, so two verdicts landing together send one review | `smart_human/agent/tools/insight.py` `review_when_audited`; called from `submit_verdict` in `tools/runtime.py`; `smart_human/api/agent_worker.py` |
| 2 | `insight_close` listed areas that had findings as "no coverage" | A finding that is not `removed` closes its area. A `partial` area with zero items is closed by code as `not_enough_data` (thin users had 18–25 such areas) | `insight.py` `_coverage_by_area` |
| 3 | The `insight_send` intent had a writer step that needed a `finding_id` it never got | The intent is now only the `insight_send` tool step. Messages are written beforehand by one `insight_write_message` request per approved finding (a plan has no loops). Response template reads `s1.data.*` | `smart_human/agent/platform_seed.py` |
| 4 | Test and environment gaps | A config-cache test fixed; `google-cloud-tasks` must be installed to run the task-signing test | `tests/agent/test_handover.py` |

Also in this change: `tests/agent/fixtures/make_staging_users.py` now writes **TEST04** (full data, no profile at all) and **TEST05** (eight SMS, nothing else, no profile). `smart_human/config/staging.toml` `allowed_users` lists TEST01–TEST05. `limits_local.toml` auditor limits are 20 tool calls and 110 s (the platform allows an AGENT step 120 s per attempt).

The worker's Cloud Task signing and task name (the first-run bug 1) were already fixed by Cursor in `worker_tasks.py`; keep that.

### Prompts (all in `smart_human/agent/prompts/`)

- **`auditor.md` v2 (proposed).** A budget (about 2 minutes, about 15 tool calls, three turns). An exact `submit_verdict` contract: allowed values, one `claims` entry per claim index, `checked_ids` only real IDs. The old example used placeholders such as `sms:<july id>`, which probably caused the `unknown_id` errors; it now uses concrete IDs. A calibration block: the calculator's arithmetic is authoritative; do not `fix` for wording or LOW issues; "always/every/consistently" needs a count over all periods.
- **`writer.md` v2 (proposed).** A one-pass budget, an exact `submit_message` contract (every number in `numbers_used` with a real source), safe length margins (about 600 characters, hook about 70).
- **`investigator.md` (ready, Anvesh's v1 untouched).** A `<local_additions>` block at the end: exact calculator names, what `nothing_found` needs, a missing source is a question and not an absence, no absolute words without a count, stale-data wording, one entity under several names, how to apply an auditor fix, how to react to tool errors. Anvesh must review this block.

### Tests

`python -m pytest tests/agent -q` gives **171 passed, 1 skipped** (venv `/private/tmp/claude-502/s/238239153362/scratchpad/venv`, with `pip install -r requirements.txt -r requirements-dev.txt google-cloud-tasks`). New tests: `test_review_waits_for_the_last_audit_verdict`, `test_empty_partial_areas_are_closed_by_code`.

### Checked locally on the new users

TEST04 and TEST05 build a context (`python -m smart_human.agent.trigger --user <U> --force` with a local config). On both, `insight_context`, `insight_load_profile` (answers `profile: null` and "work from raw data"), `t2_profile_page` (answers `no_profile_page`, points to `t2_outline`), `t1_facets`, `insight_area_brief`, `insight_coverage` and `insight_investigator_brief` all answer without error. TEST05 cut-off is 2026-10-10, 8 items, 29 partial areas of which 25 have no items.

## 2. Steps

Work in order. Stop and report if a step fails; don't work around an auth or IAM error.

1. **Log in.** The owner runs `gcloud auth login` (it has expired again; it cannot be done from a non-interactive session). Then `gcloud config get-value project` must print `goodscore-stage`.
2. **Local gate.** In smart-human: `python -m pytest tests/agent -q` must show 171 passed. In agent-platform: `node_modules/.bin/gs typecheck` clean. If the platform repo is unchanged since the first run, `gs test` need not be repeated.
3. **Generate and upload the five users.**
   ```
   python -m tests.agent.fixtures.make_staging_users /tmp/staging_users
   gcloud storage cp -r /tmp/staging_users/TEST0* gs://goodscore-profile-stage/smart-human/agent/users/
   ```
   Check that `gs://.../agent/users/TEST04/` has no `n9/` folder (that is the point of TEST04) and that every folder has `_fixture.json` with `"made_up": true`. The source cache keys on the path, so a stale cache on a long-lived instance is replaced by a new revision; deploying new revisions in step 4 covers it.
4. **Rebuild and redeploy both services** exactly as in `CURSOR_STAGING_RUN.md` §3 (Cloud Build to `smart-human:agent-v1-e2e2`; `smart-human-agent` with `APP_SERVICE=agent`; `smart-human-agent-worker` with `APP_SERVICE=agent-worker`, authenticated, timeout 1800, concurrency 1). Keep the same service accounts, the queue `smart-human-insight` and the env vars. Smoke test: `/healthz` on both; an unauthenticated POST to the worker still returns 403.
5. **Reseed the platform (ask the owner first).** Prompts, the `insight_send` intent and its template changed, so the agents and intents must be rewritten. Dry run first and show the owner the counts (expect 37 tools, 5 templates, 5 agents, 8 intents, 1 client, 1 channel, nothing skipped):
   ```
   python -m smart_human.agent.platform_seed --dry-run
   python -m smart_human.agent.platform_seed --api https://agent-platform-api.stage.goodscore.io --model <the model id the first run used>
   ```
   The platform's `TOOL_BASE_URLS` secret already has the smart-human entry; check it is still there before seeding (the first run's probe failed on exactly that).
6. **Re-run TEST01–TEST03,** then **TEST04 and TEST05.** Per user: build the context with the trigger (`--force`), then send `insight_user_run`; read the result from `gs://goodscore-profile-stage/smart-human/agent/runs/<user>/<context_id>/` (`run.json`, `trace.jsonl`, `findings.jsonl`, `coverage.jsonl`, `costs.json`, `investigate_summary.json`). Read-only checks first on TEST04: `insight_probe` and `insight_profile_summary` (the second should say there is no profile page and not invent one).
7. **Check the results (§3), then write `docs/agent-v1/STAGING_RUN_RESULTS_2.md`** in the same shape as `STAGING_RUN_RESULTS.md`: setup, per-user tables, findings checked against the fixture, what failed and where, done means. No token, no personal data.

## 3. What to check, per defect

| Check | Pass looks like | If it fails |
|---|---|---|
| Review order | `insight_review` is sent after the last audit verdict; the review's close counts show `proposed_not_audited: 0` (a `fix` verdict counts as audited) | Look in `trace.jsonl` for a `review_request` error event; a verdict whose `submit_verdict` was refused means the audit never finished (below) |
| Auditor contract | No `claims_incomplete`, `unknown_id` or `bad_input` in the `submit_verdict` trace rows; every finding has a `verification` | Copy the three worst refusals into the results doc with the auditor's arguments; that decides the next prompt change |
| Auditor time | Each audit step is well under 120 s; no AGENT step retried 3 times | If audits time out, lower `[auditor] max_tool_calls` in `limits_local.toml` and report |
| Calibration | A `fix` names a change that matters; `pass` appears on correct findings. Compare TEST01 `8741eb-3` (736.1 vs 736.0 is rounding, should not be a `fix`) | Report the finding IDs and the verdict reasons |
| Coverage | `didnt_finish` does not list an area that has a finding; empty partial areas show `not_enough_data` with the note "no item in this area…" | Report the area names |
| TEST02 costly loan | The ₹25,500 QuickCash payout appears as a finding or a question, not `nothing_found` | This is the investigator `<local_additions>` rule 3; report the trace |
| Writer | `insight_write_message` for a passed finding returns a message within 700 characters, hook within 90, with `numbers_used` accepted. (Writer is only exercised if a finding is `passed`.) | Report the refusal text |
| `insight_send` | Answers `blocked` / `sent: 0` with the placeholder list. The intent runs one step with no `finding_id` complaint | |
| Cost and time | Investigator under the 30-minute worker limit; cost near the first run's $0.03–$0.08 per user | Report if a user is more than 3 times higher |

### Expected on the two new users

- **TEST04 (full data, no profile).** Context builds; `insight_load_profile` says no profile; the investigator works from raw data (`t2_outline` and `t2_section` return nothing useful and it must not cite `fact:` IDs it didn't get). Findings should look like TEST01's, minus anything that came only from the profile. A `fact:` claim on TEST04 is a bug. Report it.
- **TEST05 (eight SMS, no profile).** The run must finish quickly with few or no findings and **no padding**: a finding built on one SMS should be a question, not a claim of a pattern. Areas with zero items are closed by code (check `coverage.jsonl` for `not_enough_data` rows with the code note). It must not call `insight_finish` with a made-up D4. `no_d4_reason` and `no_opportunity_reason` should say the data is too thin. A run that produces confident multi-claim findings from eight messages is a failure: report it with the finding text.

## 4. Risks and things Claude could not verify

- The staging traces were not readable (login expired), so the fixes to the auditor and writer prompts rest on `STAGING_RUN_RESULTS.md` and the code, not on transcripts. The first job of the re-run is to see whether the refusals stopped.
- `review_when_audited` depends on the tool service having `platform_api` in its config (`staging.toml` has it). If an audit never submits an accepted verdict, no review is requested automatically; send `insight_review` by hand for that context and record it.
- The platform allows an AGENT step 120 s per attempt and 3 attempts. If the investigator is ever moved from the worker back into a platform step it will not fit (see D2 in `CURSOR_SPEC_HANDOVER.md`).
- Website domains for institutions are still missing from `institution_keys_v1.jsonl`; citations from bank sites will label as aggregators.
- The auditor and writer prompts, the label crosswalk, `area_rules_sources_v1.json`, `limits_local.toml` and the investigator additions are still **proposed**. Placeholders stay on, so sending stays blocked until Anvesh sets them `ready`.

## 5. Files changed since the first run (all uncommitted)

smart-human: `smart_human/agent/tools/insight.py`, `tools/runtime.py`, `smart_human/api/agent_worker.py`, `smart_human/agent/platform_seed.py`, `prompts/auditor.md`, `prompts/writer.md`, `prompts/investigator.md`, `assets/limits_local.toml`, `smart_human/config/staging.toml`, `tests/agent/fixtures/make_staging_users.py`, `tests/agent/test_handover.py`, `tests/agent/test_platform_seed.py`. agent-platform: none.

## 6. Optional track: a real staging user (owner approval required)

Not part of the done criteria. Do not start it without a written yes from the owner naming the user.

**Update, 22 Dec 2026.** The 100 stage users now load from their user ID alone, through the source kind `stage_v1`. Their
profile pages are under `md/profiles/`, and the raw SMS, emails and API data come from the stage tables. The steps and
approvals are in **`STAGE_USERS_TESTING.md`**.

`[agent] source` in `staging.toml` is now `stage_v1:{user}`. For TEST01–05 nothing changes: their prepared folders under
`agent/users/` are used first, and that was checked locally. After the redeploy, confirm that one TEST user still builds and
runs exactly as in §3.

The bullets below still describe the full path, where the pipeline's facts folder is published to the prepared place.

What the owner has to settle first:
- **Which user, and who approves.** The earlier decision was that real dev users (13WF, 1Ztq) are loaded only after approval. A real user's SMS, emails and credit report would go to the model (Vertex AI in `goodscore-stage`) and the web-search tool; confirm that is allowed for staging and that the T4 query rule (no personal data in a query) still holds.
- **Where the data is.** Raw staging data is under `gs://goodscore-profile-stage/smart-human/raw/...` and the pipeline writes its outputs through the profile service. The agent reads a pipeline **output folder** in the `facts_v1` layout (`n3` messages, `n4` labels, `n5` events and ledger, `n6` documents, `n7` categories, `n8` bureau and app data, `n9` profile) plus a `source.toml` map. Someone has to name the bucket path that holds that folder for the chosen user. It is not the raw folder.

What the code needs (so the owner can see what "approval" switches):
1. The folder copied or readable at `facts_v1:gs://…/{user}`.
2. The user added to `allowed_users` in `staging.toml`.
3. The folder has **no** `fixture_marker` file, so the service treats it as real, and it will be refused until `allow_real_users = true`. That flag is the single switch; flip it only for the approved run and flip it back after.
4. No real value in logs, `STAGING_RUN_RESULTS_*.md` or git: report counts and finding IDs only, never names, numbers, account or policy digits.

Compatibility: the tools read any user in that layout. A user missing the profile page, the credit report, the emails or the documents already works (TEST02, TEST04, TEST05). Unknown message types or senders show up as `label_gaps` in the area-discovery step; the report lists them. That is the signal that the label crosswalk needs rows, and it is useful output from a real user.

## 6a. Done criteria

- Both services redeployed from the new image; smoke tests pass; the worker still rejects unauthenticated calls.
- TEST01–TEST05 each ran `insight_user_run` to a closed review on staging.
- Each check in §3 is answered pass or fail, with evidence, in `STAGING_RUN_RESULTS_2.md`.
- `insight_send` answered `blocked` for every user. No token or personal data is in any file.
- `allow_real_users` is still `false` unless §6 was approved and then reverted.
