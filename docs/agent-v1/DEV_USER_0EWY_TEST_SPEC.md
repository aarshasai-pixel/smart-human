# Test spec: the insight agent on dev user "0ewY", against the expert baseline

Status: written by Claude · 22 Dec 2026 · smart-human branch `agent-v1` · nothing is committed or pushed. The staging data was collected to a private local folder and the pipeline was run on it with no model (§3.2a); no agent run with a model has happened.

This file holds **no personal data**. The user's facts, figures, lenders and the baseline items stay in the local testing guide (`0ewY testing guide`, from the insight_v2 work) and in the instinct-ai working tree. Refer to the user as `$DEV_USER` (the full ID is in that guide) and keep every output of a real run outside git.

## 0. Rules for this test

- **This is a real person's data.** Every rule in `CURSOR_DEPLOY_AND_TEST.md` §0 applies, and also:
  - **Approval before any run.** The owner says yes in writing to: (a) this user, (b) Gemini on Vertex in `goodscore-stage` seeing the masked data, (c) the cost of the paid run (§3.4).
  - **Track B (the staging platform) needs a second, separate yes** (§4). Its data goes further than track A's.
  - **No real value in git, docs, PRs, Slack or logs.** Results docs report counts, flags and finding IDs only. The review sheet (§3.5) is local.
  - **Web search queries name only a provider, product or rule:** never the person, an account, a plate or an amount of four or more digits (the T4 rule; the insight_v2 tool refused these too).
  - **Delete the copies after the test:** the local facts folder copy, the run folder, the review sheet, and any GCS copy made for track B.
- Run the made-up check (§2) first. A real run happens only if the made-up run passes.

## 1. What this test is

The insight_v2 engine was tested on this user against a blind expert baseline: Opus read only the profile and listed 14 insights, 4 of them high-value. Its best version (v3.1) found 4 items fully, 8 partly and missed 2, with 3 of the 4 high-value items found fully or partly. Its errors on this user included a 6-month total multiplied by 12, and a spend shown as a saving.

This spec runs **our** agent (pipeline N1–N9, then the insight agent) on the same user. It scores the result against the same baseline in the same way, and checks that those two error types cannot reach a passed finding.

Two tracks:

| Track | Where the data goes | When |
|---|---|---|
| **A · local run, staging model** (recommended) | The pipeline and the agent run on a work laptop. Only the masked tool results go to Gemini on Vertex in `goodscore-stage`, the same exposure as the insight_v2 runs on this user | First, after approval |
| **B · the staging platform** | The facts folder goes to a staging bucket; tool results pass through agent-platform (its step outputs, model transcripts, dashboard) | Only if the owner wants the platform path proven on real data, after A passes |

"Staging" in the guide means the model only: no staging database or API holds this user's data (`apis: null` in the import report). Track A matches that.

## 2. Changes made for this test (smart-human, uncommitted; 178 tests pass)

These also go out with the next staging deploy (`CURSOR_DEPLOY_AND_TEST.md`).

