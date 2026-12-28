# platform_cards: quality, cost and time

**Status:** fixes 1–7 and 14–18 are built on branch `cards-quality-cost`; 8–13 are next · 28 Dec 2026
**For:** the owner who merges, and the Cursor agent that runs the release check (`CURSOR_ORCHESTRATED_RUN.md`)
**Builds on:** `CARDS_ON_PLATFORM_PLAN.md`; PR #10 put that plan on `main`.

**Rule that overrides everything below:** stay general. Every fix is aimed at a class of error that the logs show. None comes from one user's finding. Prompts, assets, checks and tests carry no user id, account tail, lender or merchant name, or amount from a run. Reports in this repo carry counts and error codes only.

---

## 1. What the first full run showed

The run was one stage user in the local twin, in `platform_cards` mode, with Gemini on staging Vertex. Counts come from `python -m smart_human.agent.twin_report`.

| Measure | Value | Expected |
|---|---|---|
| Wall time | 2,599 s (43 min) | under 15 min |
| Cost / tokens | $2.89 / 30.7M | about $1 |
| Tokens spent on card steps | 25.1M (82%), 1,180 model calls | |
| Card requests | 165 (53 lead cards, 42 account cards, 18 fill cards, 21 breadth, 31 specialist) | |
| Cards that stored an answer | 82 of 165 (20 yes, 4 uncertain, 58 no) | all, or each miss with a reason |
| Catalogue patterns answered | 20 of 47 (2 of 5 sweep batches stored) | 47 of 47 |
| Hunches screened | 50 of 183 served | all served |
| v1 checker leads accounted for in gap | 7 of 76 | all |
| Findings | 18: 3 passed, 9 held, 3 proposed, 3 removed; 5 send, 3 note | |
| `didnt_finish` | 86, of which 82 say only "card did not finish" | each with a cause |
| Review queued | no | yes |

A topic comparison with an earlier run on the same user, done outside the repo, found:
- the costliest-debt move, off-bureau debt, tax deductions and a rate mismatch between bureau and lender were missing;
- duplicate pairs;
- one pair of findings that contradict each other;
- one finding that quotes an expired policy as current.

The causes are below.

## 2. Causes and fixes

