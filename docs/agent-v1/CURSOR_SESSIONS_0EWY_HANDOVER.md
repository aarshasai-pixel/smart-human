# Cursor handover: the investigator in sessions; client 0.4.0; a staging rerun for user 0ewY

> **Superseded for publishing and testing (23 Dec 2026):** publish with `CURSOR_PUBLISH_AGENT_V1_2.md` (this release plus
> the area-rules sheet, one image), then test with `CURSOR_STAGE_TEST_0EWY_V2.md`. §0 and §1 below still describe the
> sessions changes.

Date: 23 Dec 2026. Branch `agent-v1` in smart-human; nothing is committed. 201 tests pass, 1 skipped.

Read this first. Each step marked **OWNER'S YES** waits for the owner's explicit approval in chat: one approval for one
step, which does not carry over to the next. Never print or store a token. Put tokens only in environment variables.
Never run `platform_seed --prod`.

---

## 0. Privacy rules for this test

User `0ewYAcXtze77gAWMQIkX` is a real person.
- **Repo files, chat messages and logs may contain only:** counts, IDs (run, context, finding and item IDs), area names,
  finding kinds, depths, check numbers, audit verdicts, costs and times.
- **They must not contain:** finding titles, claim text, amounts, lender or merchant names, message text, or profile lines.
  Read those in the run folder in the staging bucket, and write a review sheet only outside the repo
  (`eval_review --out` to a path outside the repo).
- The privacy guard (`[agent] allow_real_users = false`) stays on except during the one approved run.
- Do not copy anything about this user into prompts, assets or tests. The changes below are general on purpose. If a
  result tempts you to add a rule about this user's lenders or bills, stop and report it instead.

---

## 1. Why: what was wrong, and what changed

The last staging runs on 0ewY gave 1–6 findings. A prompt-only reading of the same profile listed about 20 candidates.
The transcript showed five causes:

| # | Cause | Change | Files |
|---|---|---|---|
| 1 | One conversation covered 28 areas. Each turn sent 100–290k tokens, and the trim kept only the newest 6 tool results, so the profile was rarely in view. | **Sessions.** One conversation per area group (credit, income, work, bills, spend, protection, save, legal), then `unmapped`, then a `closing` session for cross-area findings (D4 and opportunities). Each session gets only its areas, the profile sections that match its keywords (numbered, up to 60k chars), the checker findings and the findings so far. Each has its own call budget (60 / 45 / 60), a share of the 1500 s, and its own transcript `investigator/<name>.json`. A retried task skips finished sessions and resumes a cut one. `--investigator-mode single` keeps the old way. | `steps/s05_investigator.py`, `assets/investigator_sessions_v1.json` (new), `llm/agent_loop.py`, `tools/insight.py`, `run.py` |
| 2 | On a page-only run (stage tables, no structured profile), a profile value could not be cited: `fact:` IDs are refused, so profile-based findings were impossible. | **`page:<key>#L<n>` citations.** `t2_profile_page(section)` returns numbered lines and `cite_as`, with `next_offset` paging. T6 accepts `page:` IDs and warns when a claim rests only on page lines. The auditor checks them by opening only that section. | `tools/t2_profile/__init__.py`, `tools/resolve.py`, `model/ids.py`, `tools/t6_propose/*`, `prompts/auditor.md`, `platform_seed.py` |
| 3 | Areas were closed after one search with limit 5, with no `t1_get`. The finish gate accepted that. | **`nothing_found` needs reading.** For an area with items, `record_coverage(status="nothing_found")` needs `dismissed`: at least min(3, items) entries `{id, reason}`. Each item must have been read with `t1_get` in this run and belong to the area. Each reason is one of `promo, old_resolved, duplicate, not_users, informational, no_action`. Otherwise the call returns `not_read` with sample IDs to read. | `tools/runtime.py` |
| 4 | T6 accepted repeats, empty actions, and kinds outside the list. Its rejections did not say how to fix. | **Check 10** (card): `kind` from the list; numbered `action` steps unless the kind is `question`, which needs `questions`. **Check 11** (one issue, one finding): rejects the same key with the same title, or the same key, kind and named subject, unless `related` lists the earlier finding. Check 2 and the subject check now say what to cite or which subject values exist. | `tools/t6_propose/checks.py`, `__init__.py` |
| 5 | Tables-mode items were all "person unknown". High thinking cost more and found no more. The auditor stopped at 455k tokens against a 400k limit. | Bureau and app items are tagged as the holder's (`holder_sources`). Investigator effort is `medium`. Auditor `max_tokens` is 900k. | `assets/person_rules.json`, `steps/s03_person.py`, `assets/limits.toml`, `assets/limits_local.toml` |

