# Stage insight system: generic gaps, fixes, and improvements

**Status:** for review · 24 Dec 2026  
**Audience:** Anvesh, Aarsha, Shyam, and reviewers  
**Scope:** the staging insight agent (`stage_v1` source, session investigator, T1–T6, review path)  
**Constraint:** every finding and every proposed fix is generic. Nothing here is a rule for one user, one lender, or one amount.

This document is the review pack. It records how the baseline insights were generated, what the current stage system does, where the two diverge, and the ranked generic work that would get the most from the stage system.

---

## 1. What this review is asking

Please review:

1. Whether the gap diagnosis is correct.
2. Whether the proposed fixes stay generic.
3. The priority order.
4. What should be built first, and what should wait.

Do not treat the 10-user miss list as a backlog of profile-specific rules. Those misses are symptoms. The same holes will appear on the next profile unless the system asks the questions and checks the cards.

---

## 2. Method and evidence

| Source | What it contributed |
|---|---|
| Baseline generation notes (`Untitled-3`) | The v3 / v3.1 / v3.2d steps and prompts that produced the comparison insights |
| Baseline insights (`Untitled-2`) | 14 users, 165 messages |
| Staging runs, 23–24 Dec 2026 | 10 listed users, findings in `gs://goodscore-profile-stage/smart-human/agent/runs/{user}/{context_id}/` |
| Comparison of the 10 staged users | Baseline messages vs generated findings. Writer produced 0 customer messages, so the comparison is messages vs findings |
| Code | `smart_human/agent/`, `smart_human/pipeline/nodes/n8_bureau.py`, `smart_human/config/staging.toml` |

Three gap passes were run (pipeline, data/prep, quality gates). High-impact claims were then checked in code before they were listed here.

**Comparison totals on the 10 staged users** (130 baseline messages):

| Result | Count |
|---|---|
| Full match (same issue and same action) | 11 |
| Partial match (same topic, different action, amount, account, or severity) | 53 |
| Missed or conflicted | 66 |
| Generated findings | 111 |
| Findings with empty `action` | 97 / 111 |
| Customer messages written | 0 |

Four baseline users were never run on stage: `1LkC`, `1IZ4`, `0fdQ`, `1BFw`. They are out of the match counts.

Baseline is not treated as ground truth. Some generated findings were more current than the baseline. The point of the comparison is coverage, actionability, and packaging, not copying the baseline text.

**Privacy.** This file uses user IDs only. It does not copy customer amounts, account numbers, or message text.

---

## 3. How the baseline insights were generated

Principle from the baseline notes: **the model judges; code owns everything checkable** (ids, arithmetic, figure checks, what is sent).

### 3.1 Steps

The current production path (v3.1 / v3.2d) is:

```
prepare (code)
  -> understand
  -> breadth (catalogue sweep + lens explore)
  -> link
  -> area specialists (hunch cards)
  -> one investigator per card (tool loop, code checker inside the loop)
  -> gap round
  -> support / group / consolidate / repeats / prioritize
  -> write customer message
  -> code gate (what is sent)
```

v3.2d added profile and card caches, a strict card merge, and general `verify.py` checks (rate applied to a running total, newer value supersedes older, a saving counted twice). Those checks name no lender and no amount.

v3 skipped the catalogue sweep and used area specialists plus a gap walk of the hunch library.  
v3.1-nosweep skipped the catalogue sweep on held-out profiles, to check the catalogue was not leaking answers.

### 3.2 What the baseline gave each step

- A whole-profile brief, plus code-derived numbers (`d###`), current account state, and public reference values (`r_*`).
- Lenses: debt cost, credit health, payments risk, cash and savings, protection, tax and compliance, data and identity, spending and fees.
- A catalogue of 47 known money patterns, used as a checklist. Each pattern is a question the evidence must settle.
- A hunch library for area specialists. The stage copy is `assets/hunches_v1.json`: 231 questions across 29 areas (v1 56, catalogue 47, audit 16, lifestyle audit 29, web research 83).
- Investigator tools: facts, timeline, ledger, calc, reference, findings, and (v3.2d) public web prices.
- A code checker inside the card loop, so a rejected card is fixed in the same session.
- A gap round that walks uncovered angles: loan cost, freed EMI, idle cash vs debt, payments to people, settled/written-off marks, mandates after closure, tax, existing cover first, fraud messages, recurring bills, statutory benefits, unused code checks.
- Packaging that groups same-story findings, merges to one decision, drops only true repeats, then orders by urgency and value.
- A writer that turns one checked insight into a customer message, then a code gate.