| # | Cause, from the logs | Effect | Fix | Status |
|---|---|---|---|---|
| 1 | `cards_submit.result` was declared as an object with no properties. The Vertex declaration then holds only a placeholder string field, so the model sent `{"_": "<one word>"}`, `{}`, or JSON followed by extra text. | Stage answers lost (3 of 5 sweep batches, hunch screens). 73 `bad_shape` errors. | `result` is declared as a JSON **string** and an object is still accepted. The parser takes the first JSON object and drops code fences and trailing text. `bad_shape` names the fields it needs. | built |
| 2 | Cards had three ways to store a result: `t6_propose_finding`, `record_coverage` and `cards_submit`. The prompt still said T6 was the only way to store a finding. | Findings stored twice; coverage written without a submit, so the settle counted the card as failed. 86 `record_coverage` errors. | The `card` role keeps only `cards_submit`, which runs the T6 checks and writes coverage. A rejection comes back as `t6_rejected` with its problems. The worker prompt and the platform adapter say the same. | built |
| 3 | The "loaded part" was one value per context. Card requests run at the same time on one context. | On the platform, one card's answer could be filed under another card. Serial runs hid this. | `cards_input` records every open (stage, part). `cards_submit` uses the part the model names. When that is unclear it errors `part_mismatch` with the open parts listed. | built |
| 4 | `review_when_audited` waited for every proposed finding to have a verdict, but findings routed `note` are never audited. | The review was never queued. | Findings routed `note` no longer block the review. | built |
| 5 | The twin ran one request and one step at a time. | Wall time was about the sum of all model time, and concurrency bugs (cause 3) stayed hidden. | Ready plan steps run at once, and queued requests run `card_window` at a time, as the platform runs them. Every log row names its request, so cost per card can be measured. `--parallel 1` gives the old behaviour. | built |
| 6 | Every failed card had the same reason. | No way to tell causes apart. | The `didnt_finish` row says `last cards_submit error <code>` or `no cards_submit call`. The twin log records T6 problem codes and each agent step's outcome. | built |
| 7 | Too many low-value cards. One card per lead (53) was built against the specialists' cards only. One card per uncovered account included closed, clean accounts. | Cost and time: 58 of 82 answers were "no". | Leads are checked against every card made so far and grouped per area, at most `lead_card_group` (3) per card. The gap step must still account for every lead. Accounts that are closed with nothing outstanding or overdue get a dismissed coverage row from code, not a card. | built |
| 7b | A D1 check or question (an observation with no move) was routed `send`. | A message with nothing to do. | `insight_order` routes it `note`. It stays visible in review. | built |
| 7c | `dossier_calc` refused bare numbers without saying which (75 errors). | Wasted card turns. | The error names the numbers and the fix, or says to set `period` when only 12 or 100 was used. | built |
| 8 | The gap step was given 76 leads at once and accounted for 7. | Leads lost. | Split the leads into parts of about 15, one gap part each, each with the re-ask. | next |
| 9 | Cards are all run at full depth: 8 model calls of about 21k tokens each. | Cost. | Two tiers: a check of at most 2 tool calls that kills the card or keeps it, and only kept cards get the full loop. Measure the "no" rate first: if fixes 1–7 bring it down, this may not be needed. | next |
| 10 | The card merge is very strict: 1 merge from 145 cards. | Near-duplicate cards. | Move the merge thresholds into the asset and lower them for breadth cards. Accept the change only if the twin shows fewer duplicate findings and no lost topics. | next |
| 11 | No check for findings that contradict each other. | One finding said cover exists, another that it does not. | A packaging check: two open findings about the same item and field that state opposite things (has / has none, active / closed) are held for review, with the pair named. | next |
| 12 | A dated item past its end date is quoted as current. | A stale finding. | A T6 check: a claim that calls something active or current must cite the latest record for it, and that record's end date must not be past the as-of. | next |
| 13 | One cheap model runs every step. | A limit on quality. | Measure after fixes 1–12. If quality is still short, use a stronger model for the card's final answer, consolidate and prioritize. The model is set per agent row, so this is a seed setting and needs the owner's yes. | owner |

## 2a. Second run (orchestrated check after fixes 1–7) and fixes 14–18

The same user and the same twin setup. Counts from `twin_report`, compared with the first run:

| Measure | First run | Second run |
|---|---|---|
| Wall time | 2,599 s | **396 s** |
| Cost / tokens | $2.89 / 30.7M | **$1.75 / 12.9M** |
| Cards built → stored an answer | 165 → 82 | 89 → 64 |
| Catalogue answered | 20 / 47 | **10 / 47** (worse) |
| Live duplicate pairs | 1 | 0 |
| Review queued | no | yes |
| Baseline topics found (by hand, outside the repo) | about 3 / 11 | about 9.5 / 11 |
| Baseline topics that reach send | about 1 / 11 | 4 / 11 |

What still went wrong, as classes, and the fixes:

| # | Cause | Effect | Fix | Status |
|---|---|---|---|---|
| 14 | Fix 3 refuses an unclear part. In `insight_cards_run` the sweep, lens and specialist parts are all open at once, and their agents did not name the part (13 `part_mismatch` errors). | Only 2 of 5 sweep batches stored. | `cards_submit` works out the part from the items the answer names (catalogue ids → batch, hunch ids → group, finding ids → support batch or story, evidence → card). It works out the stage from the answer's required fields. Each stage agent step also carries `stage` and `part` in its params, so the model sees them. | built |
| 15 | The auditor read dossier ids with `t2_fact`, which answered `page_only`, and it almost never called `dossier_facts`. | It removed a correct top finding as "unverifiable ids". | `t2_fact` reads dossier ids (`f####`, `d###`, `r_*`, `w###`). `get_finding`, the audit's first step, returns `cited_facts`: the rows every claim and money formula cites. The fix holds whichever tool the model picks. | built |
| 16 | Money formulas made of literal numbers passed T6. One finding counted a deduction limit as the money saved. | Unverifiable or wrong money. | T6 check 15 rejects a money formula with a number that is not an id, except 12 and 100 with a period set. This is the same rule as `dossier_calc`. | built |
| 17 | Consolidate merged an urgent finding (fraud alerts) into an unrelated topic (an account closure). | The urgent finding was lost. | A finding in a risk-tier-A area is kept apart when its area differs from every other member's and it shares no cited id with them. This applies in the worker and on the platform. | built |
| 18 | There was no local way to read a run's insights. | Each review needed hand-made exports. | `python -m smart_human.agent.twin_insights --out runs/<run>` writes `insights.md`. It refuses any path outside a git-ignored `runs/` folder. | built |

Check 15 runs in every mode, so sessions runs will also reject literal-number money formulas. That is intended.

## 2b. Third run (after fixes 14–18) and fixes 19–22

Counts from `twin_report`. Topic counts were checked by hand against a local baseline that stays outside the repo.

| Measure | Second run | Third run |
|---|---|---|
| Wall time / cost | 396 s / $1.75 | 389 s / $1.74 |
| Catalogue answered | 10 / 47 | 27 / 47 |
| `part_mismatch` errors | 13 | 0 |
| Baseline topics found | about 9.5 / 11 | about 10.5 / 11 |
| Auditor removals of correct findings | 1 | 0 |
| Steps in the person's own figures (`depth.steps_personal`) | 18 / 41 | 25 / 64 |
| Live findings that hand a records check to the person | 5 | 13 |

What went wrong, by class, and the fixes:

| # | Cause | Effect | Fix | Status |
|---|---|---|---|---|
| 19 | The support stage showed its judge only `f` facts and derived rows. Reference values (`r_*`, `w###`) and raw rows (`sms:`, `email:`, `bureau:`) were left out, and the judges submit without calling tools. | 4 of the 5 holds were correct findings ("no facts were provided"). | The support input resolves every cited id: dossier facts, derived values, public values and raw rows (trimmed). Ids that cannot be shown are listed in `not_shown`, which the prompt says is not evidence against the claim. | built |
| 20 | Nothing compared a cited value with a newer value of the same account and field when the two came from different sources (a lender letter, then a bureau report) or when the date was only in the item name. | Findings quoted a rate from before a rate rise, and data a year old. | Check 14 now matches facts by account (the last four digits) and field, ignoring the source label. It reads dates from `as_of` or from the item text, and covers only state fields (rate, balance, status, EMI, tenure), not amounts over a period. Citing only the older value is rejected; citing both is a comparison. `get_finding` and the support input show `newer_values`. | built |
| 21 | Check 12 accepted a tax finding whose money was the interest paid or the deduction itself. | The money at stake was overstated many times over. | Check 12 rejects a tax or deduction finding whose formula is only the interest, premium or deduction amount. The saving is that amount times a tax rate (`r_*` or `w###`, illustrative). | built |
| 22 | Steps handed the person checks the records can answer: the newest balance, whether a fee was charged, a debt total, a buffer, whether a letter came, who sent a credit. | The advice read as generic ("review your statements") when the system had the data and the tools. | The card prompt has a "Do the checks yourself" rule. It names the tool for each kind of check and says a step is the move in the person's own figures. New check 19 rejects a step that hands back a records check, unless it says what the records lack or concerns terms, offers or documents only the person or provider holds. | built |

Replaying checks 14, 12 and 19 on the third run's 36 stored findings:
- check 14 catches the two findings with old rates;
- check 12 catches the one tax finding;
- check 19 flags 22 findings, and every step it flags asks for something the records hold;
- steps about loan agreements, insurance policy wording and a provider's plans pass.