The prompt `prompts/investigator.md` was rewritten (version 2). It covers sessions, `page:` citations, `t1_get` before
judging, the dismissed list, one issue per finding, and a general expert checklist. The old local additions 1–25 are
folded in. Nothing in it is about one user.

New tests: `tests/agent/test_sessions.py` covers the plan, the session bundle, run and resume, single mode, `page:`
lines, citing a page line, the `nothing_found` reading rule and holder tagging. The T6 tests also cover checks 10 and 11.

---

## 2. Package: `@arthvit/smart-human-client` 0.4.0

The 37 routes are unchanged: no route was added or removed. Six operations changed their schema or description:
`t2ProfilePage`, `t6ProposeFinding`, `recordCoverage` (new `dismissed`), `t3Calc`, `insightLoadProfile`,
`insightCoverage`. The spec is already regenerated, and `package.json` is set to 0.4.0. `node check.mjs` passes, and
`npm pack --dry-run` shows the 0.4.0 tarball.

### 2.1 Check (free)

```bash
cd /path/to/smart-human
python -m pytest tests -q                                   # 201 passed, 1 skipped
python -m smart_human.agent.api_spec --version 0.4.0 --out clients/js/openapi.json --js clients/js/spec.js
git diff --stat clients/js                                  # no change: the committed spec matches the code
cd clients/js && npm install && node check.mjs && npm pack --dry-run
```

### 2.2 Publish (**OWNER'S YES**)

Follow `PUBLISH_CLIENT.md`: from `clients/js`, with `NODE_AUTH_TOKEN` set in the environment, run `npm publish` (it goes to
GitHub Packages). Check that the version page shows 0.4.0.

### 2.3 agent-platform (**OWNER'S YES** to push)

Work in repo `agent-platform`, branch `smart-human-insight-tools`.
1. Set `"@arthvit/smart-human-client": "0.4.0"` in `package.json`.
2. Run `pnpm install`, then build and test as the repo's README says.
3. Commit locally, and push only with the owner's yes.

If the staging platform cannot be redeployed with 0.4.0 before the test, the test can still run. The investigator runs
inside the worker and does not go through the platform. One limit: the platform agent `coverage_fill` would not know the
`dismissed` field, so it could not close areas with `nothing_found`. Note this in the results.

### 2.4 Reseed agents and tools (**OWNER'S YES**)

The seed sends the new prompts (investigator v2 for `area_investigator` and `coverage_fill`, the auditor with `page:`
checks) and the new tool descriptions from `clients/js/openapi.json`. The copies in staging date from 21 Dec, so they
are stale.

```bash
python -m smart_human.agent.platform_seed --dry-run                      # check: "skipped": [] and 37 tools
python -m smart_human.agent.platform_seed --api https://agent-platform-api.stage.goodscore.io --model gemini-3.1-flash-lite
```

Never use `--prod`.

---

## 3. Rebuild and redeploy both services (**OWNER'S YES**)

Use the same steps as `CURSOR_STAGING_RUN.md` §"deploy" (Cloud Build, then the same image twice). Tag the image
`smart-human:agent-v1-sessions-1`.

```bash
gcloud builds submit --project goodscore-stage --region asia-south1 --tag <registry>/smart-human:agent-v1-sessions-1 .
# then the two `gcloud run deploy` commands from CURSOR_STAGING_RUN.md with this image:
#   smart-human-agent         (tool service)  -> https://smart-human-agent-lvtccjnlha-el.a.run.app
#   smart-human-agent-worker  (worker)        -> https://smart-human-agent-worker-lvtccjnlha-el.a.run.app
```

