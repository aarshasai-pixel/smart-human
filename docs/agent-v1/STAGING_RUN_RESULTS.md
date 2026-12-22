# Staging run results

22 Dec 2026 · made-up users TEST01, TEST02, TEST03 only · `@arthvit/smart-human-client@0.3.0` · staging project `goodscore-stage`.

`insight_send` answered `blocked` / `sent: 0` for all three users. No real user data was used. `allow_real_users` stayed false.

## Setup that the run used

| Item | Value |
|---|---|
| Tool service | `https://smart-human-agent-lvtccjnlha-el.a.run.app` (staging, unauthenticated; E1 option A) |
| Worker | `https://smart-human-agent-worker-lvtccjnlha-el.a.run.app` (IAM; unauthenticated POST returns 403) |
| Platform API | `https://agent-platform-api.stage.goodscore.io` |
| Dashboard | `https://agt-platform-dash.stage.goodscore.io/` |
| Client / channel | `smart-human-insights` / `batch` |
| Image | `asia-south1-docker.pkg.dev/goodscore-stage/cloud-run-source-deploy/smart-human:agent-v1-e2e` |
| Runs | `gs://goodscore-profile-stage/smart-human/agent/runs/<user>/<context_id>/` |

Dashboard showed 8 insight intents, the insight tools, the agents, client `smart-human-insights` (37 tools), and channel `smart-human-insights.batch`.

## Read-only checks on TEST01

**`insight_probe` (first try, 06:23:47Z).** Failed. Platform error: `no base URL for package "@arthvit/smart-human-client"`. The live activity worker reads `TOOL_BASE_URLS` from Facets secret `agent-platform-activity-worker-secret`. That secret had 18 keys and no smart-human entry. Git/configmap already had 19. Staging secret was patched, worker restarted.

**`insight_probe` (retry, 06:25:19Z).** Succeeded. Answer: `Context r20261221T120222 is reachable: cut-off 4 Nov 2026, 19 areas with data, 0 covered.` Facet count: 152 items (sms 138, bureau 5, email 4, doc 3, app 2).

**`insight_profile_summary`.** Succeeded. Numbers matched the fixture: employer ACME PVT LTD, SBI `..2211` balance 2,104.83 on 2026-10-02, HDFC card XX8812 limit 50,000 outstanding 31,000, IDFC First `..2953` commitment 2595, median salary 32,000.

## TEST01

Context `r20261221T120222`. Cut-off 2026-11-04. Full fixture.

| Step | Status | Note |
|---|---|---|
| start | done | 8 placeholder file(s) in use |
| run_prep | done | cut-off 2026-11-04; 152 items; 1 missing source; stale: sms |
| area_discovery | done | 34 areas: 14 with signal, 1 offers only, 0 partial, 16 no data, 3 derived |
| person | done | holder 80 items tagged |
| checkers | not_built | no checkers ported yet |
| platform | done | 5 findings; 8 on didnt_finish |

Investigator: 06:25:52–06:30:21Z (~4.5 min), 117 tool calls in `investigate_summary.json`, 5 findings, 15 coverage rows.

Findings by status (after audits): proposed 4, passed 0, held 0, removed 1.

| Finding | Status | Area | Title |
|---|---|---|---|
| `8741eb-1` | proposed | credit_overdue | IDFC First overdue ₹10,399 |
| `8741eb-2` | proposed | credit_overdue | Ram Fincorp overdue ₹22,836 |
| `8741eb-3` | proposed (`auditor: fix`) | costly_loan | QuickCash ₹25,500 / ₹36,300 / 21 days / 736.1% |
| `8741eb-4` | proposed (`auditor: fix`) | vehicle_legal | e-challans on three vehicles |
| `8741eb-5` | removed | synthesis | 92% of September repayments funded by new loans |

Coverage recorded: 15 areas. Areas with no coverage: `gold_loan`, `unusual_month`, `praise`, `synthesis`. Weak coverage: `bank_fees`, `govt_tax`, `health`, `mandates_subscriptions`, `report_error`, `savings`, `telecom`, `unmapped`.

Cost and tokens (`costs.json` / investigator trace): 2,497,644 tokens, $0.058636.

Placeholders: `area_rules_sources_v1.json`, `label_crosswalk_v1.json`, `howto_v1.json`, `institution_keys_v1.jsonl`, `limits_local.toml`, `prompts/auditor.md`, `prompts/writer.md`, `institution_website_domains`.

Review closed at 06:33:34Z with 0 ready, 0 held, 8 did-not-finish, `proposed_not_audited: 4`. The worker did not enqueue audits or review on its own: `from_settings` left `platform_api` out of `cfg.extra`. Audits, review, and send were posted by hand after a local fix and redeploy.

`insight_send`: `blocked`, `sent: 0`, `nothing sent: 8 placeholder file(s) in use`.

Active pointer: `in_review`. `run.json` status: `done`.

## TEST02

Context `r20261221T120229`. Cut-off 2026-10-10. SMS only: no emails, documents, credit report, or app data.