**Validation focus from now on:** coverage and depth, not the send gate.
- `twin_report` has a `depth` block: live findings, D3+/D4, priced, with an aha, signal areas with a live finding, personal steps, findings handing off checks, stale values, and own questions per card.
- `CURSOR_ORCHESTRATED_RUN.md` scores topic coverage against the local baseline and a 0–6 depth mark per finding.
- Cost and time are recorded and flagged only on a regression.

## 2c. Fourth run (partial: stopped at the gap step) and fixes 23–27

The chain stopped after the first card round, so support, grouping, consolidation, prioritising and audit never ran.

| Measure | Last full run | Partial run |
|---|---|---|
| Wall time / cost | 389 s / $1.74 | 284 s / $1.63 (partial) |
| Catalogue answered | 27 / 47 | 39 / 47 |
| Cards that stored an answer | 77 / 94 | 49 / 88 |
| Findings handing a records check to the person | 13 | 0 |
| Findings with stale values (as measured then) | 2 | 0 |
| Steps in the person's own figures | 25 / 64 | 35 / 69 |
| `dossier_calc` `bare_constant` errors | — | 65 |

What went wrong, by class, and the fixes:

| # | Cause | Effect | Fix | Status |
|---|---|---|---|---|
| 23 | A stage agent can answer with the result object as text instead of calling `cards_submit`. The gap agent did this in 1 turn with 0 tool calls; 26 card agents did the same. The twin also passed an agent step's whole result record to later steps, where the platform passes the final reply text. | `insight_cards_build` returned `not_ready` and the chain stopped; cards were lost. | After every cards stage agent, the seed adds an optional TOOL step: `cards_submit` with `from_reply: true` and `result: {steps.<agent>.output}`. It stores the reply only when nothing was submitted, and skips when the reply holds no object. Later steps wait for it. The twin now passes an AGENT step's final text as its output, as the platform does. | built |
| 24 | The profile states each bank balance only at the end of its window. Messages after that date state newer balances, and no step read them. | Every prepay finding quoted a balance weeks old. | At dossier build, `add_latest_balances` adds, for each account with a "last stated balance" fact, the newest balance a later message states for that account (matched by its last four digits), plus a line in the dossier text. Check 14 then rejects the old figure. It needs only the raw index; any profile. | built |
| 25 | Formulas typed numbers that already have ids (a typical savings rate, an implied loan rate) or month counts. | 65 refusals ate the card budget; 16 cards hit their limit. | `dossier_calc` and check 15 allow whole numbers 1–12 (months) and 100 with a period set. A refusal names the ids whose value equals each typed number. The card prompt says to write every rate as its id. `card_tool_calls` goes from 12 to 14. | built |
| 26 | Money checks missed two shapes: a money figure that is only a rate, and deduction limits (`r_*limit`) added up as the saving. | Wrong money on two findings. | Check 15 rejects money made only of rate ids. Check 12's tax rule includes `r_*` limit ids. New public values `r_tax_slab_low`, `_mid` and `_top` (illustrative) give the tax rate to multiply by. | built |
| 27 | "Keep a buffer of 3–6 months" passed check 19, although the buffer can be worked out. | The amount to move was left to the person. | Check 19 also rejects a buffer step without its amount (a `calc:`, `r_emergency_fund_months`, or an id times a count). | built |

Still open: the gap step gets all checker leads in one input (0 accounted again), and duplicate findings in the partial run were never consolidated because the chain stopped.

## 2d. Fifth run (chain complete) and fixes 28–33

The reply hand-in worked: the whole chain ran to review. Cost and time rose, and cards were lost in new ways.

| Measure | Fourth run (partial) | Fifth run |
|---|---|---|
| Chain | stopped at gap | complete, review queued |
| Wall time / cost | 284 s / $1.63 | 669 s / $2.18 |
| Cards that stored an answer | 49 / 88 | 59 / 106 |
| `part_mismatch` / `limit_reached` | 1 / 0 | 45 / 26 |
| Agents that ended with an empty reply | — | 39 |
| Topics found (scored by hand against the local baseline, with cues) | — | about 10 / 15 |