After the deploy, run these smoke checks. All are free.
- The worker still refuses a call with no auth.
- `GET` health on both services answers.
- On the tool service, `insight_context` for `TEST01` builds a context, and `t2_profile_page` with `section="1"` returns
  lines that start with `L1| `.

---

## 4. Free checks on 0ewY before paying for a run

Run these from a machine that can read the stage tables, with `APP_ENV=staging` and ADC. Nothing is sent to a model.

```bash
python -m smart_human.agent.sources.stage locate --user 0ewYAcXtze77gAWMQIkX     # where each part is: counts and dates only
python -m smart_human.agent.sources.stage build  --user 0ewYAcXtze77gAWMQIkX     # into the local cache; prints the report
python -m smart_human.agent.run --user 0ewYAcXtze77gAWMQIkX --source stage_v1:0ewYAcXtze77gAWMQIkX --llm mock \
       --runs /tmp/sh-0ewy/runs --shared /tmp/sh-0ewy/shared --memory /tmp/sh-0ewy/memory
```

The mock model makes no calls, so the investigator ends right away. What you are checking is the plan.

```bash
python - <<'EOF'
import glob, json
run = sorted(glob.glob("/tmp/sh-0ewy/runs/0ewYAcXtze77gAWMQIkX/*/"))[-1]
s = json.load(open(run + "investigator_sessions.json"))
print(s["mode"], [r["session"] for r in s["sessions"]])
EOF
```

Report the following, as counts only:
- the session names in order;
- areas per session;
- the profile mode (`page_only` is expected in tables mode);
- the share of items that are unmapped;
- items tagged `holder`, `family` and `unknown` (bureau and app should now be `holder`).

Delete `/tmp/sh-0ewy` afterwards.

**Data source.** Run in tables mode (`stage_v1` with no prepared folder), as last time, so the result can be compared.
Do not publish this user's full pipeline folder to the bucket: the 0ewY guide says to keep it local. The owner may
decide otherwise later; ask, and do not assume.

---

## 5. The staging run on 0ewY

| Step | Action | Approval |
|---|---|---|
| 1 | Add `0ewYAcXtze77gAWMQIkX` to `[agent] allowed_users` in `smart_human/config/staging.toml`. Prefer this to `[stage] allow_users = true`, which opens all 100 users. | **OWNER'S YES** |
| 2 | Set `[agent] allow_real_users = true` in staging. | **OWNER'S YES** |
| 3 | Agree the cost. The investigator's hard stop is `[investigator] max_usd = 8.0`, shared by all sessions. The expected cost on `gemini-3.1-flash-lite` with medium effort is about $1–3 for the investigator, plus the auditor at about $0.05 per finding. Ask the owner for a cap, suggested $3 in all. If they want it lower, set `max_usd` in `assets/limits.toml` before building the image, and note it. | **OWNER'S YES** |
| 4 | Run `python -m smart_human.agent.trigger --user 0ewYAcXtze77gAWMQIkX --send --force`. | after 1–3 |
| 5 | Watch `gcloud run services logs read smart-human-agent-worker --region asia-south1 --limit 50` and the run folder `gs://goodscore-profile-stage/smart-human/agent/runs/<context_id>/`. If the cost passes the cap, stop the job (stopping a job also stops its running node). | |
| 6 | **Turn off** steps 1–2 straight after the run, even if it failed, and redeploy the config. | |

---

## 6. What to collect (counts and IDs only)

From the run folder:

1. **`investigator_sessions.json`**, for each session:
   - `session`, `stopped`, `finished`;
   - `tool_calls`, `cost`;
   - `proposals`, `findings_added`.
2. **Trace** (`trace.jsonl` or `trace.jsonl.d/`), for each session (the events between `session:start` and
   `session:end`):
   - the number of `t1_search`, `t1_get`, `t2_profile_page`, `t3_calc` and `t6_propose_finding` calls;
   - errors grouped by code (`not_read`, `weak_check`, `bad_input`, and so on).
3. **T6 rejections**, as counts by check number (1–11). Check 10 and check 11 are new: say how often each fired, and
   whether the model fixed the finding afterwards.