The catalogue and hunches are **questions**, not answers. A pattern applies only when this person's facts support it.

---

## 4. What the stage system does today

### 4.1 Source and prep

Staging source is `stage_v1:{user}` (`smart_human/agent/sources/stage.py`, `[stage]` in `config/staging.toml`).

Without a prepared facts folder, the first read builds:

| Written | Content |
|---|---|
| `n3/messages.jsonl` | Every SMS and email, **unlabelled** |
| `n8/bureau.json` | Credit report through the pipeline N8 adapter |
| `n9/profile_v1.1.md` | Uploaded profile page |
| `_stage_report.json` | Counts only |

Not built in this mode:

- N4 labels (`sender_type`, `msg_type`, parsed amounts)
- N5 / N7 ledger
- N6 document extract (attachments are counted, not read)
- Structured profile (`t2_fact`, outline, section)
- App bills and subscription as T1 items

`FactsV1` then serves T1 (search, get, count, timeline, facets), T2's profile page, and masking.

Run prep (`s01_run_prep.py`) marks a source missing when no items of that source exist. On all 10 staging runs, **app records: no data**, **documents: no data**, and **profile page only**.

### 4.2 Investigator sessions

`investigator_sessions_v1.json` splits the run:

1. Propose sessions by area group (`credit`, `income`, `work`, `bills`, `spend`, `protection`, `save`, `legal`), then `unmapped`.
2. One investigation session per draft finding, cap 24. Findings over the cap are held as `not_investigated: over finding cap`.
3. Closing session: opportunities, links across findings, D4 story and plan. It must run `loan_flow` and `cash_calendar`.
4. Investigation of any drafts the closing session added.

`session_text()` gives each propose session: run context, the group's areas, the full area map, checker findings, findings so far, and a **slice** of the profile page. It does **not** give the hunch questions.

`insight_area_brief` already loads those questions through `_hunches_by_area()`. Session mode does not call that brief.

The investigator prompt (`prompts/investigator.md`, status `ready`) includes a short expert checklist. Its front matter says: **"Code does not check the proposal."**

### 4.3 Propose and checks

`t6_propose_finding` is the only way a finding enters the run.

On the session path (`STORE_PHASES = propose, investigate, closing`):

- Required fields: `area`, `title`, `claims` only.
- The finding is stored as given.
- Checks 1–11 do not run: fields, IDs, numbers, money, knowledge, person, time, howto, subject, card, duplicate.

Off the session path (platform one-area run), those checks still run.

`normalise()` converts a string `action` to `{text, cites}`. An empty `{}` stays empty. Check 10 (`c_card`) would reject an empty action unless `kind` is `question`. That check is skipped on the session path, which is why 97 of 111 findings stored an empty action.

### 4.4 Later steps

Registry (`steps/registry.py`):

| Step | Name | State |
|---|---|---|
| 4 | checkers | `CHECKERS = []` |
| 6 | coverage | stub |
| 7 | dedupe | stub |
| 8 | tier0 | stub |
| 9 | auditor | built; prompt status `proposed` (runs; send stays blocked) |
| 10 | safety | stub |
| 11 | review | stub in the local registry; platform `insight_review` closes the run |
| 12 | ordering | stub |
| 13 | writer | built; prompt status `proposed` |
| 14 | outbox | stub |

Tools `insight_coverage`, `insight_dedupe_tier0`, and `insight_safety_order` exist. The local step registry still points at stubs. Safety rules are not written yet.

Platform intents: `insight_user_run` queues investigation. Per-finding `insight_audit_finding` follows. `insight_review` closes for a person. Writing is a later intent, `insight_write_message`, one finding at a time, after review. `insight_send` exists as a plan; outbox is not built.

The 10 staging runs stopped at `in_review`. Zero messages is the current platform path, and also a quality stop: empty actions and an uncalibrated writer.