What went wrong, by class, and the fixes:

| # | Cause | Effect | Fix | Status |
|---|---|---|---|---|
| 28 | T6 has a run-wide proposal cap (80) built for sessions mode. In cards mode every card shares one context, so retries across all cards used it up. Card detection read `_session_phase` from the shared context state, which another request can overwrite. | Late cards got `limit_reached`. | Card steps never count against the run-wide cap; each card is held to two submits by `cards_submit`. `apply_card` passes the card phase to T6 explicitly. | built |
| 29 | A card that never submitted stayed in the open-parts list, so it grew to 46 open cards. | Part inference became ambiguous: 45 `part_mismatch` errors. | `insight_settle` closes the item's open part whether it submitted or not. | built |
| 30 | On Gemini 3, thinking counts toward `maxOutputTokens`. Card agents had 8,000 tokens for thinking plus a long final answer. | 39 agents ended with no text and no tool call. The hand-in got nothing, and several costliest-loan cards were lost. | The card output cap is now 16,000 tokens (billed only when used). The Gemini client records `finishReason`; the twin logs `finish` and `empty` on each model turn; `twin_report` adds `model_turns` (empty turns by role, finish reasons) and `handins`. | built; the next run confirms whether empty turns were `MAX_TOKENS` |
| 31 | Fix 25 allowed whole numbers 1–12 anywhere in a formula. | A typed 8.0% rate in `emi(...)` passed check 15. | `bare_literals` (shared by `dossier_calc` and check 15) allows a whole number 1–12 or 100 only as a multiplier or divisor, with the period set. A typed rate, price or amount is never allowed; the refusal points to `dossier_reference` or `t4_lookup` for values not in the data. | built |
| 32 | Two findings said there was nothing to act on ("no discrepancy", "the loan is active and current"). | Empty insights went to the audit. | New check 20 sends such a finding back as the card's "no". | built |
| 33 | `card_tool_calls` went to 14 in fix 25. | More calls per card, with cost up 25%. | Back to 12: the losses came from empty endings, not from too few calls. | built |

**Reading the run by hand:**
- The investigator now looks up newer balances, as the "Do the checks yourself" rule asks. One card answered "no" to "prepay from idle cash" because the newest balance messages show the cash has fallen. That is the right call on current data, so the local baseline's T1 is now "surplus goes to the costliest loan".
- Cursor scored 7 / 15 topics found because it matched by title. Read by hand, about 10 / 15 were covered. The local baseline now lists match cues for each topic, and the Cursor doc tells it to match by those cues.

## 2e. Four more stage users (orch6) and fixes 34–35

Four stage users (heavy SMS, heavy email, large on both, light) ran through the twin: $0.93–1.49, 313–434 s, no request errors,
catalogue 40–43 of 47, 9–13 live findings each, all depth 3, 1–2 priced, 0 leads accounted. Reading their data against the findings
found two data faults that hit every user (counts only; no user data here):

| # | Class | Cause | Fix |
|---|---|---|---|
| 34 | Wrong date on every bureau account fact (66, 6, 54 and 30 facts across the four users) | `md_facts._fact_row`: for a combined cell ("opened / sanctioned / balance / …") the first date in the value text, the opened date, replaced the row's real as-of (the date reported) | a combined cell no longer supplies a date; each part keeps the row's as-of. Test: `test_combined_cell_parts_keep_the_row_date_not_the_opened_date` |
| 35 | A loan's EMI, tenure or rate printed "blank" on the profile page while the bureau record holds them, so no implied rate was derived and cards handed "find the rate" back to the person | the dossier is built from the page only | `prepare.bureau_terms_md`: for each open non-card loan missing a term, append rows after the page (no fact id moves) from the bureau record of the same last four digits; the normal build derives the implied rate. Test: `test_bureau_terms_fill_a_blank_emi_and_tenure_so_the_rate_is_derived` |

Fixes 36–39 (the four fixes that followed the read; all general, none names a user):