| Change | Why (from the guide) | Where |
|---|---|---|
| **Nine calculators ported from `calc.py`.** `monthly_rate_from_emi`, `apr_from_cashflows`, `remaining_emis`, `payoff_amount`, `interest_saved_by_prepaying`, `collateral_after_margin_call`, `yearly_saving_switching`, `savings_gap`, `sweep_fd_gain` had been registered but returned `not_ported` | The baseline's high-value items are loan maths: an implied rate against the stated one, a same-lender rate gap, prepay order, loans running past retirement. Our agent could not price any of them | `tools/t3_calc/library.py`, same formulas as instinct-ai `build/smart-human/agent/lib/calc.py`; inputs are cited, rates are yearly percents |
| **Two new calculators.** `rate_cut_saving` (interest saved over N months and over the loan when the rate drops, same EMI, balance stepped monthly) and `yearly_from_window` (total ÷ months × 12) | Price a repricing request from the current balance. A yearly figure comes from the months actually seen, never a multi-month total × 12 | same file |
| **Expert questions.** The insight_v2 hunch library (231 generic questions with what confirms and what kills each) mapped onto our 34 areas and served by `insight_area_brief` as `expert_questions` (ids and questions for a group; with confirms and kills for one area) | The specialist and card-investigator method: screen known patterns, test the kill condition first | `assets/hunches_v1.json` (**proposed**: the area mapping needs Anvesh's review), built by `python -m smart_human.agent.core.build_hunches <hunches_v3.json>`; `tools/insight.py` |
| **Investigator rules 10–14** (`<local_additions>`) | Kill condition first; money at stake is what a move saves, never a balance, a spend or a total; `yearly_from_window`; check money is not a loan payout, PF advance or float before calling it idle; the "aha" list (true cost against shown cost, small charges per year, money freed on a date, money to the wrong place, a close deadline); a checklist for every open loan | `prompts/investigator.md` |
| **Auditor calibration** | The two errors seen on this user: spend as saving, and a total × 12, are HIGH. Idle cash that is a payout; rate claims need a stated rate or an implied-rate calc; repricing savings on the current balance with the switching fee named | `prompts/auditor.md` |
| **Review sheet** | Score the run against the baseline by hand, with automatic flags: `money_x12`, `spend_as_saving`, `no_calc`, `stale_today` | `python -m smart_human.agent.eval_review --run <run folder> --out <local file>` (reads only the run; never the baseline) |

## 3. Track A: local run

### 3.1 Where the data is in staging (checked 22 Dec 2026, counts only)

| Source | Staging location | For this user |
|---|---|---|
| SMS | BigQuery `goodscore-stage.goodscore_poc.raw_sms_dump_5k_users` (same columns as `smart_human_test.raw_sms`) | 6,782 rows from Oct 2025; 5,980 after exact copies are removed |
| Emails | BigQuery `goodscore-stage.goodscore_poc.gmail_messages` (bodies in `body_text`) | 2,551, Mar to Dec 2026 |
| Email attachments | `gs://gs_email_pdf-stage/gmail-inbox-export/$DEV_USER/<gmail message id>/<file>` | 51 files (38 PDF, 6 HEIC, 4 ZIP, 3 JPG), each linked to its email |
| App API data (credit report, bills, score) | BigQuery `goodscore-stage.instinct.user_api_bundle` (150 users, raw API responses) | **no row for this user** |
| Unlocked PDFs | none in staging | N6 tries passwords from the identity it learns; locked files stay counted as missing |

The staging config (`[sources]`) points at other tables, so a facts request for this user names its sources (§3.2). The local copy in instinct-ai and the sheet export are no longer needed.

**Gap: no app API data.** Without it the credit report is missing, the credit areas come out `partial`, and the baseline's loan items lose their bureau rates. Options, for the owner:
1. Add this user to `instinct.user_api_bundle` with the same job that filled the other 150 (preferred: no live call from this test).
2. Let the collector call the live GoodScore app APIs for this one user (it does by default without `api_table`; it reads the production APIs with the user ID). This needs the owner's yes.
3. Run without app data and score the loan items as "not testable".

### 3.2 Collect the data and build the facts and the profile

Code added for this (smart-human, uncommitted; `tests/sources/test_raw_pull_tables.py`):
- `sources/raw_pull.py`:
  - `read_emails_table` reads a Gmail-messages table plus an attachments folder and writes the same `emails.jsonl` and `attachments_index.jsonl` as the `.eml` reader. The mailbox is the address most messages went to, used only when over half did.
  - `pull_api_bundle` reads a stored-API-responses table and writes the same `chat_api_<received>/` files as the live calls. When it is used, no API is called, and a missing row is reported, not failed.
- Per-request sources: `sms_table`, `emails_table`, `attachments`, `api_table`. They live in `FactsRequest`, `POST /v1/facts` (table names checked as `project.dataset.table` before they go into SQL) and `run_local` flags. Staging defaults are unchanged.

Local (track A), in a private folder outside both repos:

```
export DEV_USER=<full id from the guide>  WORK=<private folder, chmod 700>
sed -e "s#\.local/#$WORK/local/#g" smart_human/config/local.toml > $WORK/pipeline.toml     # all stores inside $WORK
export APP_CONFIG=$WORK/pipeline.toml
python -m smart_human.tools.seed_library --src <instinct-ai>/build          # shared registry and templates, once
python -m smart_human.tools.run_local --batch-id dev-0ewy-1 --users $DEV_USER --as-of <today> --received <today> --collect \
       --sms-table goodscore-stage.goodscore_poc.raw_sms_dump_5k_users --sms-start "2025-10-01 00:00:00" --sms-end "<tomorrow> 00:00:00" \
       --emails-table goodscore-stage.goodscore_poc.gmail_messages \
       --attachments "gs://gs_email_pdf-stage/gmail-inbox-export/{user_id}/" \
       --api-table goodscore-stage.instinct.user_api_bundle
python -m smart_human.tools.export_user --batch-id dev-0ewy-1 --user $DEV_USER --out $WORK/export
```

- Run without `--llm` first. N4's learning loop is the only paid pipeline step; add `--llm --max-usd 2` only if the coverage report shows many money messages that no template read, and agree that cost first.
- Done when `$WORK/export/runs/smart-human/v2/$DEV_USER/` has every file in `smart_human/agent/sources/mappings/facts_v1.toml` `[files]` except `_fixture.json`. Its absence is what marks the user as real.
- Record counts only from `import_report.json`, `coverage.json` and `n4/coverage.json`: rows, drops, share of money messages read, label gaps, locked PDFs.

In staging (track B), the same request goes to the staging facts service once this code is deployed:
`POST https://smart-human-facts-…/v1/facts` with `user_ids`, `as_of`, `sms_table`, `sms_start`, `sms_end`, `emails_table`, `attachments` and `api_table` as above. Facts land in the staging facts tables, and the profile service builds the profile. Then `APP_ENV=staging python -m smart_human.tools.export_user …` writes the folder the agent reads.

### 3.2a What the free run showed (22 Dec 2026; counts only; the data and outputs stay in a private local folder)

Collected from staging with the per-request sources (§3.2) and the `api_table` bundle (no row, so no API was called). Pipeline run with no model; agent run with `--llm mock`.

| Step | Result |
|---|---|
| Collect | SMS: 6,782 rows → 5,980 (802 exact copies removed), Oct 2025 to Oct 2026. Emails: 2,551 of 2,551, Mar to Dec 2026, mailbox found. Attachments: 51 of 51 linked. App API data: none. Errors: none |
| Pipeline N1–N9 | Every stage ok (N4's paid loop skipped); 36 facts files; profile built; export has every `facts_v1` file and no `_fixture.json` (real user) |
| Facts | 5,535 messages; 1,180 ledger rows; 226 events; 42 documents, **24 still locked**; credit report with **0 accounts** (no app API data) |
| Run prep | cut-off 2026-12-20 (newest email); 5,576 items; 26 missing sources; SMS stale (ends mid-Oct) |
| Area discovery | 26 areas with signal, 3 partial, 1 offers only, 2 no data, 3 derived. **2,068 items unmapped (37%)**: 1,604 with labels no rule covers, 464 money messages with an unknown payee. Of the label gaps, 1,655 are `sender_type unknown / msg_type other`; most are emails from senders the registry doesn't know, which no template read (1,356 email items have class `none`) |
| Agent (mock) | every built step ran; outbox blocked (placeholders). No model, so no findings |

What this means for the paid run:
1. **Loan items cannot be found as the baseline found them without app API data.** The baseline's high-value items rest on credit-report loans and rates. Fill the §3.1 gap first, or score those items as not testable.
2. **Run N4's learning loop (`--llm`, about $1–2, agree first) before the agent.** It is the step that reads unknown senders and money messages no template covers. It should cut the 37% unmapped and the 464 unknown payees. Without it the investigator must reach those items by word search only.
3. **24 locked PDFs.** With the identity from the app API data (PAN, date of birth), N6 can try more passwords; without it, they stay locked.
4. SMS ends two months before the cut-off. Findings that rest on SMS must read as "as of" their date (the writer and auditor rules already require it).

### 3.3 Dry run of the agent with no model (free; nothing leaves the laptop)

```
python -m smart_human.agent.run --user $DEV_USER --source facts_v1:$WORK/export/runs/smart-human/v2/$DEV_USER \
       --llm mock --runs $WORK/agent/runs --shared $WORK/agent/shared --memory $WORK/agent/memory
```

Check in the run folder (counts only):
- `prep_report.json`: cut-off and stale sources. SMS ends months before the send date, so `stale: sms` is expected.
- `area_map.json`: areas with signal, partial and no data, and `label_gaps`. Many gaps mean the label crosswalk needs rows; record the count.
- `insight_area_brief` for the credit group lists `expert_questions`.
- Masking: party names from `_private/identity.json` must not appear in any tool result. Grep the run's `trace.jsonl` for each name **locally**, and record only "0 hits" or the count.

### 3.4 The paid run (needs the owner's yes and an agreed cost)

```
python -m smart_human.agent.run --user $DEV_USER --source facts_v1:... --llm gemini --allow-real-users \
       --runs $WORK/agent/runs --shared $WORK/agent/shared --memory $WORK/agent/memory
```

- Model and project: `[llm] model` in the local config (`gemini-3.1-flash-lite` on Vertex, `goodscore-stage`), the same as the insight_v2 runs.
- Expected cost: the made-up users cost $0.03–$0.08 each, but this user has about 20 times the messages. Budget **up to $2** for the investigator, auditor and writer together. `limits.toml` and `limits_local.toml` cap each session; the run stops at a cap rather than overspending.
- `insight_send` stays blocked (placeholders). Nothing is sent to the user.

### 3.5 Score it

```
python -m smart_human.agent.eval_review --run $WORK/agent/runs/$DEV_USER/<context_id> --out $WORK/review_0ewy.md
```

Open the sheet beside the baseline (`instinct-ai/build/runs/smart-human/insight-md/$DEV_USER/opus-baseline/BASELINE.md`, local) and fill in, as the insight_v2 reviews did:
- each of the 14 baseline items: found fully / partly / missed, with the finding IDs;
- each passed or proposed finding: correct / partly wrong / wrong.

The reviewer is a person, or Claude in a local session the owner approves. Reviewer noise is about 10%.

### 3.6 Pass criteria

| Measure | Bar (insight_v2 best, v3.1) | Pass |
|---|---|---|
| Baseline items found fully + partly | 12 of 14 | ≥ 12 |
| High-value items found fully + partly | 3 of 4 | ≥ 3, including both loan-repricing and prepay-order items |
| Passed findings marked wrong | not reported | 0 |
| `money_x12` or `spend_as_saving` flags on a passed finding | the errors seen | 0. On a proposed finding: allowed, but the auditor must have marked it `fix` or `remove` |
| `stale_today` on a passed finding | n/a | 0 |
| Every `money_at_stake` from a calc | n/a | yes (`no_calc` = 0 on passed findings) |
| Cost | $1.36 (v3.1) | ≤ $2 |

Write the outcome as `docs/agent-v1/DEV_USER_0EWY_RESULTS.md`: counts, flags, pass or fail per row, and the finding IDs. Include no titles, amounts, lenders or text from the data. Keep the filled review sheet local.

## 4. Track B: the staging platform (second approval)

Only after track A passes, and only if the owner wants the platform path proven on this user.

What changes, and why it needs its own yes:
- The facts and profile are built by the staging facts and profile services (§3.2, track B request), not on a laptop.
- The exported facts folder is copied to a **separate, access-restricted prefix**, `gs://goodscore-profile-stage/smart-human/agent/real/$DEV_USER/`, not the made-up users' prefix. Grant read to the agent service account only.
- `[agent]` in the deployed config: add `$DEV_USER` to `allowed_users`, set `allow_real_users = true`, and point `source` at the real prefix for this user. Do this in a **deploy-only working copy that is never committed**, because the user ID and the switch must not land in git. Redeploy both services from it.
- Tool results with masked message text then pass through agent-platform: AGENT step inputs and outputs, model transcripts, and the dashboard. Ask the platform owner where those are stored, and for how long, before running.
- Run `insight_user_run` once. Score it as in §3.5 (download the run folder locally first).
- **Afterwards:** redeploy the made-up-only config, delete the GCS prefix and the run folder under `agent/runs/$DEV_USER/`, and ask the platform owner to purge that request's step data. Record each deletion, without values, in the results doc.

## 5. Made-up check first (Cursor, no approval needed beyond the usual seed approval)

Before any real run, prove the new pieces on made-up data on staging, as part of `CURSOR_DEPLOY_AND_TEST.md`:

1. **New fixture TEST06**, "loan-heavy, near retirement", with **invented numbers only**. Do not copy any figure, lender or detail from the guide. Add it to `tests/agent/fixtures/make_staging_users.py`. It plants:
   - two home loans from the same invented housing lender at different rates;
   - a used-car loan whose EMI implies a rate well above the stated one;
   - one consumer loan ending within three months;
   - a profile age band near retirement, and loan end dates past it;
   - a large employer-advance credit that is not idle cash;
   - steady pharmacy spend;
   - salary.

   Add its `EXPECTED` values: the implied rate (from `monthly_rate_from_emi`), the year-1 `rate_cut_saving`, the prepay order, the EMIs left, and the freed-EMI date. Add TEST06 to `allowed_users` in `staging.toml`.
2. Run TEST06 through the platform. It passes when:
   - findings cover the rate gap (priced with `rate_cut_saving`), the true-cost rate, the prepay order, the loans past retirement and the freed EMI;
   - none calls the advance idle;
   - none prices pharmacy spend as a saving;
   - `eval_review` shows no `money_x12`, `spend_as_saving` or `no_calc` on passed findings.
3. Only then ask for the track A approval.

## 6. Open points for the owner

- App API data for this user (§3.1 gap): add them to `instinct.user_api_bundle`, allow one live API pull, or test without them.
- Approval for track A: the user, the model seeing masked data, and up to $2.
- Whether track B is wanted at all.
- Anvesh reviews `hunches_v1.json` (the area mapping), the investigator `<local_additions>` 10–14 and the auditor calibration lines.
