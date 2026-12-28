# Cursor: ship the breadth fixes, deploy to staging, run five users on the staging agent platform

Status: handover from Claude · 28 Dec 2026 · smart-human branch `cards-quality-cost` (**uncommitted**, HEAD 55d5ed3), agent-platform branch `smart-human-client-0.6.0` · Written for: the engineer (Cursor agent) who merges, deploys and validates.

Scope of the test: **breadth and coverage of the insights, depth, and accuracy by reading.** The send gate and validation are out of scope. `insight_send` stays blocked.

## How to use this doc (read first)

There are **two tracks**. Do Track 1 first; Track 2 only after the owner says go.

- **Track 1: Cursor-orchestrated run (no deploy).** Cursor drives the platform twin locally, exactly as the system behaves, for the five users, and measures coverage, depth and accuracy. The steps are in **`CURSOR_ORCHESTRATED_RUN.md` §4b** (updated for this round) and §11-§12 below. This is the test of the code in the working tree. It needs no deploy, no seed and no `allowed_users` change.
- **Track 2: merge, deploy, and run on the staging agent platform (§2-§6, §9-§10).** It needs the owner's yes at each step.

**What is deployed on staging is not confirmed.** The last record is the 22 Dec end-to-end deploy of the older sessions flow (`STAGING_RUN_RESULTS.md`). The cards flow on the platform was merged (PR #10, client 0.6.0) but there is no record here that the services were redeployed or reseeded with it, and `gcloud` could not list the services from this machine (the login has expired). **Step 0 of Track 2 is therefore a preflight:** after `gcloud auth login`, read the latest revision of `smart-human-agent` and `smart-human-agent-worker`, and check the seeded agents on the platform (the `card_investigator`, `cards_gap` and `finding_support` agents and the `insight_cards_run` intent must exist, with the current `maxOutputTokens`). If the cards flow is already deployed and seeded from the merged main, skip the deploy and reseed in §5, but still redeploy after PR D-F merge, because the catalogue and config are service-side assets.

## 0. Rules (the owner's; they still apply)

- **Real people.** The five users below are real stage users. Their data stays on this machine and in GCP stage. Repo docs, PRs and chat carry **counts, topic labels and 4-character prefixes only**, never a name, amount, account or policy digit, never a full id. Full ids are in `runs/.sheet_ids.txt` (git-ignored; do not copy them into any tracked file).
- **Ask the owner before:** committing or pushing; merging a PR (you never self-merge); publishing the client; seeding staging; deploying; adding users to `allowed_users`; setting `allow_real_users = true` (set it back after). A paid run needs the owner's yes and an agreed cost: about $1.2–1.6 a user, $8 for five, with a $3 cap per run.
- **Never** pass `--prod`, never print a token, never put a secret in a file.
- **Nothing hard-coded.** No user, lender, bank, merchant, amount or date in a prompt, an asset, a check or a test. Every pattern is a general class. `python -m pytest tests/agent/test_no_overfit.py -q` must stay green.
- The local `smart_human/config/staging.toml` holds real ids and `allow_real_users=true`. **Do not commit it.** Commit only a version with `allowed_users` unchanged and `allow_real_users=false`.

## 1. What this round found (14 stage users, counts only)

Run: 14 users through the platform twin (`platform_cards`, Gemini). $10.29 in total, $0.30–$1.00 a user, 105–404 s. The owner's sheet lists 3–4 top issues for each of the 14 users (47 in all) and 375 insights in total. Compared by topic cue:

| Finding | Evidence |
|---|---|
| **P1. The sweep drops raw-data patterns.** The sweep reads only the profile page, so a pattern that lives in the messages (a bill, an expiry, a blocked account, a scam link, a repeating debit) is answered `not_enough_data` and nothing searches for it. | 457 of 625 catalogue checks (73%) were `not_enough_data`; the raw data holds the entity for every missed topic (10 to 2,000 matches). |
| **P2. Missing general classes.** The catalogue (47) had no class for service-bill dues, restricted or dormant accounts, exposed credentials, repeating same-payee debits, vehicle papers and toll tag, refused or lapsed cover, held or stuck money, merchant-device fees. | 20 of the 47 sheet topics fell in these classes. |
| **P3. One empty turn ended a run.** An empty `MAX_TOKENS` turn in the optional gap step stored nothing; the next step failed `not_ready` and the whole chain stopped before the grouping, audit and review. | 2 of 14 runs ended with 5–7 unaudited drafts. |
| **P4. Cards run out of budget before they submit.** | 62 cards ended "no cards_submit call" across 4 users; `part_mismatch` 131, `dossier_ledger no_ledger` 102, `bare_constant` 74 tool errors. |
| **P5. Depth is flat.** Every finding is depth 3, `d4` is 0, 0–3 priced, 0 of 8 leads accounted. | All 14 users. Not changed in this round. |

Result of the fixes on 4 users (same users, three runs): topics found by cue 6 → 7 (first probe version) → **10 of 14**; cards answered 28–36 → 54–62; live findings 9–15 → 16–20; cost $0.74–0.87 → $1.22–1.60 (+45–80%); time 281–344 s → 421–484 s. Still missed on those four: a utility-bill topic, a repeating-debit topic, two account-safety topics. The new cards ran for them and answered "no": that is a search and model issue, not a missing card.

## 2. Code to merge (all in smart-human, uncommitted)

Split into PRs so each can be reviewed; each PR needs its tests green. Order matters.

| PR | What | Files |
|---|---|---|
| A. Dossier data fixes | A combined cell keeps the row's as-of date, not the opened date; blank EMI/tenure/rate filled from the bureau record so the implied rate derives. | `smart_human/agent/dossier/md_facts.py`, `dossier/prepare.py` |
| B. Checks | T6 checks 19 (widened hand-off), 21 (cash-flow direction), 22 (amount owed is not a saving), 23 (past deadline). | `tools/t6_propose/checks.py`, `t6_propose/__init__.py` |
| C. Story merge | `depth_rank`, `merge_members` (keep the deepest, keep apart a finding whose move the merge drops), `join_same_evidence`. | `steps/s_cards_package.py`, `tools/cards_platform.py`, `tools/cards_stage.py` |
| D. Breadth | `_probe_cards` (one search card per pattern the sweep could not settle; config `breadth_extra.pattern_probe`, now 36); sweep log keeps `evidence_ids` and `why`; gap step carries on when it stored nothing; 8 new general catalogue entries; `dossier_ledger` no-ledger error steers to `t1_search`. | `tools/cards_platform.py`, `steps/s05_cards.py`, `assets/catalogue.json`, `assets/investigator_cards_v1.json`, `tools/t7_dossier/__init__.py` |
| E. Caps and seed | Output caps by role (`stage` 16000, `card` 24000, `support` 8000, `audit` 12000), `card_tool_calls` 16, auditor cap in the seed; `submit_verdict` takes `reason` as the fix when none is given. | `assets/investigator_cards_v1.json`, `platform_seed.py`, `tools/runtime.py` |
| F. Descriptions | The edits in §3. | `assets/tool_descriptions_v1.json` |

Gate for every PR: `python -m pytest tests -q` (now 325 passed, 1 skipped); `python -m smart_human.agent.platform_seed --dry-run` shows `skipped: []`. Tests for D are `test_a_pattern_the_sweep_could_not_settle_becomes_a_search_card` and `test_the_probe_is_capped_and_can_be_switched_off` in `tests/agent/test_cards_quality.py`.

## 3. Tools and their descriptions

**No new tool, no new input or output shape.** The OpenAPI spec and the client package need no change for this round, so **do not bump the client** for D–F. (The earlier 0.6.1 client in `clients/js` is a separate owner decision; see §5.)

Every tool already has an entry in `assets/tool_descriptions_v1.json` (`platform_seed` raises `SeedError` for a missing one). Three entries changed; keep the rest of each entry as it is:

1. **`insight_cards_build`** (plan-only). After "...for each uncovered checker lead," it now says "add one search card (group patterns) for each catalogue pattern the sweep could not settle from the profile page (up to the configured cap)"; after the `Out:` list it adds "Round gap carries on with no gap cards when the gap step stored nothing." Format stays: when to call, `In:`, `Out:`, `Errors:`.
2. **`dossier_ledger`.** Adds before `Errors:`: "When the profile has no ledger sections the error says so: do not call it again for this person, search the raw messages with t1_search."
3. **Probe-card question text** (not a tool description, but what the card agent reads): generated in `_probe_cards`. It says to search the raw messages and records with the search tools, answer only for this pattern (a different topic is a "no"), name the item, amount and date, and stop within about six tool calls. If you change this wording, re-run one user and compare.

Check after the PR: `platform_seed --dry-run` lists every tool with a description and nothing skipped. New or changed descriptions need the same shape: what it does and when to call it, `In:`, `Out:`, what not to do, `Errors:`.

## 4. agent-platform changes (separate repo, separate PR)

Do these on a branch off the current agent-platform branch. Each is small. Do not change anything else.

**4.1 Retry an empty length-capped turn (P3).** File: `src/clients/agent/ai-sdk/ai-sdk-agent-client.ts`, next to the `pause_turn` continuation loop (it already sends a paused turn back). Add: after a call, when the last step's raw finish reason is the provider's length stop (`MAX_TOKENS` / `length`) **and** the step has no text and no tool call, call the model once more with the same messages and `maxOutputTokens` raised by half (capped by a config value, default 32000). One retry only; count it as a model turn so the run's limits still apply; log it at `warn` with the agent id. Tests in `ai-sdk-agent-client.test.ts`: empty length stop then a good answer returns the good answer; two empty stops return the empty reply (no loop); a non-empty length stop is not retried; the retry counts toward `maxTurns`. Why: 15 of 15 empty model turns in one run, and 5–14 per user in the 14-user run, were length stops, and one in the optional gap step ended a whole chain.

**4.2 Do not let an optional step's failure end the chain (P3).** The seed already marks the gap steps `optional=True` in `platform_seed.step(...)`. Confirm in the platform that a failed optional step lets the plan continue to the next step; if a TOOL step that follows an optional AGENT step fails with a tool error (here `not_ready`), the plan must still run the later steps that do not depend on it. Smart-human now stores an empty gap so the build step succeeds; this check is the platform-side guard. Write a test with a plan whose optional agent step fails and whose next tool step then errors.

**4.3 (optional, ask the owner)** When an agent step's tool-call budget is nearly used (last call), append one line to the next turn: "Your tool budget is almost used: hand in your answer now." This addresses the 62 cards that ended without a submission. It changes agent behaviour for every agent, so measure it on two users first.

Gate: `node_modules/.bin/gs typecheck` clean and `gs test` green. Report the PR; do not merge it.

## 5. Deploy to staging

Work in order. Stop and report on any auth or IAM error; do not work around it.

1. **Owner:** `gcloud auth login`; `gcloud config get-value project` prints `goodscore-stage`.
2. **Local gate:** smart-human `python -m pytest tests -q`; agent-platform typecheck and tests.
3. **Merge the PRs** (the owner merges). Pull the merged main.
4. **Client:** if the published client matches the 0.6.0 spec, skip. The modified `clients/js` files (0.6.1) are only needed if tool shapes changed; they did not in this round. Publish only with the owner's yes; see `PUBLISH_CLIENT.md`.
5. **Rebuild and redeploy** both services (`smart-human-agent` with `APP_SERVICE=agent`; `smart-human-agent-worker` with `APP_SERVICE=agent-worker`, authenticated, timeout 1800, concurrency 1) exactly as in `CURSOR_STAGING_RUN.md` §3 and `CURSOR_DEPLOY_AND_TEST.md` §2.4. The catalogue and the config are service-side assets, so **the new revision is what carries D and E**. Deploy agent-platform if 4.1 merged.
6. **Reseed (ask the owner first).** Agent rows change (`maxOutputTokens`, card call limit):
   ```
   python -m smart_human.agent.platform_seed --dry-run
   python -m smart_human.agent.platform_seed --api https://agent-platform-api.stage.goodscore.io --model <the model id the last run used>
   ```
   Expect `skipped: []` and the same tool, agent and intent counts as the last seed (the dry-run printed 93 rows to write and none skipped). Confirm `TOOL_BASE_URLS` still holds the smart-human entry first.
7. **Switch staging to the cards flow** only with the owner's yes: `[agent] investigator_mode = "platform_cards"`.

## 6. Run five users on the staging agent platform

**Users.** Five of the 14 sheet users, chosen to cover business, salaried, farm and thin-data profiles. Take lines **2, 4, 5, 10 and 13** of `runs/.sheet_ids.txt`. Before the run:
- Check data in stage for each (profile page, SMS, emails, API record, attachments): `APP_ENV=staging python -m smart_human.agent.sources.stage locate --user <id>` (no model calls). All five must show a profile and SMS.
- Add the five ids to `allowed_users` in the **deployed** staging config and set `allow_real_users = true` for the run, **with the owner's written yes naming the five**. Set it back to false after.

**Per user:**
1. Build the context with the trigger, `--force`.
2. Send the cards intent, `insight_cards_run`, and wait for the chain (about 8 minutes a user; the platform fans out cards). Do not run more than 3 users at once.
3. Read the result from `gs://goodscore-profile-stage/smart-human/agent/runs/<user>/<context_id>/` (`run.json`, `trace.jsonl`, `findings.jsonl`, `coverage.jsonl`, `costs.json`, `cards/`). Copy it to a local, git-ignored folder `runs/stg-<prefix>/`.
4. `python -m smart_human.agent.twin_report --out runs/stg-<prefix> > runs/stg-<prefix>/report.json` and `python -m smart_human.agent.twin_insights --out runs/stg-<prefix>` (if `twin_report` does not read a platform folder, open `cards/` and `counts` directly and tell the owner).

**Pass bars (per run, then across five):**

| Check | Pass |
|---|---|
| Chain completes | 5 of 5 end with review queued; none stops after the cards stage |
| Catalogue | 55 of 55 answered for at least 4 of 5; patterns the sweep marks `not_enough_data` get a `patterns` card (up to 36) |
| Cards | at least 70% of built cards answered; "no cards_submit call" under 20% |
| Live findings | 12–25 per user; every finding depth 3 or more |
| Topic coverage | against the owner's sheet (local only): at least 60% of its top issues for each of the five users found as a finding title or its first claim |
| Accuracy | read every finding: no inverted direction, no past deadline presented as upcoming, no owed amount as a saving; list failures by class |
| Cost, time | at most $1.8 and 600 s a user; total under $9 |
| Errors | 0 request errors; empty model turns under 8 a user |

**Compare** with the twin result on the same user (`runs/orch11` equivalents, local): the platform run should be as good. If a user is worse on the platform, check first for a retry that did not happen (4.1), a tool-call budget that ended a card (4.3), and the token budgets in `platform_token_budget`.

## 7. Report (counts only)

Write `docs/agent-v1/STG_5USERS_RESULTS.md` with: setup (revisions, seed counts), one table of the pass bars above per user, the miss list by class and cause (plumbing, tool, model, wording), what failed and where, and a go/no-go line against §6. **No name, amount, account digits, lender or full id.** Label users A–E. Stop after the report; the owner decides what is fixed next.

## 8. Known gaps this round did not fix

- Depth: no finding reaches depth 4, almost none are priced, and 0 of the 8 checker leads are accounted. Next lever: a deeper card step and a stronger model for it; wording matters most here.
- Still missed on four users: a utility-bill topic, a repeating-debit topic, an exposed-credentials topic and a locked-exchange topic. The new cards ran and answered "no", so look at the search the card made (`trace.jsonl`) before changing a pattern.
- The "records show no …" answer is accepted without checking that a search ran.
- A bureau-versus-letter rate gap can be read as an error, not a change.
- About 2 in 10 audits still end on `MAX_TOKENS`.
- 22–29 `part_mismatch` errors a user (the card agent names the wrong part): consider reading the part from the request id.

## 9. Working tree and commit plan (everything is uncommitted)

The branch is `cards-quality-cost` on top of main at 55d5ed3 (PR #10 merged). All of this round's work, and the earlier fixes 1-33, is in the working tree of the smart-human repo on this machine. **Work from this working tree; do not re-create the changes.** agent-platform is clean on `smart-human-client-0.6.0`.

Map of every changed file to a PR (create the branch for each from main, `git add` only its files, run its gate, open the PR, leave it for the owner):

| PR | Files |
|---|---|
| 0. Cards flow, earlier fixes 1-33 (the base for A-F; one PR) | `smart_human/agent/steps/s05_cards.py` (sweep log fields are part of D), `smart_human/agent/tools/insight.py`, `tools/t2_profile/__init__.py`, `tools/t7_dossier/__init__.py` (ledger text is part of D), `smart_human/agent/llm/vertex_gemini.py`, `smart_human/agent/platform_twin.py`, `smart_human/agent/twin_report.py`, `smart_human/agent/twin_insights.py`, `assets/reference.json`, `assets/roles.toml`, `assets/gate.json`, `prompts/cards/investigate_card.md`, `prompts/cards/support.md`, `tests/agent/test_platform_seed.py`, `tests/agent/test_platform_twin.py`, `tests/agent/test_t6_cards_checks.py` |
| A | `dossier/md_facts.py`, `dossier/prepare.py` + their tests in `tests/agent/test_cards_quality.py` |
| B | `tools/t6_propose/checks.py`, `tools/t6_propose/__init__.py` + tests |
| C | `steps/s_cards_package.py`, `tools/cards_platform.py` (`consolidate_check`), `tools/cards_stage.py` (`apply_group`) + tests |
| D | `tools/cards_platform.py` (`_probe_cards`, gap tolerance), `steps/s05_cards.py` (sweep log), `assets/catalogue.json`, `assets/investigator_cards_v1.json` (`pattern_probe`), `tools/t7_dossier/__init__.py` + the two probe tests |
| E | `assets/investigator_cards_v1.json` (caps, `card_tool_calls`), `platform_seed.py`, `tools/runtime.py` |
| F | `assets/tool_descriptions_v1.json` |
| Docs | the five `docs/agent-v1/*.md` listed untracked (`CARDS_ENGINE_MERGE_PLAN`, `CARDS_ON_PLATFORM_PLAN`, `CARDS_QUALITY_COST_PLAN`, `CURSOR_ORCHESTRATED_RUN`, `CURSOR_STG_5USERS_HANDOVER`, `STAGE_INSIGHT_GENERIC_FIXES`) |
| Client (separate, owner's call) | `clients/js/*` (0.6.1) and `.gcloudignore` |

Several files carry changes for more than one PR (`cards_platform.py`, `investigator_cards_v1.json`, `s05_cards.py`, `t7_dossier/__init__.py`). Split with `git add -p`, or merge those PRs into one if the split is not clean; the gate is the tests, not the split. If you merge them into one PR, say so in the description.

**Never commit:** `smart_human/config/staging.toml` (local: real ids in `allowed_users`, `allow_real_users=true`, `investigator_mode="platform_cards"`; `git checkout` it for the PR branch, or stage only a clean copy), anything under `runs/`, and `runs/.sheet_ids.txt`.

PR descriptions end with the attribution line the owner uses; no user data in any description.

## 10. agent-platform change 4.1 in detail

File `src/clients/agent/ai-sdk/ai-sdk-agent-client.ts`. The pause loop is at `while (result.steps.at(-1)?.rawFinishReason === 'pause_turn')` after `let result = await callModel(modelMessages)`. `callModel` takes the messages and uses `input.maxOutputTokens` (line ~263). Change:

1. Give `callModel` a second argument `maxOut = input.maxOutputTokens` and use it in the `maxOutputTokens` line.
2. After the first call and **before** the pause loop (and again inside it after each continuation), add a helper `emptyLengthStop(result)`: true when `result.steps.at(-1)?.rawFinishReason` is the provider's length stop (the raw value is `MAX_TOKENS` for Gemini, `length` or `max_tokens` for others; compare case-insensitively against a small set), and `result.text` is empty, and the last step has no tool calls.
3. If true and `retried === false` and `tracker.nextTurn().mode !== 'STOP'` and no `tracker.failure()`: set `retried = true`, log `warn` (`{...input.ctx, modelId}`, `'empty length-capped turn; retrying once with a larger output cap'`), compute `bigger = Math.min(Math.ceil((input.maxOutputTokens ?? 8192) * 1.5), EMPTY_RETRY_MAX_OUTPUT_TOKENS)` (a module constant, 32000, overridable by config), `result = await callModel(modelMessages, bigger)`, push to `results`. Only one retry per run.
4. Everything after (usage sum, response messages) already handles several results; check `sumUsage` counts both calls.

Tests in `ai-sdk-agent-client.test.ts` (mock model): (a) first call empty with a length stop, second returns text: the reply is the second text and total usage is both calls; (b) both calls empty: returns empty, exactly 2 calls; (c) a length stop with text is not retried; (d) a length stop with a tool call is not retried; (e) `maxTurns` 1: no retry; (f) `maxOutputTokens` on the second call is 1.5 times the first, capped at 32000. `gs typecheck`, `gs lint` and `gs test` green.

## 11. Reproduce and compare locally before deploying (no cloud)

The twin runs the same chain on this machine with Gemini, and reads stage data. Use it to check each PR before it is deployed. Needs `gcloud` login (owner) and the raw-data cache.

```
export APP_ENV=staging AGENT_SOURCE_CACHE=$PWD/runs/.stage_cache
python -m smart_human.agent.platform_twin --user <id> --source "stage_v1:<id>" --investigator-mode platform_cards --llm gemini --out runs/<folder>
python -m smart_human.agent.twin_report --out runs/<folder> > runs/<folder>/report.json
python -m smart_human.agent.twin_insights --out runs/<folder>
```
`twin_report` prints to stdout; redirect it. Insights go to `runs/<folder>/insights.md` (local, personal data). Counts only in chat and docs. `python -m smart_human.agent.sources.stage locate --user <id>` prints data counts with no model call.

Local reference runs on the same users (do not open unless needed; they hold personal data): `runs/orch9` (14 users, before), `runs/orch10` (4 users, first probe), `runs/orch11` (4 users, with the new classes), summary table `runs/orch9/summary.md`.

## 12. Comparing with the owner's sheet

The sheet (Overview tab, 47 top issues for the 14 users, plus one tab per user with all 375 insights) is the reference. Its ids are 4-character prefixes. The Google Sheets connector reads it in this session; in yours, ask the owner for a CSV saved as `runs/sheet_insights.csv` (git-ignored). Method per user: list the sheet's top issues by general topic label; for each, read our `insights.md` and mark found (a finding whose title or first claim is the issue), partial (mentioned inside another finding), or missed; for each miss tag the cause: plumbing (no card, card unfinished), tool (search found nothing), model (card answered no), wording. Keep the table in `runs/`, and put only counts and class names in the results doc. The keyword-cue script I used (`runs/.cmp.py`) holds user-specific cues: keep it local and do not commit it; reading the findings is the real measure.

## 13. Sign-off checklist for the owner

- [ ] PRs 0, A-F merged; tests 325+ passed; seed dry-run `skipped: []`.
- [ ] agent-platform PR for 4.1 (and 4.2 test) merged; typecheck, lint and tests green.
- [ ] Staging redeployed (both smart-human services, agent-platform if changed); reseeded; `TOOL_BASE_URLS` entry present.
- [ ] Five users run on the staging agent platform; pass bars in section 6 filled in per user.
- [ ] `STG_5USERS_RESULTS.md` written, counts only, users labelled A-E.
- [ ] `allow_real_users` set back to `false`; the five ids removed from the deployed `allowed_users` if the owner wants; `runs/.stage_cache` deleted.
