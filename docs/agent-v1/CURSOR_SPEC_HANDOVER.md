# Cursor spec: bring the Agent v1 handover into smart-human

Status: ready for Cursor · 21 Dec 2026 · branch `agent-v1` (smart-human) · no commits unless the owner asks.

## 0. What this is

Anvesh handed over the Agent v1 work in git:
- repo `instinct-ai`, branch `anvesh/agent-v1-handover`, commit `a41b998`, folder `build/agent/`;
- start with `build/agent/HANDOVER.md`.

The handover holds:
- the specs;
- the config files we had as placeholders;
- two prompts: `investigator.md` and `verify_support.md`. The owner has reviewed both, and the config files (D3).

This doc lists every change to smart-human that the handover needs, in build order. Each work item gives the reason, the files, the exact change and the tests that prove it.

**Get the handover files** (read-only, do not switch the instinct-ai working tree):

```bash
cd ~/Documents/GitHub/instinct-ai
git fetch origin anvesh/agent-v1-handover
mkdir -p /tmp/handover && git archive a41b998 build/agent | tar -x -C /tmp/handover
# files are now in /tmp/handover/build/agent/{HANDOVER.md,config,prompts,specs}
```

**Rules for this work** (they come from the specs and the owner):
- **Made-up data only.** Never load a real user's files, and never send real data to a model or to web search. Tests use invented fixtures such as TEST01.
- **No personal data in git, logs or test fixtures.**
- **Numbers come only from code** (rule A1). Do not weaken a T6 check to make a test pass.
- **Nothing is dropped silently** (rule A8). Every new skip or refusal must return `{error, reason}` or a recorded placeholder.
- **Run the tests after each work item:** `python -m pytest tests/agent -q`. All tests must pass: 89 passed and 1 skipped today, plus the new ones.
- **The package version changes once, at the end (H13).** Do not publish in between.

**Prefixes in this doc:**
- `A` = `smart_human/agent/`.
- `H` = `/tmp/handover/build/agent/`.

---

## 1. Decisions (owner, 21 Dec 2026)

| # | Question | Answer |
|---|---|---|
| D1 | Which output v1 reads | **This repo's pipeline output**, not the older `runs/smart-human/auto/` layout named in the handover's 00_SYSTEM §1. The agent reads the profile as the rendered page **`n9/profile_v1.1.md`**. It is also stored in Firestore `smartHumanProfiles.profile_md` (`smart_human/storage/sinks.py`). `n9/profile_v1.1.json` stays the source of citable `fact:` IDs, and the n3–n9 files stay the raw data for T1. The handover's `area_rules_v1.json` is kept exactly as Anvesh wrote it: a label crosswalk (H3) turns this repo's labels into the rules' vocabulary. **Tell Anvesh** that v1 differs from his 00_SYSTEM §1 here. |
| D2 | How the investigator runs | **Open.** See §1.1: option A is recommended. H1–H10, H12 and H13 are needed whatever the answer, so Cursor builds those first and H11 last. |
| D3 | The draft files (areas_v1, domains, profile_warnings, verify_support) | **Reviewed by the owner and ready to use.** When copying, set each file's `status` to `reviewed 21 Dec 2026` (JSON) or `status: ready` (prompt front matter). There is no draft tracking and no send block for them. |
| D4 | Area rules for bureau, app and document items | **Written in §1.2.** Claude proposed them from the specs and this repo's item types; Anvesh checks them. |

### 1.1 D2: how the investigator runs (options)

**The problem.** The investigator prompt is written for **one long session**. In the spike, a user took 200–219 tool calls and cost $4.3–5. The phases run in order, and old tool results are trimmed from context. At 3–6 s per model turn, that is 10–20 minutes.

On agent-platform, an AGENT step has these limits:
- 120 s per attempt, 3 attempts, resuming from the transcript;
- per-step limits on tool calls and model turns (defaults 6 and 8), which are deployment-wide;
- template plans have no loops.

| Option | How it works | For | Against |
|---|---|---|---|
| **A. Hybrid ✅ recommended** | The platform starts the run and does everything after the investigator. smart-human runs the investigator as one session behind Cloud Tasks, the same way the profile build runs today (`storage/tasks.py`, `api/profile.py`, a 1800 s worker). When it finishes, smart-human sends a second platform request for review. | Runs the prompt exactly as it was written and measured. No AF_CONFIG change and no agent-platform code change. Reuses a pattern that is already deployed. | The investigator's turns are not on the platform dashboard; they are in our trace, and a summary goes into the review request. Each user makes two platform requests, linked by `context_id`. Cloud Tasks allows at most 30 min per call, so the session must fit in that (the spike fits). |
| B. Split on the platform | 9 group steps (phase 1), then one cross step (phases 2–5). This is the earlier H11. | Everything shows on the dashboard. | Needs AF_CONFIG raised to about 40 calls and 40 turns for the whole deployment. Each step must finish within 3 × 120 s, and the cross step (about 60–80 calls in the spike) probably won't. No context is shared across areas. The prompt behaves differently from the spike, so the spike's numbers no longer apply. |
| C. One platform step per area | 34 small steps plus a cross step. | Each step is small. | The cross step has the same problem as B, and the plan gets long. |
| D. Change agent-platform | Long-running agent activity with heartbeats. | The most faithful. | A platform change, and its owner's call. |

**If A** (the default unless the owner says otherwise), H11 becomes:

- **Platform intent `insight_user_run`:**
  - `s1` `insight_context`;
  - `s2` `insight_investigate_start`, a new tool: side effect, returns at once with `{context_id, job: "queued"}`.

  The plan ends there, with response template `insight_investigation_queued`.
- **`insight_investigate_start`:**
  - route `POST /v1/insight/investigator/start`, operationId `insightInvestigateStart`;
  - sets the active pointer to `investigating`;
  - enqueues a Cloud Task that calls `POST /v1/insight-worker/investigate` with `{context_id, user}`;
  - refuses if the pointer is already `investigating`.
- **The worker:**
  - a new value `APP_SERVICE=agent-worker` in `smart_human/api/serve.py`: gunicorn `-w 1 --threads 1 --timeout 1800`, the app at `smart_human.api.agent_worker:app`, internal ingress, Cloud Run IAM;
  - it runs `steps/s05_investigator.run(ctx)` with our `agent_loop`: one session, `limits.toml` as given, context trimming (H9), the status line and the finish gates (H10);
  - it resumes from the stored transcript if Cloud Tasks retries;
  - then it runs the code steps (coverage, dedupe, safety) and calls `trigger.send_request` with intent `insight_review` and inputs `{context_id, summary}`.
- **Platform intent `insight_review`:** a template plan with the auditor and writer AGENT steps (skipped while their prompts are missing), then `insight_close`. Later, `insight_send`.
- **Settings:** new `[agent]` keys `worker_url` and `tasks_queue`, added to `missing("agent")`.
- **Tests:**
  - start → task enqueued (fake queue) → the worker runs with the mock LLM → `insight_review` request body built;
  - a retried task resumes, and does not start again from the beginning.

### 1.2 D4: area rules for bureau, app and document items (proposed)