| # | Class | Fix |
|---|---|---|
| 36 | A cash-flow line read the wrong way round, or money that is only the gap between balances | check 21 (`c21_direction`: a month's "in A ; out B" used as spending or income the wrong way) and check 22 (`c22_owed_money`: a formula that only adds or subtracts balances, limits or sanctioned amounts) |
| 37 | Check handed back; duplicates; the weaker member survives; a topic lost in a merge | check 19 widened (locate, retrieve, download, gather, find, log in, "contact … to confirm"; letters, notices, certificates, reward points, due dates; and any "find the rate" step while the dossier holds an implied or stated rate). Consolidate keeps the deepest member (`depth_rank`: priced, personal steps, fewer hand-backs), and a member stays apart when the survivor's own text does not carry its move (`merge_members`). The group step also joins findings that cite the same facts (`join_same_evidence`) |
| 38 | A deadline already past, written as ahead | check 23 (`c23_past_deadline`): an ISO date before the data cut-off next to due/renew/by/before/expires, unless the text says lapsed, missed, already, or "as of" |
| 39 | Empty turns and lost verdicts | card output cap 16,000 → 24,000; the auditor agent gets its own cap (12,000); a `fix` verdict with no fix text now takes the reason as the fix instead of being refused |

Result on two users re-run (counts only; the 0vK5 user's priced findings went 1 → 6, personal steps 13/37 → 23/50; the 1sS8 user's personal steps
12/28 → 21/34, hand-back verbs 29% → 18% of steps, cost +10%). `audit_incomplete` is mostly route-note findings: only route-send findings are
audited, and every proposed finding with no verdict is held with that label. Two audits in ten still end on `MAX_TOKENS` at 12,000.

Still open from this read (all general classes): a finding can misread a cash-flow direction (money in used as spending); the hand-off
detector (check 19) reports 0 while many steps open with check/verify/contact; consolidate keeps the weaker member and can drop a
different topic into another; a rate that differs between a bureau row and a letter is read as an error, not a change; a deadline
already past is not caught; `audit_incomplete` holds about 4 in 9; empty card turns are all `MAX_TOKENS`.

## 3. What changed, file by file (branch `cards-quality-cost`)

| File | Change |
|---|---|
| `tools/cards_stage.py` | Robust result parser; open-part tracking (`_remember_load`, `_resolve_target`, `_forget_load`); `t6_rejected`; last error per part; `result` declared as a string |
| `assets/roles.toml` | `card` role: `t6_propose_finding` and `record_coverage` removed |
| `prompts/cards/investigate_card.md`, `platform_seed.py` | One way out of a card (`cards_submit`); stage submits written as one JSON string |
| `assets/tool_descriptions_v1.json` | `cards_submit` text: JSON string, `part_mismatch`, `t6_rejected` |
| `tools/insight.py` | `review_when_audited` ignores findings routed `note` |
| `tools/cards_platform.py` | Exact `didnt_finish` reason; lead cards checked against all cards; D1 observations routed `note` |
| `steps/s05_cards.py` | Lead cards grouped per area; closed, clean accounts covered by code (shared by worker `cards` and `platform_cards`) |
| `tools/t7_dossier/__init__.py` | `bare_constant` names the numbers and the fix |
| `assets/investigator_cards_v1.json` | `lead_card_group: 3` |
| `platform_twin.py` | Parallel steps and requests; request id on every log row; agent outcome rows; T6 problem codes |
| `twin_report.py` (new) | Counts-only report of a twin run, with the change against a base run |
| `clients/js/*` | Spec rebuilt as **0.6.1**, because the `cardsSubmit` schema changed. Not published |
| `tests/agent/test_cards_quality.py` (new) | Tests for each fix above, on invented data |
| `tools/cards_stage.py` (fix 14) | `_infer_part`, `_ids_in`, `_part_items`; stage worked out from the answer's required fields |
| `platform_seed.py` (fix 14) | `stage` and `part` params on every stage, card, support and consolidate agent step |
| `tools/t2_profile/__init__.py`, `tools/runtime.py`, `tools/t7_dossier/__init__.py` (fix 15) | `t2_fact` reads dossier ids; `get_finding` adds `cited_facts`; shared `lookup_rows` |
| `tools/t6_propose/checks.py` (fix 16) | Check 15: no literal numbers in a money formula |
| `steps/s_cards_package.py`, `tools/cards_platform.py` (fix 17) | `urgent_apart` guard in consolidate |
| `twin_insights.py` (new, fix 18) | Local insights export, `runs/` only |

| `steps/s_cards_package.py` (fix 19) | `_cited` resolves every cited id, adds `newer_values` and `not_shown`; `prompts/cards/support.md` explains both |
| `tools/t6_propose/checks.py` (fixes 20–22) | `newer_values`, wider check 14, tax rule in check 12, new check 19 (`c19_handoff`) |
| `tools/runtime.py`, `assets/tool_descriptions_v1.json` (fix 20) | `get_finding` returns `newer_values`; client spec 0.6.1 regenerated (still unpublished) |
| `prompts/cards/investigate_card.md`, `platform_seed.py` (fix 22) | "Do the checks yourself" rule and its platform tool names |
| `twin_report.py` | `depth` block |

| `platform_seed.py`, `platform_twin.py`, `tools/cards_stage.py` (fix 23) | `with_reply_handins`, `STAGE_OF_AGENT`; `cards_submit` `from_reply`; the twin's `step_output` |
| `dossier/prepare.py` (fix 24) | `add_latest_balances`, called at the end of `write_run` |
| `tools/t7_dossier/__init__.py`, `tools/t6_propose/checks.py`, `assets/investigator_cards_v1.json` (fix 25) | `ALLOWED_COUNTS`, `same_value_ids`; check 15 counts; `card_tool_calls` 14 |
| `tools/t6_propose/checks.py`, `assets/reference.json` (fixes 26–27) | Rate-only money (`_is_rate`); `r_*` limits in the tax rule; tax slab values; the unsized-buffer rule |

| `tools/t6_propose/__init__.py`, `tools/cards_stage.py`, `tools/cards_platform.py` (fixes 28–29) | Card phase passed explicitly; no run-wide cap for cards; settle closes the open part |
| `assets/investigator_cards_v1.json`, `llm/vertex_gemini.py`, `platform_twin.py`, `twin_report.py` (fixes 30, 33) | Card output 16,000; `card_tool_calls` 12; finish reason and empty turns logged and reported |
| `tools/t6_propose/checks.py`, `tools/t7_dossier/__init__.py` (fixes 31–32) | `bare_literals`; check 20 (`c20_nothing_to_do`) |

Tests: `pytest tests` gives 314 passed and 1 skipped.

## 4. Release gate

Nothing merges, publishes or seeds until the orchestrated run in `CURSOR_ORCHESTRATED_RUN.md` passes on fixture users and on the dev stage user.

**From the third run on**, the orchestrated run measures coverage and depth, not this pass bar (section 2b and `CURSOR_ORCHESTRATED_RUN.md` step 4). Cost and time are watched for regressions. The table below stays as the reference it started from.

**Pass bar** (from `twin_report`, compared with the first run):

| Measure | Pass |
|---|---|
| Catalogue answered | 47 of 47, or every miss in `didnt_finish` |
| Hunches screened | all served, or every miss in `didnt_finish` |
| Cards that stored an answer | at least 90% of cards |
| `didnt_finish` rows reading only "did not finish" | 0 (each has a cause) |
| Duplicate pairs among live findings | 0 |
| Review queued | yes |
| Wall time | under 15 min |
| Cost | at most $1.50 for one user |
| Quality review (section 5) | no high-severity problem |

## 5. Quality review rubric

This is general: it judges what kind of finding came out, never one user's facts. For each live finding:
1. **Grounded:** every number and date in the claim is in a cited fact or derived id, and the auditor can resolve each id.
2. **Current:** the cited record is the latest for that item and field, and is not past its end date.
3. **Right account:** the account or person in the claim matches every cited fact.
4. **Right period:** a yearly figure is not a monthly one times 12, and a balance is not called a saving.
5. **Actionable:** a concrete move with steps. A D1 observation is routed `note`.
6. **Not duplicated or contradicted** by another live finding.

At run level:
- the costliest debt is ranked above cheaper debt;
- every area with signal has a finding or a dismissed coverage row;
- every catalogue pattern, hunch and lead is accounted for.

## 6. Staying general: checked on 28 Dec

- The branch diff was searched for user ids, context ids, account-tail patterns, lender and merchant names, and numbers of 5 or more digits. No hits (the only matches were "policy" and step budgets).
- `tests/agent/test_no_overfit.py` passes.
- Each new rule keys on fields, labels, dates, routes or error codes:
  - the closed-account check reads `closed`, `status`, `outstanding`, `balance`, `overdue`, `dpd` and `due` fields;
  - lead grouping keys on each lead's area;
  - D1 routing keys on depth and kind.
- New tests use invented data only.
- The run evidence in section 1 is counts only. The user id is not in this doc.

## 7. Owner decisions

These are not done by the build:
- merging `cards-quality-cost`;
- publishing client 0.6.1;
- the agent-platform bump to 0.6.1 and its deploy;
- re-seeding staging;
- fix 13 (model per step);
- stage users in `allowed_users`.

The working tree's `config/staging.toml` changes (real user ids, `allow_real_users`, `investigator_mode`) are local and must not be committed.


## 2f. Fourteen stage users (orch9), the sheet comparison and breadth fixes 40-46 (28 Dec)

Counts only; users are not named. 14 stage users through the platform twin: $10.29 in total ($0.30-$1.00 a user), 105-404 s, 0 request errors. 12 chains finished; 2 stopped at the gap step (an empty `MAX_TOKENS` turn stored nothing, the next step failed `not_ready`). Live findings 5-22 a user (166 in all) against 375 insights in the owner's sheet. By topic cue, about 20 to 27 of the sheet's 47 top issues were found.

**Primary gaps (all general classes):**
- P1 The sweep reads only the profile page. 457 of 625 catalogue checks (73%) came back `not_enough_data` and nothing searched the raw messages for them. The raw data holds the entity for every missed topic.
- P2 The catalogue had no class for service-bill dues, restricted or dormant accounts, exposed credentials, repeating same-payee debits, vehicle papers and toll tag, refused or lapsed cover, held or stuck money, merchant-device fees.
- P3 One empty turn in the optional gap step ended a run before grouping, audit and review (2 of 14).
- P4 62 cards ended without a submission over 4 users; 131 `part_mismatch`, 102 `no_ledger`, 74 `bare_constant`.
- P5 Depth flat: all depth 3, `d4` 0, 0-3 priced, 0 of 8 leads accounted.

**Fixes 40-46:** 40 a search card (group `patterns`) for every catalogue pattern the sweep could not settle, capped by `breadth_extra.pattern_probe` (36); 41 eight new general catalogue entries; 42 the gap step carries on when it stored nothing; 43 `card_tool_calls` 12 to 16; 44 the probe question says to answer only for the pattern and to stop within about six calls; 45 `dossier_ledger` with no ledger steers to `t1_search`; 46 three tool-description edits. Tests: 325 passed, 1 skipped; the overfit guard passes.

**Result on 4 users, three runs each (before, first probe, with the new classes):** topics found by cue 6, 7, 10 of 14; cards answered 28-36, 40-54, 54-62; live findings 9-15, 11-22, 16-20; cost $0.74-0.87, $1.15-1.22, $1.22-1.60; time 281-344, 321-490, 421-484 s. Better on breadth, at +45-80% cost. Depth and pricing are unchanged. Four topics are still missed even though their cards ran and answered "no" (a search and model issue).

Handover for staging: `CURSOR_STG_5USERS_HANDOVER.md`.