### 4.5 What the 10 runs actually used

Raw data **was** queried.

| T1 tool | Calls |
|---|---|
| search | 491 |
| get | 310 |
| facets | 326 |
| count | 85 |

Citation counts on stored findings: SMS 745, email 255, bureau 171, profile page 86, fact 26, document 0.

Used: SMS, email, bureau, profile page.  
Not used: attachments, labelled facts, app records, ledger, structured profile facts.

---

## 5. Baseline step vs stage

| Baseline step | Stage | Note |
|---|---|---|
| Prepare / understand | Partial | Prep builds the index and current state. No shared understand brief. |
| Catalogue sweep | Missing | Catalogue rows exist inside `hunches_v1.json`. Propose sessions never receive those questions. |
| Lens explore | Partial | Area-group sessions cover breadth. No explicit lens pass. |
| Link / group / consolidate | Missing | Dedupe is a stub. The same account can become several findings. |
| Area specialists | Partial | Sessions exist. Expert questions from the hunch library are not injected. |
| One investigator per card | Present | Each draft finding gets its own investigation session. |
| Gap round | Partial | Closing asks for opportunities and a plan. It does not walk uncovered angles. |
| Code checker on the card | Missing in sessions | Session propose stores drafts after checking `area`, `title`, `claims` only. |
| Prioritize / write / gate | Missing or later | Review closes the run. Writer is a later intent. Outbox is not built. |

---

## 6. Why the 10-user misses happened

These themes appeared across users. They are listed as **generic coverage holes**, not as rules to add.

| Theme | Why the stage system misses it |
|---|---|
| Life / health cover vs debt | Protection questions are not in the session bundle. Attachments and insurance PDFs are not read. Closing does not require an existing-cover-first walk. |
| Stop new credit while overdue | Enquiry and application questions are not swept. No catalogue pass. |
| Settled / written-off status | Bureau is queried, but the gap walk does not require a status-and-NOC pass. |
| Tax notices, deductions, filing | Tax is inside the bills/legal slices. No required gap angle. |
| Unlabelled cash flow / payments to people | No N4 labels, no ledger, `cash_calendar` and `loan_flow` return zeros. |
| Emergency buffer / idle cash | Same ledger hole. Closing mentions idle money, but the calculators have no rows. |
| App bills and subscription | N8 `_app_data()` reads `bq_tabs_*`. Stage writes `chat_api_*`. App items stay empty. |
| Empty actions | Session path skips check 10. Empty `{}` is stored. |
| Duplicate findings | Session path skips check 11. No group/consolidate step. |
| Zero messages | Run stops at review. Writer is a later intent. Writer prompt is still `proposed`. |

The investigator prompt already tells the model to look for lapses, charges, duplicates, cheaper options, and rights. Without the hunch list, the ledger, labelled messages, and a required gap walk, those instructions are easy to under-run.

---

## 7. Ranked generic fixes

Each fix is meant to work for any user. Acceptance is written so a reviewer can tell when it is done.

### P0 — do these first

#### 1. Turn T6 checks back on at investigation commit

**Problem.** Session path stores a finding after checking only `area`, `title`, and `claims`. Empty actions, bad IDs, uncited numbers, and duplicates can be stored. The investigator prompt says code does not check the proposal.

**Fix.** Keep drafts unchecked if propose sessions need a cheap write. On the investigation update that sets status `proposed`, run the same exact checks the off-session path already runs (1–4, 6–11, and 5 when the exact checks pass). Reject with the existing problem list so the same session can fix the card.

**Where.** `smart_human/agent/tools/t6_propose/__init__.py`, `checks.py`, `prompts/investigator.md`.

**Done when.** An investigation update with empty action, a missing evidence ID, or a duplicate key is rejected. A complete card is stored. Propose drafts may still be stored unchecked.

**Do not.** Invent a default action to make a card pass.

#### 2. Normalize empty `action` objects

**Problem.** A string action becomes `{text, cites}`. An empty `{}` stays `{}`. Check 10 then sees no text.

**Fix.** In `normalise()`, treat missing, empty string, empty dict, and dict with blank `text` as no action. Leave the reject to check 10, except for `kind=question`.