4. **`coverage.jsonl`**:
   - rows by status;
   - for `nothing_found` rows, the number of `dismissed` entries and the reasons used.
5. **`findings.jsonl`**:
   - the count;
   - counts by area, kind and depth (D1–D4);
   - the number whose claims cite `page:` lines, and the number that cite only `page:` lines;
   - the number of opportunity kinds (`avoid`, `recover`, `switch`, `use_existing`, `claim`, `entitlement`, `protect`).
6. **Audit**:
   - verdicts by type;
   - for any auditor that stopped, the token count and the reason.
7. **Totals**: wall time, investigator cost, auditor cost, and total cost.

Score the findings with `python -m smart_human.agent.eval_review --run <local copy of the run folder> --out <path outside the repo>`.
Compare them, locally, with the earlier runs and the prompt-only list of about 20. The repo gets only counts:
- matched;
- new and valid;
- missed (by area);
- wrong.

Write a results section at the end of `STAGING_RUN_RESULTS.md`, with counts only.

---

## 7. Pass criteria

| Check | Pass |
|---|---|
| Sessions | Every planned session ran or was cut by the budget with a reason. None ended in `error:`. Group sessions mostly `finished=true`. |
| Reading | Every group session made `t1_get` calls. No `nothing_found` row without `dismissed` on an area with items. |
| Findings | At least 10 kept after dedupe (the last runs: 1–6). At least 2 at D3–D4. At least 1 opportunity kind. No two findings about the same issue. |
| Citations | Profile-based claims cite `page:` lines. The auditor could check them (no "cannot open citation" verdicts). |
| Audit | No auditor stopped on tokens. At least 60% of findings pass or pass with edits. |
| Cost and time | Under the agreed cap. Investigator under 1500 s. Whole run under 30 min. |

If the findings stay low while the reading checks pass, report which sessions found nothing and their coverage reasons.
That points at the data (tables mode) rather than the agent.

---

## 8. Against overfitting (after 0ewY, each run **OWNER'S YES**)

Run the free checks in §4 on 2–3 other stage users with different shapes. From `stage list`, pick:
- one loan-heavy user;
- one with mostly UPI and little credit;
- one with few SMS.

If the owner agrees the cost, run one of them on staging the same way. Report the same counts. Pass means the sessions
behave the same way: they read before closing, they have no duplicates, and their citations are checkable.

---

## 9. Files changed (all uncommitted on `agent-v1`)

**smart-human:**
- `smart_human/agent/steps/s05_investigator.py`
- `smart_human/agent/assets/investigator_sessions_v1.json` (new)
- `smart_human/agent/llm/agent_loop.py`
- `smart_human/agent/tools/insight.py`
- `smart_human/agent/tools/runtime.py`
- `smart_human/agent/tools/t2_profile/__init__.py`
- `smart_human/agent/tools/resolve.py`
- `smart_human/agent/model/ids.py`
- `smart_human/agent/tools/t6_propose/__init__.py`
- `smart_human/agent/tools/t6_propose/checks.py`
- `smart_human/agent/assets/person_rules.json`
- `smart_human/agent/steps/s03_person.py`
- `smart_human/agent/assets/limits.toml`
- `smart_human/agent/assets/limits_local.toml`
- `smart_human/agent/prompts/investigator.md`
- `smart_human/agent/prompts/auditor.md`
- `smart_human/agent/platform_seed.py`
- `smart_human/agent/run.py` (`--investigator-mode`)
- `clients/js/openapi.json`, `clients/js/spec.js`, `clients/js/package.json`, `clients/js/README.md`
- tests:
  - `tests/agent/test_sessions.py` (new)
  - `test_t6.py`, `test_handover.py`, `test_service.py`, `test_h14_runtime.py`, `test_orchestrator.py`,
    `test_platform_seed.py`
  - `fixtures/mock_investigator.json`

Earlier uncommitted work on this branch is still there: the `stage_v1` source and Cursor's fixes. Commit only when the
owner asks, and never commit run output or anything from §0's "must not contain" list.

**agent-platform:** only the package pin in §2.3.