These go in `A/assets/area_rules_sources_v1.json` with `"status": "proposed by Claude 21 Dec 2026; Anvesh to check"`. The rows are matched in order; the first match wins. `record.*` means the bureau tradeline's fields: `type, status, overdue, max_dpd, outstanding, closed`.

| # | Source | Match | Areas |
|---|---|---|---|
| 1 | bureau | `msg_type = score` | report_error |
| 2 | bureau | tradeline: `record.overdue > 0`, or `record.max_dpd > 0`, or `record.status` is one of written_off, settled, suit_filed, wilful_default, doubtful, loss or sub_standard | credit_overdue, report_error |
| 3 | bureau | tradeline: `record.type` contains "credit card" | credit_cards |
| 4 | bureau | tradeline: `record.type` contains "gold" | gold_loan |
| 5 | bureau | tradeline: `record.type` contains "bnpl", "pay later" or "consumer" and the account is open | paylater_shopping |
| 6 | bureau | tradeline: open (`closed` empty) with `outstanding > 0` | due_soon, costly_loan |
| 7 | bureau | tradeline: closed | report_error |
| 8 | bureau | `msg_type = enquiry`, if the adapter emits enquiries (it doesn't today: add them to `facts_v1.py` if `n8/bureau.json` has them) | loan_applications |
| 9 | app | `msg_type = bill` with an `overdue` amount > 0 | credit_overdue, due_soon |
| 10 | app | `msg_type = bill` | due_soon |
| 11 | app | `msg_type = subscription` | mandates_subscriptions |
| 12 | doc | `doc_type = card_statement` | credit_cards |
| 13 | doc | `doc_type = loan_document`, or a sanction letter, key fact statement or loan agreement | costly_loan, due_soon |
| 14 | doc | `doc_type` is noc, no_dues_certificate, closure_letter or settlement_letter | report_error, credit_overdue |
| 15 | doc | `doc_type = insurance_policy` | insurance |
| 16 | doc | `doc_type = payslip` | income, employer_contributions |
| 17 | doc | `doc_type = tax_form` | govt_tax |
| 18 | doc | `doc_type = bank_statement` | `noise` with how `source_document`. Its rows are already in the ledger, so the document itself is counted but not investigated. |
| 19 | any | no row matched | `unmapped`, tag `label_gap` |

Why some of these rows are as they are:
- A closed or settled account goes to report_error because the T1 spec names "loan shown open after closure" and "settled account" as report-check cases.
- An open loan goes to costly_loan because the cost check needs every open loan; the investigator decides which ones are costly.

## 2. Drop-in files (copy, no code change)

| Handover file | Copy to | Notes |
|---|---|---|
| `H/config/howto_v1.json` | `A/assets/howto_v1.json` | Identical to ours already. Keep it as it is. The 17 entries still await approval (T5). |
| `H/config/profile_warnings_v1.json` | `A/assets/profile_warnings_v1.json` | The shape `{version, date, status, warnings:[{section, text, since, reviewed_by}]}` already works with `t2_profile/profile.py`, which reads `section` and `text`. Remove nothing; set `status` to reviewed (D3). |
| `H/config/area_rules_v1.json` | `A/assets/area_rules_v1.json` | Replaces our placeholder. The code changes are in H4. |
| `H/config/areas_v1.json` | `A/assets/areas_v1.json` | A new name. Delete `A/assets/areas.json` in H2. |
| `H/config/domains_v1.json` | `A/assets/domains_v1.json` | The new shape is handled in H7. |
| `H/config/limits.toml` | `A/assets/limits.toml` | The new keys are handled in H9. |
| `H/config/area_map_reference.py` | `A/steps/reference/area_map_reference.py` | A guide only. It is never imported by the build, and tests compare against it (H4). |
| `H/prompts/investigator.md` | `A/prompts/investigator.md` | Add the front matter below and keep the body verbatim. |
| `H/prompts/verify_support.md` | `A/prompts/verify_support.md` | Add the front matter (`status: ready`, reviewed 21 Dec, D3) and keep the body verbatim. |
| `H/specs/00_SYSTEM_v1.md`, `investigator_decisions_2026-12-20.md`, `T3_review_notes_2026-12-20.md` | `docs/agent-v1/` | 00_SYSTEM replaces ours; the differences are listed in §4. The other two are new. |

Front matter for the copied prompts. Our `assets.prompt()` reads it; the body stays exactly as Anvesh wrote it.

```markdown
---
status: ready            # both prompts (verify_support reviewed 21 Dec, D3)
version: 1
source: instinct-ai a41b998 build/agent/prompts/investigator.md
owner: Anvesh + Claude
---
```

---

## 3. Work items

### H1. Fix first: `record_coverage` can't see query IDs when the service runs as several processes (bug)

**Why.** `runtime._query_ids` reads `ctx.runs.read_jsonl(ctx.trace.key)`. In platform mode the trace is sharded (`<key>.d/…`), so the call finds nothing. Every `nothing_found` with query IDs then fails with `unknown_query` whenever the T1 call ran in another process or request.

**Change.**
- In `A/tools/runtime.py`, `_query_ids`: read events with `ctx.trace.read()`, which merges the shards, instead of `ctx.runs.read_jsonl(ctx.trace.key)`.
- Do not cache the result in `ctx.state` across requests: the context is shared across requests in the LRU.

**Test.** In `tests/agent/test_service.py`:
1. Make two `Service` instances on one store.
2. Call `t1_search` on instance 1.
3. Call `record_coverage(status=nothing_found, query_ids=[that q:])` on instance 2.
4. Assert it is accepted.

### H2. Areas: load `areas_v1.json` and use its `group` field

**Why.** The handover has 34 areas, each with `id, label, group, risk_tier, checkers, search_words`.
- There are 9 groups: bills, credit, cross, income, legal, protection, save, spend, work.
- Our invented `area_groups_v1.json` (6 groups) is no longer needed.

**Change.**
1. Add `AREAS = "areas_v1.json"` in one place (`A/core/assets.py`). Replace every `"areas.json"` with it:
   - `steps/s00_start.py` (`ASSETS`);
   - `steps/s02_area_discovery.py` (twice);
   - `tools/t6_propose/__init__.py`;
   - `tools/t5_howto/__init__.py`;
   - `core/assets.py` (`VALIDATORS`).
2. Delete `A/assets/areas.json` and `A/assets/area_groups_v1.json`.
3. Validator `_v_areas`:
   - each area needs `id`, `label` and `group`;
   - ids are unique;
   - `group` is one of the 9 groups;
   - `search_words` is a list of strings if present;
   - every area named in `area_rules_v1.json` (`areas`, and every `areas` list in the lookups) exists in areas_v1, plus the two special areas `noise` and `unmapped`. This last check also catches typos in the rules.
4. `A/tools/insight.py`: replace `area_groups(ctx)` so groups come from `areas_v1.json`: `{group: [area ids]}` in file order, default group `cross`.
   - `area_brief(by=group)` and `context_summary` use it.
   - Area-brief search words come from the area's `search_words`, not from the rules' classify words.
5. `A/platform_seed.py`: g-steps come from the groups in `areas_v1.json`.
   - Make one AGENT step per group that has an area (9 today).
   - Keep the step ids stable: `g_<group>`, not g1…g6.
   - The template's `dependsOn` and the `insight_run_done` template must still validate.
6. Area discovery's output (`area_map`) carries `group`, `risk_tier` and `search_words` for each area.

**Tests.**
- The assets validator accepts the handover file and rejects:
  - a duplicate id;
  - an unknown group;
  - a rules file naming an area that isn't in areas_v1.
- `area_brief(by="group", group="credit")` returns exactly the areas whose group is credit.
- The seed dry run produces 9 g-steps, and every step's `dependsOn` names earlier steps.

### H3. Profile as `profile_v1.1.md`, and the label crosswalk (D1)

**Why.** The owner chose this repo's output (D1), but the handover's rules speak another vocabulary.

| | Handover rules use | This repo has (N4/N5/N7) |
|---|---|---|
| Sender type | `bank, lender, card, bnpl, wallet, telecom, utility, govt_*, merchant_*, person, bureau, …` | N4 `sender_type`: `bank, card_issuer, lender_nbfc, loan_app, cooperative_society, insurer, telecom, utility_biller, merchant, payment_app, wallet, broker_investment, government, employer, credit_bureau, other, unknown` |
| Message type | one flat `type` (`emi_due, bounce_or_penalty, recharge_due, …`) | N4 `template_labels`: `event_type` + `status` + `account_type` + `alert_type` + `bill_category` + `document_type` + `case_type`, plus `message_class` and the N5 event `kind` |
| Payee type | `person, self_transfer, medical, food_delivery, lender, …` | N7 `group` / `category` / `role` (taxonomy v1, `n7_counterparties.py` `TAX`) |

#### H3a. The profile page

1. Add `profile_md` to `[files]` in `A/sources/mappings/facts_v1.toml`, set to `"n9/profile_v1.1.md"`.
   - `FactsV1.profile_md()` returns the page text, or `None` if the file is missing.
   - If the run folder has no file, the adapter may read Firestore `smartHumanProfiles/<user>.profile_md` through `smart_human/storage/sinks.py`, but only when `[agent] profile_from_firestore = true`.
2. The page is already masked (holder `SELF`, others as H-codes, people as P-codes, account last 4). Check that it never comes from a real user unless `allow_real_users` is set, the same rule as the rest of the adapter.
3. Uses:
   - **Investigator:** `profile_outline` in the inputs bundle (H5) is the page text, not the JSON outline.
     - If the page is over 40 KB, keep every `## ` heading and the "Known limits" section, and shorten the longest sections first, each to its first 40 lines plus `… (n lines cut: use t2_section)`.
     - Never cut silently: list the cut sections in `truncated`.
   - **New tool `t2_profile_page`:** `POST /v1/insight/profile/page`, body `{context_id, section?}`.
     - Returns the whole page, or one `## ` section by its number or title (`"9 Income"` or `"9"`).
     - Roles: all LLM roles.
     - In the seed, it replaces `insight_load_profile` in `profile_explainer`'s tools; `insight_load_profile` itself stays.
   - T2's `fact:` IDs and `t2_fact` stay on `profile_v1.1.json`: the page is for reading, the JSON is for citing. Add one sentence to the investigator scope note: "Cite profile values as fact: IDs from t2_fact, not from the page."
4. Fixture: extend `tests/agent/fixtures/make_test_user.py` so that TEST01 also gets `n9/profile_v1.1.md`, produced by running `smart_human/pipeline/nodes/n9_render.py` on the fixture's invented `profile_v1.1.json`. Do not hand-write it: the page must have the real renderer's shape.
5. Delete the `legacy_phase` stub's promise. Keep the file, but change its docstring to say that D1 (21 Dec) chose `facts_v1`.

#### H3b. The label crosswalk

**Format.** New file `A/assets/label_crosswalk_v1.json`, with `"status": "proposed by Claude 21 Dec 2026; check with Anvesh against the rules"`. Three ordered lists; for each item, the first row whose `when` matches wins.

Code: `A/sources/crosswalk.py`, function `to_rules_vocab(item, lab, event_kind, n7) -> {sender_type, msg_type, payee_type, direction}`.
- It replaces the empty `[crosswalk.*]` tables in `facts_v1.toml` and the current `_cross()` calls in `facts_v1.py`.
- The item keeps the original labels too, as `labels_raw`, so T1 can still filter by them.
- `when` keys may test:
  - `sender_type`, `event_type`, `status`, `account_type`, `alert_type`, `bill_category`, `document_type`, `case_type`, `message_class` and `direction`, from N4;
  - `event_kind`, from N5;
  - `n7_group`, `n7_category` and `n7_role`;
  - `has_amount`, `amount_role` (an `amt_<role>` fact), `institution_in` (a named list in the file) and `text_rx`.
  - A list value means "any of".

**Sender type** (`sender_type` rows):

| When | → rules `sender_type` |
|---|---|
| sender_type = bank | bank |
| sender_type = card_issuer | card |
| sender_type in lender_nbfc, loan_app, cooperative_society **and** institution in `bnpl_institutions` | bnpl |
| sender_type in lender_nbfc, loan_app, cooperative_society | lender |
| sender_type = insurer | insurer |
| sender_type = telecom | telecom |
| sender_type = utility_biller | utility |
| sender_type in payment_app, wallet | wallet |
| sender_type = broker_investment | investment |
| sender_type = credit_bureau | bureau |
| sender_type = government and bill_category = tax | govt_tax |
| sender_type = government and bill_category = traffic_challan | govt_fine |
| sender_type = government and alert_type = kyc | govt_id |
| sender_type = government and alert_type = fraud_warning | govt_alert |
| sender_type = government | unknown (words decide) |
| sender_type = merchant and n7_category in food delivery, dining out, cafés and snacks | merchant_food |
| sender_type = merchant and n7_category = groceries (online, quick commerce) | merchant_quick_commerce |
| sender_type = merchant and n7_group = Travel | merchant_travel |
| sender_type = merchant and n7_category in OTT and streaming, apps and software subscriptions, cloud storage | merchant_subscription |
| sender_type = merchant and n7_category = cashback and rewards | merchant_rewards |
| sender_type = merchant and n7_category = electronics | merchant_electronics |
| sender_type = merchant and n7_category = clothing and footwear | merchant_fashion |
| sender_type = merchant and n7_category = general shopping (online) | merchant_ecommerce |
| sender_type = merchant | unknown (an unknown merchant is not noise; words decide) |
| sender_type in employer, other, unknown, or missing | unknown |

`bnpl_institutions` is a list in the same file, matched on the normalised `institution`: Simpl, LazyPay, Amazon Pay Later, Flipkart Pay Later, ZestMoney, Snapmint, Paytm Postpaid, Mobikwik ZIP, ICICI PayLater, Axio. It is Claude's list, so the owner checks it.

**Message type** (`msg_type` rows, in this order):

| # | When | → rules `msg_type` |
|---|---|---|
| 1 | `text_rx` matches the N4 `OTP` pattern (`n4_label.py`) and **not** its `APPLICATION` pattern | otp |
| 2 | `text_rx` matches OTP **and** APPLICATION | loan_application |
| 3 | message_class in offer, marketing **and** sender (crosswalked) in lender, bnpl | loan_offer |
| 4 | message_class in offer, marketing **and** (sender = card or account_type = credit_card) | card_offer |
| 5 | message_class in offer, marketing | promo |
| 6 | event_type = application_update and status = rejected | loan_rejected |
| 7 | event_type = application_update and status = approved | loan_approved_pending |
| 8 | event_type = application_update and status = disbursal_reported | loan_disbursed |
| 9 | event_type = application_update | loan_application |
| 10 | event_type = credit_update | credit_report_pulled |
| 11 | event_type = alert and alert_type in overdue, collections, legal_notice | emi_overdue |
| 12 | event_type = alert and alert_type = bounce | bounce_or_penalty |
| 13 | event_type = alert and alert_type = low_balance | balance_alert |
| 14 | event_type = alert and alert_type = limit_breach | fee_warning |
| 15 | event_type = alert and alert_type = kyc | service_notice |
| 16 | event_type = alert and sender = telecom and not has_amount | data_usage |
| 17 | event_type = alert | other |
| 18 | event_type = bill and account_type = credit_card | card_statement |
| 19 | event_type = bill and sender = bnpl | bnpl_statement |
| 20 | event_type = bill and account_type = loan and amount_role = overdue | emi_overdue |
| 21 | event_type = bill and account_type = loan and status = paid | emi_paid |
| 22 | event_type = bill and account_type = loan | emi_due |
| 23 | event_type = bill and bill_category in mobile, broadband, dth and status = paid | recharge_done |
| 24 | event_type = bill and bill_category in mobile, broadband, dth | recharge_due |
| 25 | event_type = bill and bill_category = insurance_premium | insurance |
| 26 | event_type = bill and status = paid | bill_paid |
| 27 | event_type = bill and status in due, partial | bill_due_reminder |
| 28 | event_type = bill | bill_generated |
| 29 | event_type = mandate_update, or event_kind = upcoming_debit | mandate_upcoming |
| 30 | event_kind = failed_debit and (account_type = loan or payment_mode in nach, ecs) | bounce_or_penalty |
| 31 | event_type = transaction and n7_category = wallet top-up | wallet_topup |
| 32 | event_type = transaction and sender = bnpl and direction = debit | bnpl_spend |
| 33 | event_type = transaction and account_type = credit_card and direction = credit | card_payment |
| 34 | event_type = transaction and account_type = loan and direction = debit | emi_paid |
| 35 | event_type = transaction and direction = debit | debit |
| 36 | event_type = transaction and direction = credit | credit |
| 37 | event_type = balance | balance_alert |
| 38 | event_type = account_update and status in lapsed, matured and account_type = insurance | insurance |
| 39 | event_type = account_update | service_notice |
| 40 | event_type = case_update and case_type = insurance_claim | insurance |
| 41 | event_type = case_update | service_notice |
| 42 | event_type = document_update and document_type = insurance_policy | insurance |
| 43 | event_type = document_update and document_type = account_statement and account_type = credit_card | card_statement |
| 44 | event_type = document_update | service_notice |
| 45 | sender (crosswalked) starts with merchant_ and not has_amount | order_update |
| 46 | anything else | other |

**Payee type** (`payee_type` rows, from N7; empty when the message has no ledger row):

| When (n7_category / n7_role) | → rules `payee_type` |
|---|---|
| role = person, or category in transfers to people (unknown purpose), transfers from people (unknown purpose), transfers to family (support), remittances home, transfers from family, loan from a person | person |
| category = merchant payment (unknown what) and payment_mode = upi | person_or_unknown_upi |
| category = own accounts | self_transfer |
| group = Health | medical |
| category in fuel, cab and auto, public transport, FASTag and toll, parking; or group = Travel | fuel_transport |
| category in electricity, water, piped gas, LPG cylinder, broadband, DTH / cable, mobile recharge or postpaid | telecom_utility |
| category in dining out, cafés and snacks | restaurant_cafe |
| category = food delivery | food_delivery |
| category = groceries (online, quick commerce) | quick_commerce |
| group = Debt, except credit card bill payment | lender |
| counterparty is GoodScore | goodscore |
| group = Savings and investment | savings_investment |
| category = wallet top-up | wallet_topup |
| category in ATM withdrawal (cash), cash deposit | cash |
| anything else | empty (the rules then use the sender, words, or unmapped `money_no_payee`) |

**Direction:**
- If the crosswalked sender is `bnpl` and the direction is `debit`, use `bnpl_spend`. That is the direction value the rules' payee rows use for pay-later spends.
- Otherwise keep the N4/N5 direction, mapping `unknown` and `none` to empty.

**Known gaps**: report them in `label_gaps`; don't map them silently.
- `rent`, `society maintenance` and `domestic help wages` have no rules payee type. They reach `travel_rent_lifestyle` or `rentals` only through words.
- `employer` senders become `unknown`. Salary credits still reach `income` through the pair `(unknown, credit)`.

**Tests** (`tests/agent/test_crosswalk.py`):
- One invented N4/N5/N7 example per message-type row, each giving the expected rules value. Use a table-driven test: the table is the expected data.
- Through the rules: an invented
  - EMI bounce alert → bank_bounces;
  - Jio recharge reminder → telecom;
  - Simpl spend at a quick-commerce shop → paylater_shopping;
  - salary credit → income;
  - unknown-merchant promo with no fact word → noise.
- Every value in the crosswalk's output columns exists in `area_rules_v1.json` (sender types, message types and payee types it knows). This catches typos.
- **Coverage:** run area discovery on TEST01 and assert every item has an area, `noise`, or `unmapped` with a tag. Print the label values that fell to `label_gap` (A8).

### H4. Area discovery reads the real `area_rules_v1.json` (W2-02)

**Why.** Our `Rules` class in `A/steps/s02_area_discovery.py` reads keys that don't exist in the real file. The real file's keys and the logic that applies them are in `area_map_reference.py` (`label_area` and `area_of`).

**Key mapping** (real key → what `Rules` uses):

| Real key | Shape | Replaces |
|---|---|---|
| `noise_types` | list | same |
| `offer_types` | list | same |
| `lookup_1_type` | `{type: [areas]}` | `msg_type_rows` |
| `lookup_2a_pair` | `[{sender_type, msg_type, areas}]` | `pair_rows` |
| `generic_bill_types`, `generic_bill_area` (a list) | list, list | `bill_rows` |
| `lookup_3_payee` | `[{direction, payee_type, areas}]`; `direction` can be `bnpl_spend` | `payee_rows` |
| `lookup_2b_sender` | `{sender_type: [areas]}` | `sender_type_rows` |
| `lookup_4_words_classify` | `{area: [words]}` | `classify_words` |
| `word_only_areas` | list | same |
| `fact_words`, `money_words` | **regex strings**; compile them as they are | `fact_words` (was a word list) |
| `word_guide` | `{area: [words]}` | new: hints for the investigator. Add them to each area's `search_words` in `area_map`, without duplicates. |
| `unmapped_reasons` | `{reason: text}` | new: the allowed `unmapped` tags; the text goes into the area_map |
| `special`, `areas`, `labels`, `version`, `date` | | `areas` is checked against areas_v1 (H2) |

**Logic:** port `area_of` exactly, as a function of normalised fields. `et` = sender_type, `ty` = msg_type, `dir` = direction, `cc` = payee_type.

1. If `ty` is in `noise_types` → `["noise"]`, kind `noise`.
2. If `ty` is in `lookup_1_type` → those areas.
3. If `(et, ty)` is in `lookup_2a_pair` → those areas. A result of `["noise"]` means kind noise.
4. If `ty` is in `generic_bill_types` and `et` is not in `lookup_2b_sender` → `generic_bill_area`.
5. If `dir` and `cc` are both set and `(dir, cc)` is in `lookup_3_payee` → those areas. Matching is exact; there is no wildcard direction.
6. If `et` is in `lookup_2b_sender`:
   - if the sender's areas are `["noise"]` and `ty` is `debit` or `credit` → nothing (continue to step 7);
   - otherwise → those areas.
7. Words, used when there is still no area, or for an unknown promo (`et` is `unknown` or missing, and `ty` is in `offer_types`):
   - take the **top 2 areas, ranked by the length of their longest matching word**, matched with `(?<![a-z0-9])word(?![a-z0-9])` on the lowercased text;
   - if there is a hit, it **replaces** the areas; it does not merge with them (how = `words`);
   - with no hit, an unknown promo and no `fact_words` match → `["noise"]`, how `noise_unverified`.
8. If there is still nothing → `["unmapped"]`. The tag is `money_no_payee` when any of these hold, and `label_gap` otherwise (the reference calls it `none`, but `unmapped_reasons` names it `label_gap`):
   - `ty` is `debit` or `credit`;
   - the item has an amount;
   - `money_words` matches.
9. Word-only extra area: only when how is type, pair, sender or payee, and the areas are not `["noise"]`. Add the first of the top-2 word areas that is in `word_only_areas` and not already present. Add at most one.
10. Class:
    - `offer` when `ty` is in `offer_types` and `fact_words` doesn't match;
    - `noise` when the areas are `["noise"]`;
    - otherwise `fact`.

Then:
- Bureau, app and document items go through `A/assets/area_rules_sources_v1.json`, with the rows in §1.2 (D4); `record.*` reads the item's `record`. Delete the old `source_rows`. Items no row covers go to `unmapped` with tag `label_gap`. Message items get the rules' vocabulary from the crosswalk (H3b) before `classify_item` runs.
- Samples per area: keep `_sample()`. The number is 5 per area and 10 for unmapped (W2-02 §8); set it in code, because the real file has no `samples` key.
- Area-map output, per area: `{status, counts{fact, offer}, top_senders, sample_ids, search_words, group, risk_tier, has_signal}` (W2-02).
- Every label value the rules don't cover goes into the run's `label_gaps` (A8). This is how the owner finds missing labels.
- Delete the old key names from `Rules`. Keep no fallback to the placeholder keys.

**Tests** (new file `tests/agent/test_area_rules.py`):
- **Parity:** for every row of an invented table of about 40 items already in the rules' vocabulary (`tests/agent/fixtures/rules_items.json`, covering every lookup: type, pair, generic bill, payee including `bnpl_spend`, sender, sender noise on a debit, words, an unknown promo with and without a fact word, unmapped money), our `classify_item` gives the same `(areas, how, class)` as `area_map_reference.area_of`. Load the reference by path with `importlib`; it reads `area_rules_v1.json` next to itself, so copy the rules file beside it in a temp folder.
- One test per numbered step above, each with an invented message, including:
  - sender noise on a debit falling through to words;
  - an unknown promo with a fact word going to unmapped;
  - a `bnpl_spend` payee row.
- The validator rejects a rules file with an invalid `fact_words` regex.

### H5. Investigator inputs bundle

**Why.** The prompt's `<what_you_get>` expects four things before the first tool call:
- `run_context`: today, the data cut-off and the planned send date;
- `area_map`;
- `checker_findings` (cited as `chk:<id>`);
- `profile_outline`.

On the platform, an AGENT step sees only its params, the request inputs and the outputs of its `dependsOn` steps.

**Change.** Add a tool `insight_investigator_brief`:
- route `POST /v1/insight/investigator/brief`, operationId `insightInvestigatorBrief`;
- read-only, not cacheable, `llm=False`;
- body `{context_id, group?}`;
- returns `{run_context, area_map, checker_findings, profile_outline}`.

What goes in each part:
- With `group` set, `area_map` holds only that group's areas plus `unmapped`. The cross step (no group) gets the whole map.
- `checker_findings` come from the run's checker output, with `chk:` IDs; an empty list if none.
- `profile_outline` is the `profile_v1.1.md` page, cut to its budget as described in H3a. `t2_outline` stays available as a tool.
- The size limit is 24 KB for everything except `profile_outline`, which has its own 40 KB limit (H3a). When over the 24 KB, trim `sample_ids` first, then `top_senders`, and put `truncated: [...]` in the result. Never trim silently.

In `platform_seed.py`, each g-step and the cross step depends on a TOOL step that calls this tool for its group. Local runs (`steps/s05_investigator.py`) put the same bundle in the first user message.

**Tests.**
- The bundle for TEST01 is under 24 KB without the profile page, and under 64 KB with it.
- `group=credit` gives only credit areas plus unmapped.
- The seed's g-steps depend on their brief step.

### H6. T6: accept the finding shape the investigator prompt writes

**Why.** The prompt's finding format (its "Finding" section) differs from our schema in three fields. The platform validates the model's input against our OpenAPI schema, so today these findings are refused before T6 runs.

| Field | Prompt writes | 00_SYSTEM §5.6 | Ours today | Change |
|---|---|---|---|---|
| `money_at_stake` | `{amount, period, source}` | amount, unit, period, from `calc:` | `{value, unit, period, source}`; check 4 reads `value` | Use **`amount`**. Accept `value` as an alias: the T6 normaliser moves it to `amount`. Make `unit` optional, default `INR`. Check 4 reads `amount`. |
| `action` | a string, citing `howto:` IDs in the text | (not fixed) | `{text, cites}` | Accept a string or `{text, cites}`. Normalise a string to `{text, cites: [howto: IDs found in the text]}`. The howto check (`checks.py` line 178) reads the normalised `cites`. |
| `produced_by` | `"phase1"` … `"phase4"` | checker id · phase (1–4) · procedure id | `{phase, checker, procedure}` | Accept a string or an object. Normalise `"phaseN"` to `{phase: "N"}`. A missing value is filled with the step, as today. |
| `kind` | a free label (overdue, cost, …, protect) | "free label, not checked, not in the key" | not in the schema | Add an optional string. Do not check it. Store it. |
| `insight_key` | | `<area>:<subject>` (T6 K2) | check | It must be `<area>:<subject>` with `subject` normalised. Fix it if not. |
| `claims[].numbers[]` | optional | optional: T6 traces every number itself (K1) | check | It must be optional, and check 1 must trace numbers from the text without it. Fix it if not. |

Where the change goes:
- schema: `A/tools/t6_propose/__init__.py` `FINDING`;
- checks: `A/tools/t6_propose/checks.py`;
- the normaliser runs before the checks, and the stored finding is always in the normalised shape.

**Tests.**
- The prompt's own example finding (`bank_bounces`, the "Example Bank" sample, lines 81–87 of the prompt) passes the schema.
- With valid IDs in a fixture run, it passes T6.
- A `money_at_stake.amount` that isn't in its `calc:` fails check 4.
- `action` given as a string with a `howto:` ID that doesn't exist fails the howto check.

### H7. T4: new `domains_v1.json` shape and the real institution keys

**Why.**
- `domains_v1.json`:
  - `government` is now `{suffixes: [".gov.in", ".nic.in"], domains: [...]}`; it was a list of patterns;
  - `news` is a list;
  - `institution` and `aggregator` are prose text, not lists.
- The institution directory is `profile-pipeline/data/profile_v3_registry/institution_keys_v1.jsonl`, in the `instinct-ai-profile-pipeline` repo. Today it is on branch `origin/n1-n9-snapshot` (commit `2182b58`, 34,158 rows).
- Each row has these fields: `{key_kind, key, raw_forms, inst_id, valid_from, valid_to, source, status}`.
  - `key_kind` is one of `name`, `brand`, `bureau_name`, `email_domain`, `sms_header` or `ifsc_bank_code`.
  - `status` is `certain`, `uncertain` or `conflict`.
- Our `source_type` reads `row.key/names/aliases/domains`, which don't exist.

**Change.**

1. `A/tools/t4_reference/__init__.py` `source_type(ctx, domain, entity)`:
   - **Government:**
     - the domain ends with one of `government.suffixes`;
     - or the domain equals, or is a subdomain of, one of `government.domains`.
   - **Institution:**
     - build an index once per process: `inst_id → {names, domains}`, using only rows with `status == "certain"`;
     - names come from `key_kind` `name`, `brand` and `bureau_name`; domains come from `email_domain`;
     - normalise the entity with the same rules as `profile_v3_registry/normalise.py` `normalise_name`: copy that function into `A/tools/t4_reference/normalise.py` with a note of where it came from;
     - the entity matches when its normalised form equals a name key;
     - the source is `institution` when the citation's domain equals, or is a subdomain of, one of that institution's domains.
   - **News:** the domain is in `news`.
   - **Aggregator:** everything else.
2. Where the keys file comes from:
   - add a config key `[agent] institution_keys`, a path or `gs://` URI, to `smart_human/config/__init__.py` and to Settings;
   - when it is not set, read `A/assets/institution_keys_v1.jsonl` (keep our placeholder; the result is then that nothing counts as `institution`, and that is recorded as a placeholder);
   - do **not** copy the 34k-row file into git here. It belongs to the profile pipeline (owner Shyam).
3. The assets validator accepts the new `domains_v1.json` shape and ignores the prose keys.

**Known gap (report it, don't fix it).** The directory has email domains, not website domains. For example, HDFC Bank has `hdfc.bank.in` and `hdfcbank.net` but not `hdfcbank.com`, so citations from main bank websites will often come out as `aggregator`.
- Log it as a placeholder reason: `institution website domains not in the directory`.
- Add it to `NEXT_STEPS.md` for the directory owner.

**Tests.**
- `rbi.org.in` → government.
- `x.gov.in` → government.
- An invented institution fixture (three rows: name, brand, email_domain) plus a citation on its email domain → institution.
- The same domain with an entity that doesn't match → aggregator.
- An `uncertain` row is ignored.

### H8. verify_support: use the handover prompt

**Why.** The prompt expects `<claim>{claim}</claim><quote>{quote}</quote>` and returns `{"verdict": "yes|partly|no", "reason": "..."}`. That is the same result as our `submit_support` tool.

**Change.**
- `A/tools/t4_reference/__init__.py` `verify_support`:
  - put `claim` and `quote` into the prompt's `{claim}` and `{quote}` placeholders, and send that as the user text;
  - accept either a `submit_support` tool call or a JSON answer in the text, using the same parser as the T4 lookup;
  - anything else gives `unchecked` with its reason.
- The prompt is reviewed (D3), so the real model runs it.
- Model: the prompt says "small (Haiku), to be confirmed". Our provider is Gemini, so use `gemini-2.5-flash-lite` for the `verify_support` role in `assets/roles.toml`, with a comment that the T4 gold set (T4 §10 test 9) decides.

**Tests.**
- With the mock LLM:
  - the prompt renders with the claim and the quote;
  - `yes`, `partly` and `no` map through;
  - free text that isn't JSON gives `unchecked`.

### H9. Limits: read the handover `limits.toml`

**Why.** The handover file uses different keys. Our `agent_loop.py` reads `max_tool_calls, max_tokens, max_cost_usd, max_seconds`, and T6 reads `max_proposals`.

**Change.**
1. `A/llm/agent_loop.py`:

   | Handover key | Used as |
   |---|---|
   | `max_usd` | the cost limit (keep `max_cost_usd` as an alias) |
   | `max_output_tokens` | the per-call `max_tokens` passed to `generate` |
   | `effort` | `thinking` |
   | `max_tool_calls` | same |
   | `extension_after_gate_reject` | extra tool calls allowed after `finish` is refused (H10) |

   Keep the token and seconds limits from `DEFAULT_LIMITS` when a key is missing.
2. `[nudges]` and `[context_trim]` are used by the status footer and by context trimming in the local loop (H10). On the platform, context trimming is the platform's job, so record `context_trim` as not used there.
3. `[reference_lookup] max_web_searches_per_lookup`: T4 passes it to the search call and stops after that many searches.
4. `[reprompts]` replaces our `[run]` keys:

   | Handover key | Was |
   |---|---|
   | `coverage_gaps` | `coverage_reprompts` |
   | `per_high_finding` | `fix_reprompts_per_finding` |
   | `synthesis_gap_rounds` | `synthesis_rounds` |

5. T6 `max_proposals` is not in the handover file. Keep 80 as the code default and name it in a comment as ours, not from the spec.
6. `[auditor]`, `[writer]` and `[verify_support]` are not in the handover. Keep our sections in a separate `A/assets/limits_local.toml`, marked `_placeholder`, and merge it under the handover file.
7. Remove `[run] investigator_phases` from `steps/s05_investigator.py`; phases come from the prompt.

**Tests.**
- `ctx.limits("investigator")` gives `max_tool_calls == 250` and a cost limit of 8.0.
- The agent loop stops at the cost limit, using the mock LLM with a fake cost.

### H10. Investigator tools: names, `finish` with gates, the "checked" rule, and the status line

**Why.** The prompt (ready, owned by Anvesh) names the spike's tools and relies on code checks (investigator decisions I3–I6):

| Prompt name | Our tool | Note |
|---|---|---|
| `raw_facets` | `t1_facets` | |
| `raw_count` | `t1_count` | |
| `raw_search`, `raw_get`, `raw_timeline` (if named) | `t1_search`, `t1_get`, `t1_timeline` | |
| `calc` | `t3_calc` | calculators `loan_flow`, `cash_calendar` and `unusual_months` exist |
| `ref_lookup` | `t4_lookup` | |
| `howto_find` | `t5_find` | |
| `propose_finding` (if named) | `t6_propose_finding` | |
| `mark_checked` | `record_coverage` with `status: nothing_found` | |
| `finish` | **new** | |

**Change.**

1. **Tool names in the prompt.** Keep the prompt file verbatim.
   - Add `prompt_tool_names` to its front matter: a map from prompt name to our name.
   - `assets.prompt()` returns the text with whole-word backticked names replaced (`` `raw_facets` `` becomes `` `t1_facets` ``).
   - Use the same rendering in `platform_seed.py` (agent instructions) and in the local loop.
   - Test: every backticked tool-like name in the rendered prompt is a registered tool or a calculator ID.

2. **`mark_checked` rule (I4).** When `record_coverage` gets `status: nothing_found`, at least one cited query must have been run with a filter that targets the area. The filter is one of:
   - `area` equal to that area;
   - a `msg_type`, `sender_type`, `entity` or `counterparty` that area discovery maps to that area;
   - a word search using one of the area's `search_words`.

   Read the query's arguments from the trace event of the T1 call (`input` holds the args) through `ctx.trace.read()`. If none qualifies, return `{error: "weak_check", reason}` and say which filters would count.

3. **New tool `insight_finish`:**
   - route `POST /v1/insight/investigator/finish`, operationId `insightFinish`;
   - side effect: yes;
   - body `{context_id, no_d4_reason?, no_opportunity_reason?, scope?}`;
   - roles: investigator.

   **Gates**, checked in code, with every failure listed:
   - **I3:** every `has_signal` area in scope has a coverage row, and each was searched at least once by its label, area or words.
   - **Phase 4 ran:** `loan_flow` and `cash_calendar` each appear in `t3_calc_list`.
   - **D4:** a D4 finding exists, or `no_d4_reason` is given.
   - **I5 opportunity:** a finding with `kind` in `avoid, recover, switch, use_existing, claim, entitlement, protect` exists, or `no_opportunity_reason` is given.

   Results:
   - passed → `{status: "finished", ...}`, and the reasons are written to `run.json`;
   - failed → `{status: "rejected", gates_failed: [...], open_areas: [...]}`, and the loop grants `extension_after_gate_reject` more calls, once.

   With `scope = group:<g>` (platform g-steps), only the I3 gate runs, for that group's areas. The cross step runs all gates.

4. **I6: transaction lists come from code.** A `t3_calc` input that holds a typed list of transactions with amounts is refused with `{error: "use_ledger_filter"}`; ledger calculators must take a filter.
   - Check `t3_calc/inputs.py`: if it already refuses this, add only a test.

5. **Status line on every investigator tool result.** The prompt expects a progress line. Add `status` to every result the investigator gets (not other roles):

   ```json
   {"calls_used": 41, "calls_left": 209, "usd_left": 6.1,
    "open_areas": ["bank_fees", "telecom"], "calls_since_last_close": 12,
    "nudge": "propose or mark an area"}
   ```

   - `nudge` appears when `calls_since_last_close >= nudges.calls_without_closing`, or when `calls_left <= nudges.wrap_up_calls_left` ("start wrapping up").
   - In the local loop, `agent_loop` adds it.
   - On the platform, the service adds it from the run's trace for calls with role investigator. The platform doesn't pass a role, so add an optional body field `_step` that the seed sets per AGENT step, and work out the role from it.
   - Budget numbers on the platform come from the run's trace count against `max_tool_calls`, since the platform keeps its own budget.

**Tests.**
- The prompt renders with our names.
- `nothing_found` citing only a word search for an unrelated word is refused, and citing an `area`-filtered `t1_facets` is accepted.
- `insight_finish` with TEST01:
  - rejected (open areas, no loan_flow);
  - then accepted after coverage and calcs, with `no_d4_reason`.
- A group scope runs only I3.
- The status line appears on investigator results and not on auditor results.

### H11. Platform plan for the investigator (D2)

**Build the option the owner picks in §1.1.**
- **A (recommended):** build what §1.1 lists under "If A".
  - Drop the g-steps and the cross step from `platform_seed.py`.
  - Add intents `insight_user_run` (context → start) and `insight_review`.
  - Keep `insight_area_deep` as a standalone intent: one AGENT step for one area, for ad-hoc use within the platform limits.
- **B:** build the group split:
  1. `s1` `insight_context`.
  2. For each group: TOOL `b_<group>` = `insight_investigator_brief {group}`, then AGENT `g_<group>` (prompt plus the scope note "phase 1 for group <g> only; close every area, then `insight_finish` with scope group:<g>").
  3. `b_cross` = `insight_investigator_brief {}`, depending on all g-steps.
  4. AGENT `x_cross` (phases 2–5, then `insight_finish`).
  5. Then the code steps.

  Record the AF_CONFIG values this needs in `PLATFORM_BUILD_SPEC.md`: at least 40 tool calls and 40 turns per step, and a token budget of at least 400,000.

**Tests** (either option):
- The seed dry run validates against agent-platform's OpenAPI schemas, as `test_platform_seed.py` does today.
- Every AGENT step's tools exist in the spec.

### H12. Reviewed status and the send block (D3)

**Change.**
- The handover files are reviewed (D3), so they are not placeholders. Remove `_placeholder` from every file replaced in §2.
- The outbox (`insight_send`, and `outbox()` in `A/steps/stubs.py`) still refuses while **any** placeholder is in use. After this work, the ones left should be:
  - `auditor.md`;
  - `writer.md`;
  - `limits_local.toml`;
  - the institution keys, when not configured;
  - the how-to entries not yet approved.
- Proposed files (`label_crosswalk_v1.json`, `area_rules_sources_v1.json`) carry `"status": "proposed …"`. Record them in `run.placeholders` until Anvesh checks them: they are Claude's work, not reviewed.

**Test.** A run built with the handover files lists exactly the remaining placeholders above, and `insight_send` names them.

### H13. Package 0.2.0 and the agent-platform bump (last)

1. `python -m smart_human.agent.api_spec --version 0.2.0 --out clients/js/openapi.json --js clients/js/spec.js`. The spec gains:
   - `insightInvestigatorBrief`, `insightFinish` and `t2ProfilePage` (`profile/page`);
   - `insightInvestigateStart`, if D2 is A;
   - the new T6 schema;
   - the `_step` body field.
2. `clients/js/package.json` → `0.2.0`; then `node clients/js/check.mjs` and `npm pack --dry-run`.
3. Publish `@arthvit/smart-human-client@0.2.0` the same way as 0.1.0 (`docs/agent-v1/PUBLISH_CLIENT.md`).
4. agent-platform, branch `smart-human-insight-tools`:
   - bump to `0.2.0` in `package.json` and in `pnpm-workspace.yaml` `minimumReleaseAgeExclude`;
   - run `pnpm install`, `pnpm typecheck` and `pnpm test`.
5. Regenerate the seed dry run and check it.

**Do not seed staging.** The owner approves that separately.

### H14. Runtime for the auditor and writer prompts (added 21 Dec)

**Why.** Claude wrote `prompts/auditor.md`, `prompts/writer.md` and `assets/limits_local.toml` (status `proposed`; Anvesh + Claude own them under 00_SYSTEM §4). The prompts expect inputs and submit fields that the runtime doesn't have yet. Today a model following them would send fields that are dropped.

Already done (by Claude, tests pass):
- `core/assets.py` records `status: proposed` prompts and TOML files on `run.placeholders`, as it already did for JSON. They run, and sending stays blocked until the owner changes the status to `ready`.
- `tests/agent/test_platform_seed.py`: the placeholder test uses explicit placeholder prompts, and a new test checks that the proposed auditor and writer agents are seeded.

**Change.**

1. **`submit_verdict` schema** (`A/tools/runtime.py`). Add these fields, all optional except as noted:

   | Field | Shape |
   |---|---|
   | `reason_code` | string |
   | `claims[]` | `{index, result: supported \| partly \| unsupported \| contradicted, severity: none \| LOW \| MEDIUM \| HIGH, reason, checked_ids[], rewrite}` |
   | `finding_checks[]` | `{check: counter_evidence \| who \| time \| current_state \| fit \| action \| sensitive, result: ok \| issue, severity, reason, checked_ids[]}` |

   Code checks:
   - `hold` needs `reason_code` in sensitive_topic, regulatory, person_unknown, evidence_conflict, needs_user_answer;
   - `remove` needs one of wrong_fact, not_this_user, already_told, not_material, unsafe_advice, stale;
   - `claims[]` has one entry per claim of the finding (by index), otherwise `{error: "claims_incomplete"}`;
   - a HIGH severity with verdict `pass` is refused (`{error: "high_needs_fix"}`);
   - every `checked_ids` entry must exist (T1/T2/T3/T4/T5 resolvers).

   Store all of it in `finding.verification` (00_SYSTEM §5.6).

2. **`submit_message` schema**. Add:

   | Field | Shape |
   |---|---|
   | `hook` | string, required |
   | `reply_brief[]` | `{if, say}`, required |
   | `numbers_used[]` | `{value, source}`, required |
   | `howto_ids[]` | list of `howto:` IDs |

   Code checks, from `limits_local.toml [message]`, with every failure listed as `{error, reason}` so the writer gets one retry:
   - lengths: `hook_max_chars`, `text_max_chars`, and `text_max_chars_d4` when the finding's depth is D4;
   - `reply_brief` has between `reply_brief_min` and `reply_brief_max` entries;
   - every number, date and last-4 in `hook + text` appears in `numbers_used`, and each `source` is an ID in the finding, or `action`, `deadline` or `money_at_stake`. Reuse T6 check 1's number extraction;
   - every URL, phone number and `→` / `>` path in the text comes from a `howto_ids` entry that the finding's action cites (T5 Tier 0 hook H5);
   - the hook has no digits, and none of the lock-screen words: overdue, default, legal, court, police, collection, hospital.

3. **Auditor runtime** (`A/steps/stubs.py` auditor becomes a real step, `A/steps/s09_auditor.py`).
   - One session per finding with status `proposed`, up to `auditor_run.parallel_sessions` at once, stopping at `auditor_run.max_findings` or `max_usd`. The rest go on didnt_finish (A8).
   - The first user message is `{run_context, current_state, finding, tier0}`:
     - `tier0` is the T6 check results stored on the finding;
     - the investigator's transcript is never included (A5).
   - A `fix` verdict sends the finding back to the investigator once, as the fix re-prompt (`[reprompts] per_high_finding`). If it fails again, it goes on didnt_finish.

4. **Writer runtime** (`A/steps/s13_writer.py`).
   - One session per finding with status `passed`, after review.
   - The first message is `{run_context, language, finding, age_at_send, current_state, recent_messages}`.
   - `age_at_send` is per claim: the days from its `as_of` to the run's `send_date`, computed in code (A1, A6).
   - `language` comes from memory `preferences.language`, defaulting to `en`.
   - `recent_messages` is memory's messages_sent in the last 30 days, plus the titles of the other findings in this send plan.
   - A refused `submit_message` gets one retry with the reasons. A second refusal puts the finding on didnt_finish.

5. **Platform.** `insight_review` (D2 option A) runs `finding_auditor` per finding, then `insight_writer` per passed finding. A template plan has no loops, so:
   - make one intent per finding, `insight_audit_finding` and `insight_write_message`, each with inputs `{context_id, finding_id}`;
   - the worker (option A) sends one request per finding.

   Both agents' tool lists come from `assets/roles.toml` (already updated).

6. **Package.** The new `submit_verdict` and `submit_message` schemas go in the next package version: 0.3.0 if 0.2.0 is already published, otherwise fold them into 0.2.0 (H13).

**Tests.**
- `submit_verdict`:
  - hold without `reason_code` → refused;
  - HIGH with pass → refused;
  - a missing claim index → refused;
  - a full verdict is stored in `verification`.
- `submit_message`:
  - a number missing from `numbers_used` → refused;
  - a URL not from a how-to → refused;
  - a hook with digits → refused;
  - a valid message (the prompt's own example, with fixture IDs) → stored.
- With the mock LLM on TEST01, the auditor and the writer each run one session per finding, and `age_at_send` is present in the writer's first message.

---

## 4. 00_SYSTEM changes in the handover, and where they land

| Change | Lands in |
|---|---|
| Profile v1 = `runs/smart-human/auto/<user>/profile_v1.json` + raw files | **Not followed** (D1): v1 reads this repo's `profile_v1.1.md` / `.json` and n3–n9 (H3) |
| New `txn:` prefix (de-duplicated ledger row) | Our ledger IDs are already `txn:<row_id>` (N5). T6 check 1 (allowed prefixes): add `txn` if missing |
| `ref:<id>#s<n>` sentence IDs | T4 already gives sentence IDs. Check that T6 check 5 accepts the `#s<n>` form. |
| `numbers[]` optional | H6 |
| `insight_key = <area>:<subject>`, `subject` field | H6 |
| `kind` free label | H6 |
| Status rows (T1–T6 and W2 closed 20 Dec) | docs only |

---

## 5. Not for Cursor: still needed from people

| Item | Owner | Blocks |
|---|---|---|
| `auditor.md` prompt: Claude's proposal is in place (`status: proposed`); Anvesh checks it and calibrates it on Anushka's gold set, then sets `ready` | Anvesh + Claude | send |
| `writer.md` prompt: Claude's proposal is in place (`status: proposed`); Anvesh checks it, then sets `ready` | Anvesh + Claude | send |
| `limits_local.toml`: proposed values; tune from the first runs | owner | send |
| How-to approvals (17 entries) | a reviewer | `t5_find` returns only approved entries |
| Check Claude's proposed label crosswalk (H3b), bureau/app/doc rules (§1.2) and `bnpl_institutions` | Anvesh | send (H12) |
| Institution website domains (the gap in H7) | directory owner (Shyam) | `institution` source labels |
| Decide D2 (§1.1) | owner | H11 |
| AF_CONFIG limits on agent-platform (H11) | platform owner | running g-steps |
| `profile_explainer` instructions: written by us, not in any spec | owner to review | `insight_profile_summary` |

## 6. Done means

- All the H-item tests above pass, along with the existing suite.
- `python -m smart_human.agent.run --user TEST01 --source facts_v1:<TEST01 fixture folder> --llm mock` finishes, with `profile_v1.1.md` used as the profile outline, every item placed by the crosswalk and rules (or tagged), the remaining placeholders listed and the send blocked.
- The seed dry run validates, with 9 g-steps and the cross step.
- Package 0.2.0 is published, and agent-platform typechecks with it.