**Where.** `t6_propose/__init__.py` `normalise()`.

**Done when.** `action: {}` and `action: {text: ""}` are stored as empty and fail check 10 unless the finding is a question.

#### 3. Inject generic expert questions into each propose session

**Problem.** `hunches_v1.json` already holds 231 questions, including the 47 catalogue rows. `insight_area_brief` serves them. `session_text()` does not. The session therefore never sees the checklist the baseline specialists screened.

**Fix.** For each propose session, add the hunches for that session's areas: id and question only, plus confirms/kills when the session is one area. State in the task that a question is not a finding. The evidence must settle it.

**Where.** `steps/s05_investigator.py` `session_text()`, reuse `_hunches_by_area()` and `_expert_questions()` from `tools/insight.py`. Update `investigator_sessions_v1.json` `group_task`.

**Done when.** A credit-group session bundle contains the credit-area questions. A finding is still stored only when the tools support it.

**Do not.** Paste catalogue answers, lender names, or "this pattern applies" into the bundle.

#### 4. Add a generic gap walk in the closing session

**Problem.** `closing_task` asks for opportunities, links, and a D4 plan. It does not require a pass over angles the group sessions often leave open.

**Fix.** Add a required walk of generic angles, skip any the data cannot support, and do not repeat a listed finding unless the new item adds a different move:

1. Each open loan's cost and prepay order.
2. A loan ending soon: where the freed EMI goes.
3. Cash vs costly debt vs no buffer, after checking the money is not a payout, advance, or float.
4. Payments to people that match an EMI or premium, or a large one-off payment to a person.
5. Settled / written-off marks, DPD, score trend.
6. Mandates still active after closure; duplicate charges; bank charges.
7. Tax notices, deductions, filing deadlines visible in the data.
8. Protection: existing cover first, then a gap sized to debt and stated income.
9. Fraud and scam messages: do not engage.
10. Recurring bills with a cheaper plan, or a stopped service still billed.
11. Employer or statutory benefits the data shows.
12. Code checks that fired and no finding covers.
13. A public rule only when the data shows the product and the rule changes the move.

This is the baseline `gap` list, kept as questions. It names no user.

**Where.** `investigator_sessions_v1.json` `closing_task`, and the closing section of `prompts/investigator.md`.

**Done when.** The closing bundle lists these angles. The session must either cover each reachable angle or say why the data cannot.

#### 5. Load app bills and subscription from the API bundle

**Problem.** Stage `build_folder()` writes the API row as `chat_api_<date>/` and runs N8. N8 reads the credit report from `chat_api_*`, then `_app_data()` looks only for `bq_tabs_*`. Stage never writes `bq_tabs_*`. `app_data.json` is empty. T1 has no app items. Prep reports `app records: no data`.

**Fix.** Teach `_app_data()` (or a stage adapter) to read bill and subscription payloads from the `chat_api_*` dump the stage pull already writes. Keep values as reported. Do not invent bills.

**Where.** `smart_human/pipeline/nodes/n8_bureau.py` `_app_data()`, `smart_human/agent/sources/stage.py`, `facts_v1.py` `_app_items()`.

**Done when.** A stage user whose API bundle has bill or subscription data produces `source=app` T1 items, and prep no longer says app records have no data when those files exist.

---

### P1 — data and prep

#### 6. Label messages without waiting for the full facts pipeline

**Problem.** Stage messages have no N4 labels. `FactsV1` then sets `sender_type` to `unknown` and `msg_type` from an empty label. T1 label filters fail. Current-state account lines only fire for known `sender_type`s, so they stay blank. Unmapped becomes the dump of almost every message.

**Fix.** Either run N4 on the stage messages, or add a conservative labeller: sender-type from the existing sender table, a small msg-type pass, and amounts only when the text states them. Mark heuristic labels as heuristic. Do not treat a guessed amount as a verified rupee figure.

**Where.** `sources/stage.py` `build_folder()`, `facts_v1.py` message items, `s01_run_prep.py` current-state rules.

**Done when.** A stage run can facet by `sender_type` and `msg_type`, and current-state account lines can fire when the messages support them.