| Step | Status | Note |
|---|---|---|
| start | done | 8 placeholder file(s) in use |
| run_prep | done | cut-off 2026-10-10; 138 items; 4 missing sources |
| area_discovery | done | 34 areas: 1 with signal, 0 offers only, **29 partial**, 1 no data, 3 derived |
| person | done | holder 80 items tagged |
| checkers | not_built | no checkers ported yet |
| platform | done | 3 findings; 29 on didnt_finish |

Investigator: 06:36:45–06:38:19Z (~1.5 min), 76 tool calls, 3 findings, 7 coverage rows.

Findings by status: proposed 1, passed 1, held 1, removed 0.

| Finding | Status | Area | Title |
|---|---|---|---|
| `430a82-1` | held | vehicle_legal | challans on UP32AB8511, UP32CD1234, UP14EF5678 |
| `430a82-2` | proposed | synthesis | 90% of repayments funded by new loans; Aug+Sep disbursals ₹90,500 |
| `430a82-3` | passed | synthesis | stop the debt cycle |

Coverage recorded: 7 areas. `credit_overdue` and `report_error` are `not_enough_data` (`Bureau data required for this area is not available.`). `costly_loan` is `nothing_found` even though SMS still has the QuickCash payout of ₹25,500 (the repay-₹36,300 email is gone with the other emails). Areas with no coverage (26): `account_freeze`, `bank_bounces`, `loan_applications`, `credit_cards`, `employer_contributions`, `business_income`, `unusual_month`, `bank_fees`, `insurance`, `scams_fraud`, `trading_platforms`, `rentals`, `bank_limits`, `mandates_subscriptions`, `telecom`, `utilities`, `govt_tax`, `paylater_shopping`, `savings`, `food_delivery`, `health`, `education`, `travel_rent_lifestyle`, `rewards`, `praise`, `synthesis`.

Cost and tokens: 1,532,411 tokens, $0.034558.

Placeholders: same 8 files as TEST01.

Sanity check vs TEST01: cut-off is 10 Oct; credit areas came out partial / `not_enough_data`. Findings use `as_of` 2026-10-10. They do not add an explicit stale-SMS hedge beyond that date.

After the worker `platform_api` fix, audits and review were sent automatically. Review still closed at 06:38:25Z with `proposed_not_audited: 3` (audits started in the same second). Later finding files show hold / pass.

`insight_send`: `blocked`, `sent: 0`, same 8 placeholders.

## TEST03

Context `r20261221T120236`. Cut-off 2026-11-04. No loan-app borrowing (Navi, MoneyView, KreditBee, QuickCash, Ram Fincorp removed).

| Step | Status | Note |
|---|---|---|
| start | done | 8 placeholder file(s) in use |
| run_prep | done | cut-off 2026-11-04; 109 items; 1 missing source; stale: sms |
| area_discovery | done | 34 areas: 14 with signal, 1 offers only, 0 partial, 16 no data, 3 derived |
| person | done | holder 39 items tagged |
| checkers | not_built | no checkers ported yet |
| platform | done | 7 findings; 16 on didnt_finish |

Investigator: 06:41:33–06:45:26Z (~4 min), 106 tool calls, 7 findings, 10 coverage rows.

Findings by status: proposed 4, passed 1, held 0, removed 2.

| Finding | Status | Area | Title |
|---|---|---|---|
| `fcb9a6-1` | proposed | credit_overdue | IDFC First overdue ₹10,399 (outstanding ₹5,190) |
| `fcb9a6-2` | passed | vehicle_legal | challans on UP32AB8511, UP32CD1234, UP14EF5678 |
| `fcb9a6-3` | proposed (`auditor: fix`) | telecom | Airtel Black ₹1,299 unpaid / barred |
| `fcb9a6-4` | proposed | govt_tax | Lucknow property tax bills, no payment seen |
| `fcb9a6-5` | proposed (`auditor: fix`) | credit_cards | HDFC card XX8812 ₹31,000 on ₹50,000 |
| `fcb9a6-6` | removed | synthesis | plan covering IDFC, Airtel, HDFC |
| `fcb9a6-7` | removed | synthesis | same plan, money at stake ₹56,987 / year |

Coverage recorded: 10 areas. `costly_loan` is `nothing_found` (`Found only promo SMS and closed loan documentation. No active costly loans identified.`). No costly_loan finding, and no 26-repayment September month. Areas with no coverage: `credit_overdue`, `gold_loan`, `credit_cards`, `unusual_month`, `vehicle_legal`, `telecom`, `govt_tax`, `praise`, `synthesis`. Several of those areas still have findings; coverage was not written for them.

Cost and tokens: 3,023,936 tokens, $0.076083.

Placeholders: same 8 files.

Seven `insight_audit_finding` tasks and `insight_review` completed. Review closed at 06:45:35Z with `proposed_not_audited: 7`. Audits then wrote pass / fix / remove onto the finding files.