#### 7. Build a ledger or a generic cash-flow index

**Problem.** No N5 ledger. `loan_flow` and `cash_calendar` read ledger rows and return zeros. Life-change lines stay empty. Closing is told to run those calculators anyway.

**Fix.** Prefer running N5 on labelled stage messages. A bureau-only synthetic ledger is weaker and must not be used for money totals. Until a ledger exists, closing should not treat calculator zeros as a cash-flow finding.

**Where.** Stage folder build, `facts_v1.py` ledger, `t3_calc/library.py`, closing bundle text in `s05_investigator.py`.

**Done when.** A user with labelled payment messages has ledger rows, and `cash_calendar` / `loan_flow` use those rows. With no ledger, the closing task says the calculators cannot price cash flow.

#### 8. Index email attachments and documents

**Problem.** `locate()` counts attachments. `build_folder()` records `read: false`. T1 has no `doc:` items. Cover letters, insurance PDFs, and closure letters never become evidence. All 10 runs cited 0 documents.

**Fix.** Run the existing N6 extract, or a bounded first step: index attachment metadata and extract text from readable PDFs into `doc:` items. Locked or garbled files stay on the missing-source list, as prep already does.

**Where.** `sources/stage.py`, N6, `facts_v1.py` `_doc_items()`.

**Done when.** A user with readable attachments has `doc:` items T1 can get, and findings can cite them.

#### 9. Publish a structured profile and derived numbers

**Problem.** Page-only mode: `t2_fact`, outline, and section tools are unavailable. There are no `fact:` IDs and no code-derived rates, utilisation, or payment metrics. The baseline priced moves from `d###` numbers. Stage investigators must re-find every figure in raw text.

**Fix.** After labels and ledger exist, publish the structured profile the T2 tools already expect, plus derived numbers with formulas. Until then, keep page-only mode honest in the session bundle.

**Where.** Stage folder / facts publish path, T2, run prep missing-source text.

**Done when.** A prepared stage user can call `t2_fact` and cite `fact:` IDs. Derived numbers carry their formula and inputs.

#### 10. Add a shared understand brief

**Problem.** Each session sees `profile_always` plus a keyword slice of the page. Cross-section stories (income timing vs EMI date, cover vs debt, cash vs loan cost) are easy to miss.

**Fix.** One understand step, or a code-built brief: who this person is financially, tensions, interactions, what stands out, what is missing. Give that brief to every session. The brief cites IDs. It does not propose findings.

**Where.** New prep artifact, `session_text()`, optional understand prompt.

**Done when.** Every propose, investigate, and closing session receives the same brief.

---

### P2 — packaging and review

#### 11. Link and consolidate same-account stories

**Problem.** No group/consolidate step. One bounce, its charges, and the mandate behind it can be three findings. The writer would emit one message per finding.

**Fix.** After investigation, group findings that share a root cause and the same decision. Keep different decisions apart even on the same account (price vs overdue). Merge only true repeats.

**Where.** Step 7, or a packaging step before review. Baseline `link` / `group` / `consolidate` / `repeats` are the model.

**Done when.** Review sees one finding per decision, with member IDs kept.

#### 12. Prioritize and order before review

**Problem.** `insight_safety_order` exists. Steps 10 and 12 are stubs. Safety rules are not written. Review has no stable order.

**Fix.** Order by urgency, money at stake, what unlocks other moves, and effort. Route generic notes separately. Write the safety rules as generic checks (wrong person, stale figure, unsafe action), not as user stories.

**Where.** `tools/insight.py` `safety_order`, registry steps 10 and 12.

**Done when.** The review bundle lists every open finding once, in order, with held and removed items still visible.

#### 13. Surface held and removed findings in review

**Problem.** A held core story can disappear from the writer and the review order. Rule A8: nothing dropped silently.

**Fix.** Review shows held and removed findings with the reason (`not_investigated`, auditor hold, over cap, duplicate). A person can restore or confirm the drop.

**Where.** Review bundle, `insight_close`, dashboard if that is the review surface.

**Done when.** Every finding ends the run as ready, held with a reason, removed with a reason, or on the did-not-finish list, and review can see all four.

#### 14. Wire coverage, dedupe, and tier0 as real steps

**Problem.** The tools exist. The local registry still points at stubs. Session mode can finish with weak coverage and unchecked cards.

**Fix.** After investigation and closing: coverage check, one fill pass for unanswered areas with data, dedupe by insight key, then the exact T6 checks again on every open finding. This is the backstop if a session still stores a weak card.

**Where.** `steps/registry.py`, existing insight tools.

**Done when.** A local deep run executes steps 6–8, and a finding that fails tier0 does not reach review as ready.

#### 15. Calibrate writer, then run it after review

**Problem.** `writer.md` is `proposed`. Staging runs stop at `in_review`. Zero messages is expected until review approves findings and `insight_write_message` runs. Empty actions would also make messages unusable.

**Fix.** First make findings actionable (fixes 1–2). Then calibrate the writer on a gold set. Then run one write intent per approved finding. Do not mark the writer `ready` before that check.

**Where.** `prompts/writer.md`, `s13_writer.py`, platform `insight_write_message`.

**Done when.** An approved finding with numbered steps produces a message that adds no fact, and a gold-set review has signed the prompt off.

---

### P3 — after review and writing work

#### 16. Build outbox / send

**Problem.** `insight_send` is planned. Outbox is a stub. Nothing reaches the user. Send is also blocked while prompts stay on the placeholder list (`proposed` counts as a placeholder for send).

**Fix.** Build outbox rows and follow-ups only after review and writing work. Keep the existing rule: nothing is sent without verifier and human review.

**Where.** Step 14, `insight_send`.

**Done when.** An approved, written message can be queued, and a blocked run still sends nothing.

---

## 8. Further improvements

These are useful after the P0/P1 work. They are still generic.

| # | Improvement | Why |
|---|---|---|
| 17 | Port checkers (step 4) | `CHECKERS = []`. The baseline used code checks as leads the gap round had to cover or dismiss. |
| 18 | Add a catalogue sweep session | Area groups can still miss a pattern that sits across groups. A sweep answers each catalogue row `applies` / `does_not_apply` / `not_enough_data`. Questions only. |
| 19 | Add lens explore | Eight open breadth questions catch combinations a checklist misses. |
| 20 | Raise or schedule the 24-finding investigation cap from measured runs | Drafts over the cap are held uninvestigated. Tune from runs; do not drop them silently. |
| 21 | Give investigation sessions the same hunches and brief as propose | The investigator of one card still needs the expert kill conditions for that area. |
| 22 | Require kill-condition test in the investigation task | Baseline `investigate_card` tested kills before answering yes. Stage `investigate_task` asks for counter-evidence, but does not name the card's kill line. |
| 23 | Add money formula / calc requirement for priced moves | Session cards can store a money figure with no `calc:` source if checks stay off. After checks are on, keep A1. |
| 24 | Public price lookup, with no personal data in the query | Baseline v3.2d used web values (`w###`) for plans, rates, and rules. Stage has `t4_lookup` / `t5_find`. A public-price tool would help bills and refinance cards if queries stay generic. |
| 25 | Area playbooks on the investigation session | Baseline v3.2d added generic how-to-investigate notes for bills, bureau, debt, fees, income, insurance, legal, lifestyle, savings, synthesis. These are methods, not answers. |
| 26 | Strict card merge in code | Merge cards with high evidence overlap and near-identical titles, without dropping a distinct move. |
| 27 | General verify checks | Reject a rate applied to a running total; a newer value of the same field supersedes an older one; a saving counted twice counts once. No lender names. |
| 28 | Current-state block in every session | Prep already builds current state. Sessions should see the latest dated figure so an old overdue is not treated as current. |
| 29 | Calibrate the auditor on a gold set | `auditor.md` is `proposed`. It runs. Send stays blocked until it is ready. |
| 30 | Run the four baseline users that were never staged | `1LkC`, `1IZ4`, `0fdQ`, `1BFw` are needed before any coverage claim about the full 14-user set. |
| 31 | Re-run the 10 users after P0 | Measure full / partial / miss again. Do not add rules for remaining misses until the generic holes are closed. |
| 32 | Profile and card caches | Baseline v3.2d cached the shared profile and the card brief. Useful for cost after quality is in place. |
| 33 | Daily / changes run | Out of this review's first cut. The deep-run holes should be closed first. |