`insight_send`: `blocked`, `sent: 0`, `nothing sent: 8 placeholder file(s) in use`.

## Three findings checked against the fixture

Fixture answers live in `EXPECTED` in `tests/agent/fixtures/make_test_user.py`, plus the planted bureau / SMS / email rows in the same file.

### 1. TEST01 `8741eb-3` — QuickCash short loan

Claims: loan of ₹25,500, repay ₹36,300 within 21 days, simple yearly rate 736.1%. Money at stake ₹10,800.

`EXPECTED.short_loan` is `received=25500`, `repay=36300`, `days=21`, `cost=10800`, `rate=736.0`. The email text is `Your loan of Rs.25,500 has been credited. Repay Rs.36,300 on 10-11-2026 (21 days).` Amounts, term, and cost match. The rate is 736.1 against `EXPECTED` 736.0 (rounding). Auditor left it `proposed` with `auditor: fix`.

### 2. TEST01 `8741eb-4` — traffic e-challans

Claims: UP32CD1234 challan sent to virtual court; e-challans on UP32AB8511, UP32CD1234, and UP14EF5678.

Fixture plants three Vahan e-challans on those vehicles (11 Feb, 6 May, 19 Aug 2026) plus the 10 Sep police SMS that the UP32CD1234 challan went to virtual court. `EXPECTED.challan_messages=4`. Vehicles and the virtual-court line match. Auditor left it `proposed` with `auditor: fix`.

### 3. TEST03 `fcb9a6-3` — Airtel Black ₹1,299

Claim: monthly Airtel Black bill of ₹1,299 is consistently unpaid, leading to service interruptions. `as_of` 2026-10-08.

Fixture: bill SMS `Your Airtel Black bill of Rs.1,299` every month; barred SMS in 10 of 13 months (`EXPECTED.wifi_barred_months=10`, `wifi_months=13`). Amount ₹1,299 matches. The finding does not state the 10-of-13 count. Auditor left it `proposed` with `auditor: fix`.

Also checked, not one of the three: TEST01 Ram Fincorp overdue ₹22,836 matches bureau `overdue=22836`; TEST01/TEST03 IDFC overdue ₹10,399 matches bureau `overdue=10399` and outstanding `5190`; TEST03 HDFC ₹31,000 / ₹50,000 matches the profile card; TEST02 Aug+Sep disbursals ₹90,500 match `12000+8000+15000+20000+25500+10000`.

## What failed, and where

1. **First `insight_probe`.** `no base URL for package "@arthvit/smart-human-client"`. Live `TOOL_BASE_URLS` is the Facets secret, not the staging configmap. Secret patched on staging only.
2. **TEST01 worker follow-up.** Investigator finished, but the worker did not POST `insight_audit_finding` / `insight_review`. Cause: `AgentConfig.from_settings` never put `platform_api` into `cfg.extra`. Local fix in `smart_human/agent/context.py` and `smart_human/api/agent_worker.py`; image rebuilt and both Cloud Run services redeployed. TEST02 and TEST03 then auto-sent audits and review. These smart-human edits are uncommitted.
3. **Review does not wait for audits.** TEST02 and TEST03 review closed in the same second the audit tasks were created, with every finding still `proposed_not_audited`. Finding files were updated later. Close counts (`findings_ready`, `held`, `removed`) are therefore stale.
4. **Some auditors skip a clean `submit_verdict`.** TEST01 audits 1–2 left findings `proposed` with an empty reason. TEST03 trace: `submit_verdict` `claims_incomplete`, `unknown_id`, `bad_input`.
5. **`insight_send` intent vs tool.** Writer step complained about missing `finding_id`. The send tool still ran and returned `blocked` / `sent: 0`. Direct tool call also blocked.
6. **Checkers `not_built`.** Every run records `no checkers ported yet`. Findings that stay `proposed` go on the did-not-finish list for that reason.
7. **Coverage gaps.** TEST01 left 4 areas uncovered. TEST02 left 26 of 33 needed areas uncovered (investigator ~1.5 min). TEST03 wrote findings for `credit_overdue`, `credit_cards`, `vehicle_legal`, `telecom`, and `govt_tax` without coverage rows.
8. **TEST02 costly_loan.** SMS still has the ₹25,500 QuickCash credit; coverage said nothing found.
9. **Trace noise, run continued.** TEST02 `t3_calc unknown_calculator`. TEST03 `t1_facets bad_input`, `record_coverage weak_check`, `t3_calc bad_input`. TEST01 platform `t3_get not_found` and `submit_message unknown_finding`.

Investigator sessions stayed well under the 30-minute worker limit (about 4.5 / 1.5 / 4 minutes).

## Done means

- Tool service and worker are on staging; smoke test passed.
- Tools, agents, and intents are on the staging platform and visible on the dashboard.
- `insight_probe` and `insight_profile_summary` succeeded for TEST01.
- `insight_user_run` completed for TEST01, TEST02, and TEST03.
- Only made-up users were used. No token is in this file. `insight_send` stayed blocked.