---

## 9. Keep

- Session split: one area group at a time, then one investigation per finding.
- Raw SMS, email, and bureau query tools. The 10 staging runs did use them.
- Independent auditor with counter-evidence search.
- Evidence IDs on claims, person tags, and as-of dates.
- Resume-safe session transcripts.
- The rule that the model judges and code owns checkable facts.
- Human review before anything is sent.

---

## 10. Do not do

- Do not add lender names, amounts, or one user's story to prompts or area rules.
- Do not treat the catalogue or the hunch library as answers. Use them as questions the evidence must settle.
- Do not invent a default action when the finding has none.
- Do not mark writer or auditor `ready` before a gold-set check.
- Do not encode the 10-user miss list as area rules.
- Do not use a bureau-only synthetic ledger for money totals.
- Do not treat heuristic labels or unverified units as priced rupee figures.
- Do not send while prompts remain `proposed` or placeholders are in use.

---

## 11. Suggested build order

1. Fixes 1 and 2: checks and empty action. Quality floor.
2. Fixes 3 and 4: hunches in sessions, gap walk at close. Coverage floor.
3. Fix 5: app bills from the API bundle. Small source bug.
4. Fixes 6–8: labels, ledger, documents. The data the baseline tools assumed.
5. Fixes 9–10: structured profile and understand brief.
6. Fixes 11–14: packaging, order, held items, real steps 6–8.
7. Fixes 15–16: writer calibration, then outbox.
8. Re-run the 10 users. Then run the four users that were never staged.

---

## 12. Review questions

1. Should propose drafts stay unchecked, with checks only at investigation commit?
2. Should the 231 hunches go into every propose session, or only the 47 catalogue rows plus the area's v1 questions?
3. Is a heuristic stage labeller acceptable before full N4, if labels are marked heuristic?
4. Should closing refuse to write a cash-flow D4 when the ledger is empty?
5. Should writer calibration wait until empty actions are gone?
6. Is the 24-finding investigation cap right for stage users?
7. Which of the further improvements (17–33) belong in the next build, and which wait?

---

## 13. Code and asset index

| Item | Path |
|---|---|
| Stage source | `smart_human/agent/sources/stage.py` |
| Facts adapter | `smart_human/agent/sources/facts_v1.py` |
| Staging config | `smart_human/config/staging.toml` |
| N8 app reader | `smart_human/pipeline/nodes/n8_bureau.py` |
| Run prep | `smart_human/agent/steps/s01_run_prep.py` |
| Session investigator | `smart_human/agent/steps/s05_investigator.py` |
| Session tasks and limits | `smart_human/agent/assets/investigator_sessions_v1.json` |
| Hunch library | `smart_human/agent/assets/hunches_v1.json` |
| Area brief / hunches | `smart_human/agent/tools/insight.py` |
| T6 propose | `smart_human/agent/tools/t6_propose/__init__.py` |
| T6 checks | `smart_human/agent/tools/t6_propose/checks.py` |
| Investigator prompt | `smart_human/agent/prompts/investigator.md` |
| Auditor prompt | `smart_human/agent/prompts/auditor.md` |
| Writer prompt | `smart_human/agent/prompts/writer.md` |
| Step registry | `smart_human/agent/steps/registry.py` |
| Checkers | `smart_human/agent/steps/s04_checkers.py` |
| Writer step | `smart_human/agent/steps/s13_writer.py` |
| Platform intents | `smart_human/agent/platform_seed.py` |
| Calculators | `smart_human/agent/tools/t3_calc/library.py` |
| System design | `docs/agent-v1/00_SYSTEM_v1.md` |

---

## 14. One-page summary

The stage system already queries raw SMS, email, and bureau, and it already investigates each draft finding. It does not yet do the generic work the baseline used to get coverage and actionability:

- ask the hunch and catalogue questions,
- walk uncovered angles at close,
- check the card in code,
- read labelled messages, ledger, documents, and app bills,
- package one decision per story,
- write only after review.

Fix those as system behaviour. Do not patch them as rules for the 10 profiles already run.
