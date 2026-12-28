# Cards engine on agent-platform: every v3.2d step as a platform step, tools in smart-human

**Status:** plan, reviewed · 24 Dec 2026
**For:** the Cursor agent that builds it, and the owner who merges
**Repos:**
- `smart-human`: tools, code steps, seed, and the client package `@arthvit/smart-human-client` 0.6.0.
- `agent-platform`: bump the package; one optional change (section 10).

**Builds on:** `CARDS_ENGINE_MERGE_PLAN.md`, which runs the cards engine inside the worker (commits `ae9f592`, `0f83398`). That engine stays and is the reference: on the same input and the same mock answers, the platform version must give the same findings.

**Rule that overrides everything below:** stay general. No lender names, amounts, user stories or one user's misses in prompts, assets, checks or tests. Run reports carry counts and ids only.

---

## 1. What changes

Today the whole cards engine runs inside one Cloud Task in the smart-human worker: understand, breadth, specialists, card loops, gap and packaging (`api/agent_worker.py` → `steps/s05_cards.py` → `steps/s_cards_package.py`). agent-platform only starts it and audits afterwards.

After this plan:
- every model step of the v3.2d harness is an agent-platform **AGENT** step;
- every code step is a platform **TOOL** step that calls smart-human;
- smart-human keeps the data, the checks and the state;
- the platform makes the model calls, so they appear in its usage, traces, Temporal history and budgets.

| v3.2d step | Today | On the platform |
|---|---|---|
| 1 Prepare (facts, derived, state, dossier, leads) | `s01_run_prep`, `dossier/prepare.py` | TOOL `insight_dossier_build` |
| 2 Cache | `llm.create_cache` | dropped (section 9) |
| 3 Understand | `Engine.understand` | AGENT `cards_understand` |
| 4a Sweep, catalogue in batches | `Engine.sweep` | one AGENT step per batch, `cards_sweep` |
| 4b Lenses | `Engine.explore` | one AGENT step per lens, `cards_explore` |
| 5 Specialists, one per area group | `Engine.specialists` | one AGENT step per group, `cards_specialist` |
| 6 Cards, strict merge, coverage, leads | `finding_cards`, `merge_cards`, `account_coverage`, `checker_cards` | TOOL `insight_cards_build`, which also queues step 7 |
| 7 Card investigation | `Engine.investigate_card` | one request per card: intent `insight_card` |
| 8 Web values | `t4_lookup` from the card loop | the same tool, called by the card agent |
| 9 Gap | `Engine.gap` | intent `insight_cards_gap`; its cards go back through `insight_card` |
| 10 Verify | T6 checks | T6 checks inside `t6_propose_finding`, unchanged |
| 11 Support, batches of 6 | `s_cards_package.support` | one request per batch: intent `insight_support_batch` |
| (worker s06) Coverage fill | `s_cards_package.coverage` | TOOL `insight_cards_build {round: fill}`; its cards go through `insight_card` |
| 12 Score | not in the worker | not in this plan (section 13a) |
| 13 Group, then consolidate | `group_stories(ctx, "group")`, `consolidate` | intent `insight_group`, then one `insight_consolidate` per story |
| 13 Repeats, then consolidate again | `group_stories(ctx, "repeats")`, `consolidate` | intent `insight_repeats`, then one `insight_consolidate` per story |
| 15 Repair | not in the worker | not in this plan (section 13a) |
| (worker s08) Tier0 | `s_cards_package.tier0` | TOOL `insight_tier0`, before prioritize, as the worker runs it |
| 16 Prioritize | `ordering` | intent `insight_prioritize`: AGENT, then TOOL `insight_order` applies it, then audit queueing |
| 17 Write | `insight_write_message` | unchanged |
| 18 Gate | `insight_send` with `assets/gate.json` | unchanged |
| 19 Report | `insight_close` | unchanged (the savings split is section 13a) |

## 2. Platform rules this design follows

Checked in `agent-platform` at `50f6a8b`, and in smart-human `service/dispatch.py`.

1. **A plan is a fixed set of steps that depend on each other, with no loops** (`src/workflows/planner.ts`, `plan-executor.ts`). Steps whose inputs are ready run at the same time. The only step types are `AGENT` and `TOOL` (`src/models/task.ts:74`).
2. **An AGENT step sees the results of its task's TOOL steps** (`step-results.ts` `toolSources`). A TOOL step loads what the model must read, and the AGENT step after it reads it.
3. **An agent's answer is free text.** Structured output goes through a tool, as `submit_verdict` and `submit_message` already do.
4. **Fan-out happens outside the plan.** A smart-human tool posts one `/v1/requests` per item, as `agent_worker.run_investigate` does for audits. The request id is `<context_id>:<stage>-<item>`, so a retry does not queue the same item twice.
5. **Fan-in is the last settle.** Every fan-out intent ends with a settle TOOL step. Under the run lock (`core/lock.py`), the settle that finds the stage complete starts the next stage once. This is the pattern of `review_when_audited` in `tools/insight.py`.
6. **The service picks the role from `body._step`** (`dispatch._role_from_step`), then the role's allow-list from `assets/roles.toml`. **A `_step` the service does not recognise gets no allow-list.** So every new agent step must send a `_step` that maps to a role with a `tools` list (section 6.1).
7. **Agent rows carry model, thinking, tools and instructions. They have no temperature** (section 10). Use the Vertex Gemini model the worker uses (`[llm] model`), on provider `vertex`.
8. **Side-effect tools need the `idempotency-key` header.** The platform sends it, and the service returns the first answer again for the same key (`dispatch.handle`).
9. **The privacy guard still applies.** The guard (`is_fixture` / `allow_real_users` / `allowed_users`) runs when `svc.context` opens a source, and every platform tool call opens the context through it. A user who is not allowed never reaches `cards_input`, so the platform model never sees their data. PR C has a test for this.

## 3. Request chain for one user

```
trigger.py --send    intent insight_cards_run                         (1 request)
  s1  TOOL  insight_context
  s2  TOOL  insight_dossier_build                    fails the request when there is no profile page
  s3  TOOL  cards_input  {stage: understand}
  s4  AGENT cards_understand                         → cards_submit {stage: understand}
  for each sweep batch b:   TOOL cards_input {stage: sweep, part: b}      → AGENT cards_sweep         (after s4)
  for each lens l:          TOOL cards_input {stage: explore, part: l}    → AGENT cards_explore       (after s4)
  for each area group g:    TOOL cards_input {stage: specialist, part: g} → AGENT cards_specialist    (after every sweep and explore step)
  sN  TOOL  insight_cards_build {round: first}       cards → queues the first `card_window` insight_card requests
        │
        insight_card × N        (window: at most `card_window` open at once; each settle queues the next card)
        │   s1 TOOL  cards_input {stage: card, part: <card_id>}
        │   s2 AGENT card_investigator                optional; ends with cards_submit {stage: card}
        │   s3 TOOL  insight_settle {stage: card, item: <card_id>}
        │   the last settle of round first queues ↓
        insight_cards_gap   (1)
        │   s1 TOOL cards_input {stage: gap} → s2 AGENT cards_gap → s3 TOOL insight_cards_build {round: gap}
        │   gap cards → insight_card × M (same window); no gap cards → the fill round starts at once
        │   the last settle of round gap starts the fill round:
        │   insight_cards_build {round: fill} is called by the settle (code, not a request): one card per area that has
        │   signal and no finding or coverage row (s_cards_package.coverage) → insight_card × F; none → support starts.
        │   The last settle of round fill writes a dismissed coverage row for each area still uncovered, and a
        │   didnt_finish row for any area that has neither, as the worker does; then support starts:
        │   queue insight_support_batch × ceil(open findings / support_batch_size)
        insight_support_batch × K
        │   s1 TOOL cards_input {stage: support, part: <batch>} → s2 AGENT finding_support (optional)
        │   → s3 TOOL insight_settle {stage: support, item: <batch>}
        │   (cards_submit applies each verdict; a missing verdict counts as partly, a no holds the finding, as the worker does)
        │   the last settle queues ↓
        insight_group   (1)
        │   s1 TOOL cards_input {stage: group} → s2 AGENT cards_group (optional)
        │   → s3 TOOL insight_stories_build {pass: group}       queues insight_consolidate × S1 (pass group)
        insight_consolidate × S1
        │   s1 TOOL cards_input {stage: consolidate, part: <story>} → s2 AGENT cards_consolidate (optional)
        │   → s3 TOOL insight_consolidate_check {story}          the move_carried guard: a member whose move the merged
        │                                                         text does not carry stays apart
        │   → s4 TOOL insight_settle {stage: consolidate_group, item: <story>}; the last queues ↓
        insight_repeats   (1)
        │   same shape as insight_group with stage repeats → insight_stories_build {pass: repeats}
        │   → insight_consolidate × S2 (pass repeats); the last settle of consolidate_repeats queues ↓
        insight_prioritize   (1)
            s1 TOOL insight_tier0                 the exact T6 checks again; a failure is held with its reason
            s2 TOOL cards_input {stage: prioritize} → s3 AGENT cards_prioritize (optional)
            → s4 TOOL insight_order               applies the order and routes; a finding the model left out is send,
                                                  as the worker does; writes review_bundle.json
            → s5 TOOL insight_audit_queue         sets the run status to ready, then queues insight_audit_finding for each
                                                  route=send finding, or insight_review if there is none
then, unchanged: insight_audit_finding × send → insight_review → human review → insight_write_message × approved → insight_send
```

**Size.** For 30 cards, 5 gap cards, 2 fill cards, 24 open findings, 8 stories after group and 6 after repeats, one user's run is 1 + 30 + 1 + 5 + 2 + 4 + 1 + 8 + 1 + 6 + 1 = **60 requests**, then the audits and writes as today.

**Step inputs.** Each fan-out request carries its item in `inputs`, and the plan passes it to the tools with step params, as `insight_audit_finding` does with `finding_id`:

| Intent | `inputs` | Step params |
|---|---|---|
| `insight_card` | `context_id`, `card_id`, `round` | `body.part: "{inputs.card_id}"`, `body.item: "{inputs.card_id}"` |
| `insight_support_batch` | `context_id`, `batch` | `body.part` / `body.item: "{inputs.batch}"` |
| `insight_consolidate` | `context_id`, `story`, `pass` | `body.part` / `body.story` / `body.item: "{inputs.story}"`, `body.stage: "consolidate_{inputs.pass}"` on the settle |
| the others | `context_id` | `body.context_id` only |

**Run status.** `service/active.py` holds one status per user. `review_when_audited` queues the review only when the status is `ready`.
- The first step of `insight_cards_run` (`insight_dossier_build`) sets `investigating`. It refuses with `already_investigating` when the user's run is busy, as `insight_investigate_start` does.
- `insight_audit_queue` sets `ready` before it queues the audits, as `agent_worker.run_investigate` does.

**Card window.** `card_window` (new asset key, default 8, the worker's `parallel`) caps how many card requests are open at once. Without it, a run with many cards (the asset allows `max_cards` 150) would send them all to Vertex at the same moment.

**Stalls.** A request that dies (timeout, crash) never settles. So every tool that fans out also puts one Cloud Task on the existing `tasks_queue`, delayed by `stage_deadline_seconds`, that calls the worker's `POST /v1/insight-worker/advance` (section 5.3).
- **This needs a new `worker_tasks.enqueue_advance(cfg, body, delay_seconds)`.** `enqueue_investigate` names its task after the context id only and has no delay, so a second task for the same context would be dropped as `AlreadyExists`.
- The new task is named `<context>-advance-<stage>-<round>` and sets `schedule_time`. If the stage is still open when the task fires:
1. every item with no settle gets a `didnt_finish` row, reason `<stage> did not finish`;
2. the next stage is queued.

The user lock (`core/lock.py` `open_lock`) and the request ids make settle and advance safe to run in either order.

## 4. Conventions for every tool

These are the rules of the existing tools (`tools/base.py`, `core/errors.py`, `service/routes.py`, `api_spec.py`). The new tools follow them.

- **Registration.** Each tool is registered with `reg.tool(name, description, schema(props, required), roles=…, llm=…)(handler)`. It has a row in `service/routes.py` with path `/v1/insight/<path>`, its operationId, group, `side_effect`, `cacheable`, `timeout_ms` and `plan_only`. Its model-facing description goes in `assets/tool_descriptions_v1.json`, ending with `In: … Out: … Errors: …`, the same as `t3_calc`.
- **Body.** The body is the tool's input plus the optional `context_id` and `_step`. It never carries a user id: the user is the `gs-user-id` header.
- **Errors.** A tool never raises. A problem comes back as **200 `{error, reason}`**, where `error` is a short snake_case code and `reason` says what to change and how to call again. Storage faults are 503, as today.
- **Ids in results** go under the keys in `ID_KEYS` (`id`, `ids`, `finding_id`, …) so the trace records them.
- **Plan only** tools have `llm=False` and `plan_only=True`. No agent is given them, and the seed checks that.
- **Text from a profile** is masked the same way `t2_*` results are masked today.

## 5. Tool specs

### 5.1 Tools the agents call

#### `dossier_facts`
Route `/v1/insight/dossier/facts` · operationId `dossierFacts` · group `profile` · side effect no · cacheable yes · timeout 5 s · roles `card`, `cards_stage`, `auditor`

```json
{"type": "object",
 "properties": {
   "ids":    {"type": "array", "items": {"type": "string"}, "description": "fact ids f####, d###, r_* or w### to read; at most 40"},
   "search": {"type": "string", "description": "words to find in item, field, value or note; used when ids is absent"},
   "limit":  {"type": "integer", "description": "search hits to return, 1-30, default 20"}},
 "required": []}
```
**Out:** `{facts: [{id, section, item, field, value, number, as_of, note, ref}], missing: [id]}`. `missing` lists ids that do not exist, so the model sees at once which ids it got wrong.
**Errors:**
- `no_dossier`: the run has no dossier; the profile page is missing.
- `bad_args`: neither `ids` nor `search` was given.
- `too_many_ids`: more than 40 ids.

**Description:** "Read profile facts by id or search them. Every line of the profile is a fact f####; d### are derived numbers computed by code (with formula and inputs), r_* public typical values (illustrative), w### public values found on the web. Cite only ids this tool returns. In: ids (list) or search (words), optional limit. Out: {facts[], missing[]}. Errors: no_dossier, bad_args, too_many_ids."

#### `dossier_timeline`
Route `/v1/insight/dossier/timeline` · operationId `dossierTimeline` · group `profile` · side effect no · cacheable yes · timeout 5 s · roles `card`, `auditor`

```json
{"type": "object",
 "properties": {"item": {"type": "string", "description": "account or item name, or its last 4 digits"}},
 "required": ["item"]}
```
**Out:** `{item, matched: [item names], facts: [fact lines, oldest first], latest: {field: fact id}}`. `latest` names the newest fact for each field, which is the value to quote as current.
**Errors:**
- `no_dossier`.
- `not_found`: no item matches. The reason lists up to 5 near names.
- `ambiguous`: more than 3 items match. The reason lists them; call again with one name.

**Description:** "Every fact of one account or item, oldest first, and which fact is the latest for each field. Use it before quoting a balance, EMI, status or overdue as current. In: item. Out: {item, matched[], facts[], latest{}}. Errors: no_dossier, not_found, ambiguous."

#### `dossier_ledger`
Route `/v1/insight/dossier/ledger` · operationId `dossierLedger` · group `profile` · side effect no · cacheable yes · timeout 5 s · roles `card`

```json
{"type": "object",
 "properties": {
   "search": {"type": "string", "description": "words: a payee, a category, a month (YYYY-MM)"},
   "section": {"type": "string", "enum": ["ledger", "cash_flow", "spending", "obligations", "income", "balances"], "description": "optional: one part only"}},
 "required": ["search"]}
```
**Out:** `{facts: [fact lines], truncated: bool}`. At most 30 rows; `truncated` is true when there were more.
**Errors:** `no_dossier`, `no_ledger` (the profile has none of these sections).
**Description:** "Rows from the ledger, cash flow, spending, obligations, income and balance sections that match the words, at most 30. In: search, optional section. Out: {facts[], truncated}. Errors: no_dossier, no_ledger."

#### `dossier_calc`
Route `/v1/insight/dossier/calc` · operationId `dossierCalc` · group `calc` · side effect no · cacheable yes · timeout 5 s · roles `card`, `auditor`

```json
{"type": "object",
 "properties": {
   "formula": {"type": "string", "description": "arithmetic over ids, e.g. emi(f0123, d004, f0125) - f0130; functions: emi, interest_total, min, max, abs, round"},
   "period":  {"type": "string", "enum": ["per_month", "per_year", "one_time"], "description": "what the result is, when it is money"}},
 "required": ["formula"]}
```
**Out:** `{value, formula, inputs: [{id, value, label, as_of}], period, warnings: []}`. Warnings use the base checks of T6 (section 11): the input is a balance or total, a newer value exists, a rate is applied to a running total, or a monthly figure is multiplied to a year. A warning does not block the result, but T6 rejects a finding that carries the same problem.
**Errors:**
- `unknown_id`: the reason names the id.
- `bare_constant`: a number not taken from an id. The only numbers allowed without an id are 12 and 100, and only with `period` set.
- `bad_function`: a function outside the list.
- `parse_error`.
- `no_value`: an id has no number.

**Description:** "Compute a number from fact ids; you never do arithmetic yourself. Allowed functions: emi, interest_total, min, max, abs, round. No bare numbers except 12 and 100 with period set. In: formula, optional period. Out: {value, formula, inputs[], period, warnings[]}. Cite the formula as the finding's money_formula. Errors: unknown_id, bare_constant, bad_function, parse_error, no_value."

#### `dossier_reference`
Route `/v1/insight/dossier/reference` · operationId `dossierReference` · group `reference` · side effect no · cacheable yes · timeout 5 s · roles `card`

```json
{"type": "object",
 "properties": {"id": {"type": "string", "description": "one r_* id; absent: the list"},
                "topic": {"type": "string", "description": "optional filter for the list, e.g. home_loan, card, insurance"}},
 "required": []}
```
**Out:** `{values: [{id, label, value, unit, source, as_of, illustrative: true}]}`.
**Errors:** `unknown_id`.
**Description:** "Public typical values (rates, fees, premiums) with ids r_*. They are illustrative: a finding that uses one must say so (money_kind illustrative). For a provider's own current price use t4_lookup. In: optional id or topic. Out: {values[]}. Errors: unknown_id."

#### `cards_submit`
Route `/v1/insight/cards/submit` · operationId `cardsSubmit` · group `findings` · side effect **yes** · cacheable no · timeout 30 s · roles `card`, `cards_stage`, `finding_support`

```json
{"type": "object",
 "properties": {
   "stage":  {"type": "string", "enum": ["understand", "sweep", "explore", "specialist", "card", "gap", "support", "group", "repeats", "consolidate", "prioritize"]},
   "part":   {"type": "string", "description": "the part this step works on, from the loaded input (batch, lens, group, card or story id); empty for one-part stages"},
   "result": {"type": "object", "description": "the JSON object the stage's instructions ask for"}},
 "required": ["stage", "result"]}
```
**Out:** `{ok: true, stored: "cards/<stage>/<part>.json", candidates: n, drafts: [finding_id], missing: [ids]}`. `missing` is empty when every item given was answered. `drafts` lists the findings made from candidates (`candidate_to_finding`).
- At stage `card` with answer `no`, it writes a dismissed coverage row instead of a finding.
- At stage `support`, it writes each verdict onto its finding.

**Errors:**
- `bad_stage`.
- `part_mismatch`: the part is not the one loaded for this step.
- `bad_shape`: the reason names the first missing or wrong field and the expected type.
- `unknown_ids`: the result cites ids that do not exist; the reason lists them.
- `already_submitted`: a third submit, or a second one that is not limited to the missing ids. The same content again returns the first answer.

**Completeness: re-ask what was not answered, once.** A model can return fewer items than it was asked for. One stage run measured 14 of 47 catalogue patterns skipped, with no error. So `cards_submit` keeps what is valid and names what is missing:
- **Answered:** `cards_submit` stores the valid items and returns `{ok: true, missing: [ids], reason: "answer only these, in one more cards_submit"}`.
- **Second submit:** the agent answers only the missing items. `cards_submit` merges them into the first answer (same stage and part); it does not replace it. That second call is the one re-ask.
- **Still missing after that:** they are recorded as `didnt_finish` `<stage> did not answer <id>` and counted in the run report. No third ask.
- **Shape errors** (a wrong type, an unknown id) are still `bad_shape` / `unknown_ids`, and nothing is stored for that call.

What must be answered:

| Stage | Every one of | Answer |
|---|---|---|
| sweep | the catalogue rows in the batch | `applies` (with a priced candidate per account it applies to), `does_not_apply` or `not_enough_data` |
| specialist | the hunches of the group, in `screen` | `applies`, `not_applicable` or `no_data` |
| gap | the v1 checker leads | each one in `v1_covered` (with the finding or `new`) or in `v1_not_used` (with why) |
| support | the findings in the batch | `yes`, `partly` or `no` |
| group, repeats | the open findings | in exactly one story |

**Policy.** The sweep, specialist and gap agents get maxToolCalls 3 (first submit, re-ask, one shape fix). The worker engine does the same re-ask: `Engine.sweep`, `Engine.specialists` and `Engine.gap` today log only what came back and never re-ask. PR B adds one call per batch or group listing only the missing ids, with the same rule after it.

**Shapes:** `investigator_cards_v1.json` → `shapes.<stage>`, taken from the `Return:` line of each prompt in `prompts/cards/`. The candidate shape comes from `common.md`. Support, group, repeats, consolidate and prioritize use finding ids, as `s_cards_package` does today; candidate ids (`c###`) appear only in breadth and card stages.

**Description:** "Hand in this step's answer: the one JSON object your instructions ask for, as result, with the stage and part from the loaded input. Code checks the shape and the ids and stores it; fix what the error names and call again. Call it once per step; do not answer in prose. In: stage, part, result. Out: {ok, stored, candidates, drafts[]}. Errors: bad_stage, part_mismatch, bad_shape, unknown_ids, already_submitted."

#### Existing tools the agents also get, with what changes

| Tool | Change |
|---|---|
| `t1_search`, `t1_get`, `t1_timeline`, `get_finding`, `list_findings`, `record_coverage` | none |
| `t4_lookup` | The query guard (`dossier/query_guard.py`: no names, plates, account numbers, PAN, phone, email or amounts of 4+ digits) runs on every call, not only from the engine. A refused query uses the existing code `{error: personal_data_in_question, reason}`; no new code. A value it keeps also gets a `w###` id, so `dossier_facts` and `dossier_calc` can use it |
| `t6_propose_finding` | With role `card`, T6 runs the full checks and stores the finding (section 6.1), and accepts the dossier ids (`f`, `d`, `r_`, `w`) |

### 5.2 Code steps (plan only)

Each row: `side_effect` yes and `cacheable` no unless the row says otherwise.

| Tool | Path · operationId · timeout | Input | Output | Errors |
|---|---|---|---|---|
| `insight_dossier_build` | `steps/dossier` · `insightDossierBuild` · 60 s | `{}` | `{facts, derived, accounts, leads, as_of, warnings[]}`, all counts; writes `dossier/*` and `checker_leads.json` | `no_profile_page` (the request fails; the run is closed with that reason) |
| `cards_input` | `cards/input` · `cardsInput` · 15 s · **side effect no** | `{stage, part}` | `{stage, part, text}`. `text` is what `_ask` in `s05_cards.py` sends as the user part for that stage and part, without the task body (on the platform the task body is in the agent's instructions): the dossier prefix where the engine passes `prefix`, then `# INPUT` and the input | `unknown_part` (lists the valid parts), `not_ready` (the stage before has not settled), `no_dossier` |
| `insight_cards_build` | `steps/cards-build` · `insightCardsBuild` · 60 s | `{round: "first", "gap" or "fill"}` | `{cards, merged, coverage_cards, lead_cards, section_cards, item_cards, over_cap, queued}`. A breadth candidate that becomes a card gets status `dropped` with the trail `deepened_into: <card id>`: it is replaced by its investigated version, not rejected, and the review bundle shows it that way. The plan calls it for first and gap; the last settle of round gap calls the same code for fill | `not_ready`, `already_built` (returns the first result again) |
| `insight_settle` | `steps/settle` · `insightSettle` · 15 s | `{stage, item}` | `{done, open, stage_complete: bool, queued: [{intent, item}]}`. An item whose agent submitted nothing is marked `failed` and gets a `didnt_finish` row | `unknown_item` |
| `insight_stories_build` | `steps/stories` · `insightStoriesBuild` · 30 s | `{pass: group or repeats}` | `{stories, singletons, queued}`. Every finding sits in exactly one story | `not_ready`, `bad_grouping` (an id in two stories, or missing; the reason lists them) |
| `insight_consolidate_check` | `steps/consolidate-check` · `insightConsolidateCheck` · 30 s | `{story}` | `{insights, kept_apart: [ids]}`. Applies the submitted consolidation with the `move_carried` guard, as `s_cards_package.consolidate` does | `not_ready` |
| `insight_tier0` | `steps/tier0` · `insightTier0` · 60 s | `{}` | `{checked, held: [{finding_id, reason}]}` | — |
| `insight_order` | `steps/order` · `insightOrder` · 30 s | `{}` | `{ordered, send, note}`; applies the prioritize submission as `s_cards_package.ordering` does and writes `review_bundle.json` | — |
| `insight_audit_queue` | `steps/audit-queue` · `insightAuditQueue` · 30 s | `{}` | `{send, note, queued: [finding_id], review_queued: bool}`; sets the run status to `ready` first | `not_ready` |

### 5.2a Descriptions to add to `assets/tool_descriptions_v1.json`

`platform_seed.tools()` reads one description for **every** tool in the published spec, plan-only steps included, and raises `SeedError` when one is missing. The OpenAPI spec and the local Gemini function declarations load the same file. Add the entries below under `tools`, keeping the file's style:
- when to call it;
- `In:` and `Out:`;
- what not to do;
- `Errors:`.

The agent tools' text here matches the **Description** lines in 5.1, so take it from this list.

```json
{
  "dossier_facts": "Read profile facts by id or search them. Every line of the profile is a fact f####; d### are derived numbers computed by code, each with its formula and input ids; r_* are public typical values (illustrative); w### are public values found by t4_lookup. Cite only ids this tool returns; check an id here before you cite it. Do not do arithmetic on what you read: use dossier_calc. In: ids (list, at most 40) or search (words), optional limit (1-30). Out: {facts[{id, section, item, field, value, number, as_of, note, ref}], missing[]}; missing lists ids that do not exist. Errors: {error: no_dossier|bad_args|too_many_ids, reason}.",
  "dossier_timeline": "Every fact of one account or item, oldest first, and which fact is the latest for each field. Call it before you quote a balance, EMI, limit, status or overdue as current, and quote the latest one with its date. In: required item (account or item name, or its last 4 digits). Out: {item, matched[], facts[], latest{field: fact id}}. Errors: {error: no_dossier|not_found|ambiguous, reason}; not_found and ambiguous list the names to try.",
  "dossier_ledger": "Rows from the ledger, cash flow, spending, obligations, income and balance sections that match the words, at most 30. Use it for payments, recurring charges and money in or out; use dossier_timeline for one account. In: required search (payee, category or month YYYY-MM), optional section (ledger|cash_flow|spending|obligations|income|balances). Out: {facts[], truncated}. Errors: {error: no_dossier|no_ledger, reason}.",
  "dossier_calc": "Compute a number from fact ids; never do arithmetic yourself. Functions: emi, interest_total, min, max, abs, round. No bare numbers except 12 and 100, and only with period set. A balance or total owed is not a saving; an EMI, a fee or one month's interest times 12 is not a yearly saving. In: required formula, optional period (per_month|per_year|one_time). Out: {value, formula, inputs[{id, value, label, as_of}], period, warnings[]}; use the formula as the finding's money_formula and fix what warnings name. Errors: {error: unknown_id|bare_constant|bad_function|parse_error|no_value, reason}.",
  "dossier_reference": "Public typical values (rates, fees, premiums) with ids r_*. They are illustrative: a finding that uses one sets money_kind illustrative and says so. For a provider's own current price use t4_lookup. In: optional id, or topic to filter the list. Out: {values[{id, label, value, unit, source, as_of, illustrative}]}. Errors: {error: unknown_id, reason}.",
  "cards_submit": "Hand in this step's answer: the one JSON object your instructions ask for, as result, with the stage and part shown in the loaded input. Code checks the shape and every cited id and stores it; fix what the error names and call again. If the answer lists missing ids, you skipped items you were given: call once more with only those items, and they are added to your first answer. Do not answer in prose. A card answered no records the reason as coverage, never as a finding. In: required stage (understand|sweep|explore|specialist|card|gap|support|group|repeats|consolidate|prioritize) and result; part from the loaded input. Out: {ok, stored, candidates, drafts[finding_id], missing[]}. Errors: {error: bad_stage|part_mismatch|bad_shape|unknown_ids|already_submitted, reason}.",
  "insight_dossier_build": "Plan-only, first step of a cards run on the platform: build the fact table, derived numbers, current state, dossier and v1 checker leads for this context. Agents do not call this. Do not run a card stage before it succeeds. In: none. Out: {facts, derived, accounts, leads, as_of, warnings[]} (counts). Errors: {error: no_profile_page, reason}; the run closes with that reason.",
  "cards_input": "Plan-only: the exact input text for one stage and part of the cards engine (dossier first, the stage's variable part last), for the AGENT step that follows. Agents do not call this. In: required stage, part (batch, lens, group, card or story id; empty for one-part stages). Out: {stage, part, text}. Errors: {error: unknown_part|not_ready|no_dossier, reason}; unknown_part lists the valid parts.",
  "insight_cards_build": "Plan-only, after the specialists (round first) or the gap step (round gap); the fill round (one card per area with signal and no coverage) is run by the settle that ends round gap: make every candidate a card, merge near-identical cards, add a card for each account no card names and for each uncovered checker lead, apply the card cap (the rest go to did-not-finish), then queue insight_card requests up to the card window and schedule the stage deadline. Agents do not call this. In: required round (first|gap|fill). Out: {cards, merged, coverage_cards, lead_cards, over_cap, queued}. Errors: {error: not_ready|already_built, reason}; already_built returns the first result.",
  "insight_settle": "Plan-only, last step of every fan-out request (card, support, consolidate_group, consolidate_repeats): mark the item done, or failed when its agent submitted nothing, then queue the next item in the window; the settle that completes the stage queues the next stage once. Agents do not call this. Do not leave it out after an optional agent step. In: required stage, item. Out: {done, open, stage_complete, queued[{intent, item}]}. Errors: {error: unknown_item, reason}.",
  "insight_stories_build": "Plan-only, after the group step or the repeats step: put every open finding in exactly one story and queue one insight_consolidate request per story for that pass. Agents do not call this. In: required pass (group|repeats). Out: {stories, singletons, queued}. Errors: {error: not_ready|bad_grouping, reason}; bad_grouping lists ids in two stories or in none.",
  "insight_consolidate_check": "Plan-only, after one story's consolidate: apply the submitted merge, keeping apart any member whose move the merged text does not carry. Agents do not call this. In: required story. Out: {insights, kept_apart[]}. Errors: {error: not_ready, reason}.",
  "insight_tier0": "Plan-only, first step of insight_prioritize, before the model orders anything: run the exact T6 checks again on every open finding; a finding that fails is held with the reason, never deleted. Agents do not call this. In: none. Out: {checked, held[{finding_id, reason}]}.",
  "insight_order": "Plan-only, after cards_prioritize: apply the submitted order and routes (send|note); a finding the model left out is routed send; write the review bundle. Agents do not call this. In: none. Out: {ordered, send, note}.",
  "insight_audit_queue": "Plan-only, last step of a cards run: set the run status to ready, then queue insight_audit_finding for every finding routed send, or insight_review when there is none; findings routed note keep their support verdict and stay visible in review. Agents do not call this. In: none. Out: {send, note, queued[finding_id], review_queued}. Errors: {error: not_ready, reason}."
}
```

**Existing entries to edit.** Change only these sentences, and keep the rest of each entry as it is.
- **`t4_lookup`:** after "Never put the user's data, account numbers, phones, emails or names in the question." add: "Name only a provider, product, plan or rule; no amounts of 4 or more digits. A value kept from a found lookup also gets a w### id that dossier_facts and dossier_calc accept."
- **`t6_propose_finding`:** add to the support-id list: "dossier ids f####, d###, r_*, w### (a d### carries its formula and inputs; an r_* value must be marked illustrative)." After "On a platform one-area run with no session, code runs the exact checks and may reject." add: "In a card step, code always runs the full checks and stores the finding; a rejection lists the problems to fix in the same step."
- **`get_finding`, `list_findings`, `record_coverage`:** no change.

The descriptions PR test is `platform_seed --dry-run` with every tool in the 0.6.0 spec resolving to a description; the seed's `SeedError` is the check.

### 5.3 Worker endpoint (not a platform tool)

`POST /v1/insight-worker/advance`, body `{context_id, user, stage}`, behind the same Cloud Tasks auth as `/investigate`.
- **Out:** `{stage, already_complete: bool, closed_items: [item], queued: [{intent}]}`.
- It is safe to call again: a complete stage returns `already_complete` and changes nothing.

### 5.4 Package

- Build `@arthvit/smart-human-client` **0.6.0** with `python -m smart_human.agent.api_spec --version 0.6.0 --out clients/js/openapi.json --js clients/js/spec.js`, then run `clients/js/check.mjs`.
- Every 0.5.0 tool keeps its name and contract; 0.6.0 adds 6 agent tools and 9 code steps.
- `api_spec.check` gains one rule: every `plan_only` route has `llm=False`.

## 6. Roles and agents

### 6.1 Roles (`assets/roles.toml`, `dispatch._role_from_step`)

| Role | `_step` values that map to it | Tools (allow-list) | T6 phase |
|---|---|---|---|
| `cards_stage` | `cards_understand`, `cards_sweep`, `cards_explore`, `cards_specialist`, `cards_gap`, `cards_group`, `cards_repeats`, `cards_consolidate`, `cards_prioritize` | `dossier_facts`, `cards_submit` | — (no T6) |
| `card` | `card_investigator` | `dossier_facts`, `dossier_timeline`, `dossier_ledger`, `dossier_calc`, `dossier_reference`, `t1_search`, `t1_get`, `t1_timeline`, `get_finding`, `list_findings`, `t4_lookup`, `t6_propose_finding`, `record_coverage`, `cards_submit` | `card`: full checks, stored |
| `finding_support` (exists) | `finding_support` | `cards_submit` | — |
| `auditor` (exists) | unchanged | **add** `dossier_facts`, `dossier_timeline`, `dossier_calc` | unchanged |

How the pieces connect:
- The T6 phase is set from the role in `dispatch.handle`, replacing `ctx.state["_session_phase"]` for these roles. Add `card` to `STORE_PHASES` and to the phases that run the full checks.
- The new stage agents get a one-call allow-list on purpose: `dossier_facts`, so they can check an id before citing it, plus `cards_submit`.
- **Why the auditor change matters:** in a stage cards run, the auditor called dossier ids that exist "not found", because no tool of its own could read them.

### 6.2 Agents (seed rows)

**Instructions.** Each agent's instructions are the prompt files the worker engine uses, passed through a platform adapter in `platform_seed.py`. The adapter does two things:
1. It replaces the `Return: {…}` / "Return one JSON object only" line with: "Submit that object as `result` through `cards_submit` with the stage and part from the loaded input. Do not answer in prose."
2. For `card_investigator`, it maps the engine's tool protocol (`"action": "tools"` / `"final"`, tool names `facts`, `timeline`, `ledger`, `calc`, `reference`, `web`, `findings`) onto the platform names (`dossier_facts`, …, `t4_lookup`, `list_findings`). It also says the final answer goes through `cards_submit {stage: card}`.

3. It ends every agent's instructions with: "After cards_submit answers ok, finish with the single word Submitted. Write no numbers, dates or advice in that final text." The platform runs its output checks (grounding, as-of, compliance; `src/services/response/checks.ts`) on an agent's final text. A final text that quotes figures can fail grounding and fail the step, even though the real output went through the tool.

Keep the adapter as text substitutions with a test. Then the worker prompt stays the only source, and the adapter fails loudly if a prompt line it rewrites has changed.

| Agent id | Prompt | Role | Thinking | Policy (maxTurns / maxToolCalls / stepTimeoutMs) |
|---|---|---|---|---|
| `cards_understand` | `cards/common` + `understand` | `cards_stage` | medium | 3 / 3 / 120 s |
| `cards_sweep` | common + `sweep` | `cards_stage` | medium | 4 / 3 / 150 s |
| `cards_explore` | common + `explore` | `cards_stage` | medium | 3 / 3 / 120 s |
| `cards_specialist` | common + `hunch_deep` | `cards_stage` | medium | 4 / 3 / 210 s |
| `card_investigator` | common + `investigate_card` (the area playbook comes in `cards_input`) | `card` | medium | `card_max_turns` + `card_uncertain_turns` / `card_tool_calls` / 240 s |
| `cards_gap` | common + `gap` | `cards_stage` | medium | 3 / 3 / 120 s |
| `finding_support` | `support` | `finding_support` | low | 3 / 2 / 120 s |
| `cards_group`, `cards_repeats` | `group`, `repeats` | `cards_stage` | medium | 3 / 3 / 120 s |
| `cards_consolidate` | `consolidate` | `cards_stage` | medium | 3 / 3 / 120 s |
| `cards_prioritize` | `prioritize` | `cards_stage` | medium | 3 / 3 / 180 s |
| `finding_auditor` (exists) | unchanged | `auditor` | unchanged | unchanged |

- **Token limits.** Set them explicitly; do not rely on platform defaults. Every input carries the dossier (about 50k tokens), and the platform counts every turn.

  | Step | tokenBudget | maxOutputTokens |
  |---|---|---|
  | one-call stage steps | 200,000 | 16,000 (sweep and specialists return large JSON) |
  | `card_investigator` | 700,000 | 8,000 |
  | `finding_support` | 100,000 | 8,000 |
  | `finding_auditor` | unchanged | unchanged |

  These are new asset keys (`platform_token_budget`, `platform_max_output_tokens`, by step kind).
- Every AGENT step sends `body._step` = its agent id.
- The limits in the policy column come from `assets/investigator_cards_v1.json` at seed time. Do not copy them into `platform_seed.py`.

## 7. Intents (seed rows)

`platform_seed.intents()` adds these intents, each laid out as in section 3:
- `insight_cards_run`
- `insight_card`
- `insight_cards_gap`
- `insight_support_batch`
- `insight_group`
- `insight_repeats`
- `insight_consolidate` (shared by both passes; `inputs.pass` says which)
- `insight_prioritize`

Rules:
- **The steps of `insight_cards_run` come from the assets at seed time:**
  - the sweep batches from `catalogue.json` and `sweep_batch_size`;
  - the lenses from `lenses.json`;
  - the specialist groups: today a fixed tuple `GROUPS` in `steps/s05_cards.py`, the same 10 names as the hunches' `library_group`. PR B moves it to `investigator_cards_v1.json` `specialist_groups`; the engine and the seed both read it there, and a test fails if a hunch has a `library_group` not in the list (a hunch with none goes to `synthesis`).

  Changing one of them means re-seeding, not a code change. The seed logs the step count.
- **The `cards_input` TOOL step in front of each AGENT step is not optional.** If it fails, the model is never called.
- **An AGENT step that comes before a settle is optional**, so the settle runs anyway and records the failure.
- **Intent timeouts** come from a new asset key `stage_deadline_seconds`, kept below the Cloud Task delay of `/advance`.
- **`insight_user_run` stays** for the `sessions` mode and the worker `cards` mode.
  - `trigger.py` picks `insight_cards_run` when `investigator_mode = "platform_cards"`.
  - `insight_investigate_start` refuses `platform_cards` with a reason, so the two cards paths cannot both run for one context.

- **Response templates.** The fan-out intents set `responseTemplateId: null`: they are async batch requests and nobody reads a reply. `insight_cards_run` gets a new template, `insight_cards_queued`, that reads `{s2.data.facts}` and the cards count from `insight_cards_build`. All of them keep `safeTemplateId: "insight_safe"`.
- **Client.** The client's tool list (`client()` in the seed) is built from the tool rows, so the new tools join it with no extra step. Check the seeded client in the dry-run output.

New keys in `investigator_cards_v1.json`: `card_window` (8), `stage_deadline_seconds` (900), `shapes` (section 5.1), `platform_token_budget`, `platform_max_output_tokens`, `specialist_groups` (moved from code), `breadth_extra` (section 11b, both off).

## 7a. What the seed writes, row by row (`platform_seed.py`)

The seed writes six kinds of rows, in this order: templates, tools, agents, intents, client, channel. Each is created with POST, or PUT when it exists. Below is what each new row must hold, in the field names the seed already uses.

**Tools** (`tools(spec)`): one row per operation in `clients/js/openapi.json`, with `description` from `tool_descriptions_v1.json`, and `timeoutMs`, `cacheable` and `sideEffect` from the route. `load_published_spec` refuses to run if any route is missing from that file, so build 0.6.0's `openapi.json` (5.4) **before** the seed. The plan-only tools are registered like the others. The check that keeps agents away from them is the role allow-list.

**Agents** (`agents()`): a row is `{agentId, instructions, modelId, toolIds, webSearch: false, thinking, maxOutputTokens}`.
- `instructions` = the prompt files after the adapter (6.2).
- `toolIds` = the role's tool list from `roles.toml` (6.1), so the agent and the service allow-list cannot differ.
- `maxOutputTokens` = the token-limit table (6.2).
- **Policy is not on the agent row.** `maxToolCalls`, `maxTurns`, `tokenBudget` and `stepTimeoutMs` go on each plan step as `policy`, as `insight_area_deep` does. The `tokenBudget` column of the table is a step policy value.
- A prompt that is a placeholder is skipped, with its intents (`plan()` already does this). The new agents use the same check.

**Intents** (`intents()`): each row is `{intentId, description, timeoutSeconds, planSteps, responseTemplateId, complianceTemplateId: null, safeTemplateId: "insight_safe"}`. A plan step is `{id, type, target, dependsOn, optional, params, policy?}`.
- Tool inputs go in `params` as `"body.<name>"`, for example `{"body.stage": "card", "body.part": "{inputs.card_id}"}`. `{inputs.x}` reads the request's `inputs`.
- An AGENT step sends `"body._step": "<agent id>"`. That is how the service finds the role (rule 6).
- **Example, `insight_card`:**
  - `s1` TOOL `cards_input`, `dependsOn: []`, `optional: false`, params `body.context_id`, `body.stage: "card"`, `body.part: "{inputs.card_id}"`.
  - `s2` AGENT `card_investigator`, `dependsOn: [s1]`, `optional: true`, with `policy` from the asset and `body._step: "card_investigator"`.
  - `s3` TOOL `insight_settle`, `dependsOn: [s1, s2]`, `optional: false`, params `body.stage: "card"`, `body.item: "{inputs.card_id}"`.
  - `timeoutSeconds` = `stage_deadline_seconds`.
- The other seven intents follow the layout in section 3 and the "Step inputs" table. The seed test checks that every `target` is a seeded tool or agent, and every `{inputs.x}` is one the intent's caller sends.
- `insight_cards_run` has its sweep, lens and specialist steps generated from the assets (section 7).

**Template** `insight_cards_queued` (type RESPONSE): `requires` lists the fields it reads, and `text` has English, Hindi and Hinglish, written with the `text(en, hi, hinglish)` helper as the five existing templates are.
- `requires`: `s2.data.facts`, `sN.data.cards`, where `sN` is the id of the `insight_cards_build` step.
- English: "Cards run for {context}: {facts} facts read, {cards} cards queued."
- The seed's existing check that every `requires` field is a step output applies.

**Client and channel** (`client()`): the tool list is every seeded tool id, so the 15 new tools join it. Nothing to add. Check in `--dry-run` that the client lists all 15.

**Order of work for the seed.** Spec (5.4) → descriptions (5.2a) → roles (6.1) → agents → intents. The seed refuses at the first one missing, with a `SeedError` that names it.

## 8. Build in PRs

Each PR leaves `sessions` and worker `cards` behaving as they do now. Open each PR, give the owner the link, and stop. Do not merge.

**PR A. Dossier tools, roles, the auditor fix (smart-human)**
- Build `tools/t7_dossier` with the five dossier tools (5.1). `Engine._tool` calls the registry, so the worker engine and the platform share one implementation.
- Add the roles of 6.1 and the role-to-phase mapping in `dispatch`.
- Run the query guard and `w###` ids inside `t4_lookup`.
- *Tests:*
  - each tool and each error code on invented fixture data;
  - the worker engine's card transcripts on TEST01 (mock) are unchanged;
  - a `_step` of `card_investigator` cannot call a tool outside its allow-list.

**PR B. Stage input and submit (smart-human)**
- Build `cards_input` and `cards_submit`, and add `shapes` to the asset.
- Refactor `Engine` (understand, sweep, explore, specialists, investigate_card, gap) and `s_cards_package` (coverage, support, group, repeats, consolidate, ordering). Each one builds its input through the `cards_input` builder and stores its output through the `cards_submit` logic.
- *Tests:*
  - on TEST01, for every stage and part, the agent instructions plus `cards_input.text` hold exactly what `_ask` sent before (system: common + task body; user: dossier prefix + input). Snapshot the engine's calls first, then compare;
  - `cards_submit` returns each error code;
  - a repeated submit with the same content returns the first answer;
  - re-ask: a mock sweep answer that skips 3 of 10 patterns gets them back in `missing`; the second submit merges; a pattern still missing becomes `didnt_finish`. The same for the hunch screen and the gap's v1 leads, in both the worker engine and `cards_submit`;
  - `specialist_groups` from the asset covers every hunch's `library_group`.

**PR C. Fan-out, settle, advance (smart-human)**
- Build the code steps of 5.2, the `/advance` endpoint and `worker_tasks.enqueue_advance`, with the lock, the request ids, the card window and the run status.
- *Tests:*
  - settles in any order queue the next stage exactly once;
  - the window never has more than `card_window` cards open;
  - `/advance` closes a stalled stage with `didnt_finish`, and a late settle after it changes nothing;
  - a second `insight_cards_run` for a busy user is refused; the review is queued only after `insight_audit_queue` sets `ready`;
  - the fill round runs only for areas with signal and no coverage, and an area still uncovered after it gets the worker's rows;
  - a user the privacy guard refuses gets `{error}` from `cards_input`.

**PR D. Seed, adapter, package, twin (smart-human)**
- In `platform_seed.py`, add the agents, intents and prompt adapter. Check that every 0.6.0 tool has its entry from 5.2a. Each of PRs A–C adds the entries for the tools it builds, because the local function declarations load the same file. Add `platform_cards` to `trigger.py` and `config/__init__.py`. Build client 0.6.0.
- In `platform_twin.py`, add a fake platform that runs each plan's steps in dependency order with the mock model and the real tools, and that follows queued requests.
- *Tests:*
  - `platform_seed --dry-run` lists every new row and its step count;
  - the adapter test fails if a rewritten prompt line has changed;
  - `api_spec` passes its checks;
  - on TEST01–05, the twin's findings equal the worker `cards` mode's on the same mock answers;
  - check how the platform handles a failed TOOL step (whether later steps are skipped) and record the result in the PR;
  - the guard test of section 11a passes, and fails on a planted user id.

**PR G. Generic fixes (smart-human)**
- Section 11, items 2, 2b, 3, 4 and 5. Item 1 is already in PR A.
- Every new check is general: it reads labels, periods, account keys and dates, never a lender name or an amount.
- *Tests:* each check has a pass and a fail case on invented data; a sessions-mode run on TEST01–05 reports, as counts in the PR, how many findings each new check now rejects.

**PR H (optional). Section and item sweeps (smart-human)**
- Section 11b. Code in `insight_cards_build` behind `breadth_extra` flags, off by default.
- *Tests:* with a flag on, a fixture section that no card cites gets one card, and an obligation that no card names gets one card; with both flags off, the output is unchanged.

**PR E. agent-platform: bump to 0.6.0**
- Change `package.json` and the lockfile, the same as the 0.5.0 bump (`50f6a8b`).
- *Tests:* the existing tool-package test loads every new operation.

**PR F (optional). agent-platform: temperature on agents**
- See section 10.

## 8a. Complete list of PRs and the rollout order

**PRs needed: six. Two more are optional (F, H).**

| # | Repo | PR | Depends on | Changes behaviour today? |
|---|---|---|---|---|
| A | smart-human | dossier tools, roles, role-to-phase, auditor gets dossier tools, query guard in `t4_lookup`, their descriptions | — | the auditor gets 3 more tools; nothing else |
| B | smart-human | `cards_input`, `cards_submit`, shapes; engine and packaging refactored onto them | A | no (snapshot test) |
| C | smart-human | code steps, `insight_settle`, `/advance`, `enqueue_advance`, run status, card window, fill round | B | no (new routes only) |
| D | smart-human | seed agents and intents, prompt adapter, `platform_cards` mode in config and `trigger.py`, twin, `clients/js` 0.6.0 build and README | C | no until seeded and switched |
| G | smart-human | generic fixes of section 11 (newer raw data, newest record wins, money-period check, account-attribution check, priority rule) | A | yes, in every mode: findings that broke these rules are now rejected. That is why it is its own PR |
| H (optional) | smart-human | `section_sweep` and `item_sweep` in `insight_cards_build`, off by default (section 11b) | C | no while the flags are off |
| E | agent-platform | `@arthvit/smart-human-client` 0.5.0 → 0.6.0 in `package.json` and the lockfile | D published | no |
| F | agent-platform | optional `temperature` on agents | E | no while unset |

**Rollout order on staging.** Each step needs the one before it.
1. **Merge A–D**, then deploy the smart-human tool service and the worker image. Both run `smart_human.api.serve`. Check that the new routes answer.
   - The tools must be live before any platform agent can call them.
   - The worker must serve `/advance` before any fan-out schedules it.
2. **Publish `@arthvit/smart-human-client` 0.6.0** (owner's yes).
3. **Merge E and deploy agent-platform.** The platform loads tool packages from its dependencies, and a new version needs a deploy. `TOOL_PACKAGE_SPECS` is refused in production builds (`tool-packages.ts`).
4. **Seed staging:** `python -m smart_human.agent.platform_seed --api <staging af-api> --model <[llm] model>`.
   - Run `--dry-run` first and check the counts: 15 new tools, 11 new agents, 8 new intents, 1 new template, the auditor's 3 added tools.
   - The seed checks that the model exists and refuses a production URL.
5. **Smoke test:** run `platform_cards` on one fixture user (TEST01).
   - Expected: every stage settles, no `didnt_finish` from a stall, the auditor queues for send findings, and the review closes.
   - Check one agent step in the platform's Temporal history: it ends with `Submitted.` and passes the output checks.
6. **Side-by-side** (section 12) on fixture and stage users. This needs the owner's yes for `allowed_users` and `allow_real_users`.
7. **Switch staging to `investigator_mode = "platform_cards"`** (owner's yes).

**Rollback.**
- Set `investigator_mode` back to `cards` or `sessions`. The old intents and the worker path are untouched, so nothing else needs to change.
- The new intents can stay seeded: nothing starts them unless the mode is `platform_cards`.
- A run that is half done stays in its context. Running `/advance` for each stage closes it with `didnt_finish` rows.

**Settings and permissions to check before step 1.** No new secret is needed.
- `tasks_queue`, `tasks_sa` and `worker_url` are set for the tool service as well as the worker. The fan-out tools run in the tool service and schedule `/advance`, the same as `insight_investigate_start` queues the worker today.
- `platform_api` is set for the tool service: the settle tools post `/v1/requests`, as `review_when_audited` does.

## 9. Changes from the worker engine

| | Worker `cards` | `platform_cards` | What to do |
|---|---|---|---|
| Context caches | two explicit Vertex caches | none; the platform builds its own requests | `cards_input` puts the dossier first and the variable part last, so the implicit prefix cache can reuse it within one agent. Measure the cached share. Cost is out of scope for now (owner, 24 Dec): record it, do not tune it |
| Cost report | the smart-human trace | the platform's task usage | `insight_close` reads model cost from the platform's usage when it is reachable; otherwise it writes `model_cost: on platform` |
| Temperature | 0.0–0.7 by step | the platform default | accept for the first run; PR F if the lenses come back too alike |
| Parallel cards | 8 | `card_window` | same default |
| Checker in the card loop | problems are fed back inside the loop | the same: `t6_propose_finding` returns `{error, reason}` and the agent calls again | none |
| Retries | resume from transcripts | each request is retried by the platform; side-effect tools use the idempotency key | none |

## 10. Optional agent-platform change: temperature

Add an optional `temperature` (0–1) to the agent row:
- the zod schema in `src/models/config.ts`;
- the database column;
- the mapper;
- the Vertex call.

Default unset, which is today's behaviour. Only do this if the side-by-side shows the lens steps losing variety, and only with the agent-platform owner's agreement.

## 11. Generic fixes to fold in (from reviewing a stage cards run)

1. **The auditor can read dossier ids.** PR A.
2. **Raw data newer than the profile is used.** The profile is built at one date; raw sources (bureau reports, lender letters, statements, notices) keep arriving after it.
   - `insight_dossier_build` asks T1 for items dated after the profile's as-of in those sources.
   - It adds them to the dossier as facts in a section "Newer than the profile", with ids of their own and their T1 item id in `ref`.
   - `insight_cards_build` adds one card for each account that appears only there, and one for each account whose newer record changes the balance, EMI, status, overdue or score.

   All of this keys on sources, dates and account keys only.
2b. **The newest dated record wins in the current-state block.** A bureau report newer than the profile's loan rows must update the balance, the EMI, the score and any newly opened accounts.
   - Where: `dossier/state.py`.
   - Test: two dated records for the same field.
3. **T6 money-period check.** Reject an EMI, a fee or one month's interest multiplied by 12 and called a yearly saving. Also reject a total over a window called a monthly figure. The check uses labels and periods only.
4. **T6 account-attribution check.** The account or person named in the claim must match the account on each cited fact.
5. **Priority sanity in `cards_prioritize`.** Do not rank prepaying cheaper debt above costlier debt, and do not rank prepaying at all when the buffer is below the asset's minimum months.

## 11b. Breadth and depth layers: what runs

**Breadth runs in four layers, plus coverage cards made by code:**
- **Catalogue sweep:** 47 patterns, batches of `sweep_batch_size` (10), each pattern answered, temperature 0 where the platform allows it (section 10). Re-ask once for missing patterns.
- **Lenses:** one open question per lens (8), no checklist and no count limit. They run in parallel with the sweep.
- **Hunch screen:** each of the 10 specialists answers every hunch of its group, 231 hunches in all. Re-ask once for missing hunches.
- **Gap round:** one pass over the profile and all titles, which must account for every v1 lead.
- **Coverage cards (code):**
  - every account no card names;
  - every area with signal and no coverage (the fill round);
  - every account that appears only in raw data newer than the profile (section 11, item 2).

**Depth** is unchanged from the worker:
- level 3 and 4 cards from the specialists;
- the card loop: kill condition first, its own money and protection questions answered with tools, and the aha;
- the area playbooks, the preloaded rows, and web prices as `w###`.

**Optional, off by default (v4.1 layers, not tested on v3.2d).** Both are code in `insight_cards_build`. They make cards and need no extra breadth call, so their cost is the extra card loops.
- **`section_sweep`:** every actionable profile section whose rows no card cites becomes a card.
- **`item_sweep`:** every obligation, income or protection item with an amount that no card names becomes a card.

They are asset flags (`breadth_extra: {section_sweep: false, item_sweep: false}`) and their own PR, H. Measure them in the side-by-side with the flags on and off, then decide.

**Not in this plan:** the `area_depth` pass, lead waves and one depth investigator per node (`dfs_node`, `dfs_batch`). v4.1 cost more and sent fewer messages.

## 11a. Staying general: guard and rules

Checked on 24 Dec:
- **This plan:** no user id, no lender or merchant name, no amount. The only numbers are limits and token budgets.
- **Ported prompts (`prompts/cards/**`):** no brand names, no amounts.
- **Assets:** brand names appear only in three ways, all general:
  - as one example in a list of several in hunch and catalogue questions ("Blinkit, Zepto, Instamart and similar");
  - as the source of a public reference rate;
  - in how-tos for public institutions. All four bureaus and three UPI apps are covered, not one user's.

Rules for every PR:
1. **No user-specific text** in prompts, assets, checks or tests: no user ids, account tails, amounts or merchant names taken from a run. A brand may appear only as one example in a list "and similar", as a reference source, or in a how-to that exists for its peers too.
2. **A fix comes from a class of error,** never from one user's finding. Each new check names the class (period, attribution, base, freshness) and is tested on invented data.
3. **Guard test (PR D):** `tests/agent/test_no_overfit.py` fails when any file under `prompts/` or `assets/` contains:
   - any user id listed in `config/*.toml` `allowed_users`, or any stage user id found in a run folder name;
   - a run's `context_id`;
   - a digit run of 10 or more that is not a date or version;
   - an account-tail pattern (`XX` or `..` followed by 4 digits).

   The guard has an allow-list for the reference and how-to files' URLs and phone numbers.
4. **Run reports** in PRs carry counts and ids only, never figures from a profile.

**Not for any PR:** the working tree's `config/staging.toml` holds real stage user ids in `allowed_users`. That is configuration, not a rule, but it must not go into a PR without the owner's yes.

## 12. How to judge it

Run the side-by-side on TEST01–05 plus 5 stage users: worker `cards` against `platform_cards`, same users. Report counts only:
- findings by state;
- send count;
- findings in one mode but not the other;
- requests, model calls and cached share per user;
- `didnt_finish` by stage;
- wall time;
- **coverage:**
  - catalogue rows answered out of 47, before and after the re-ask, and how many were re-asked;
  - hunches screened out of those served, before and after the re-ask;
  - lens candidates per lens;
  - breadth candidates `deepened_into` a card, out of all breadth candidates;
  - accounts with a card or a coverage row, out of all accounts in the current state;
  - areas with signal covered out of those with signal;
  - newer-than-profile accounts carded out of those found;
  - v1 leads covered out of leads.

**Pass when all three hold:**
- send counts within 10%;
- no stalled stage left unclosed;
- every finding in one of the four review states (ready, held, removed, did not finish);
- coverage at 100% for catalogue rows, hunches served, accounts and areas with signal, or each miss listed in `didnt_finish` with its reason.

## 13. Owner's decisions before staging

None of these is done by the build:
- merging each PR (the agent opens them and stops);
- deploying smart-human and agent-platform;
- switching staging to `investigator_mode = "platform_cards"`;
- stage users in `allowed_users`, and `allow_real_users`;
- publishing client 0.6.0;
- PR F.

**Note:** the working tree has uncommitted changes in `config/staging.toml`. They set `investigator_mode = "cards"` and `allow_real_users = true` and add stage users. They are not part of this plan, so check with the owner before committing them.

## 13a. Not in this plan

These are v3.2d steps the worker engine does not have today. Adding them here would break the twin test, which needs the worker and the platform to match. Each one is its own PR after the platform run matches the worker, ported from instinct-ai PR #5 into both paths at once:
- **Score** (`s13_scored`): confidence from verify status × support, plus agreement.
- **Repair** (`s11_repair`): one call per merged insight the checker rejects. Today, tier0 holds such a finding with its reason instead.
- **Savings total split**: fact vs estimate, yearly vs once, identical inputs counted once.
- **Known gaps of v3.2d that no code covers yet:**
  - two messages that contradict each other;
  - the same loan under two names;
  - cross-account finds: EMI timing, idle cash against costly debt, same-lender repricing.

  The re-ask (section 6.2 and 5.1) brings back the catalogue patterns for several of these (`same_lender_rate_gap`, `prepay_order_by_cost`, `freed_emi_redirect`), but nothing checks for them in code. A notice or charge on the wrong account is covered by the attribution check (section 11, item 4).

## 14. Review notes (24 Dec)

The first draft had these problems, and this version fixes them:

| Problem in the first draft | Fixed by |
|---|---|
| New agent steps had no role, so the service applied no tool allow-list | roles in 6.1 |
| T6 takes its phase from `_session_phase`, which no platform card step sets, so card findings would skip the full checks | role-to-phase mapping in 6.1 |
| The card prompt's own tool protocol and short tool names do not match platform tool calling | prompt adapter in 6.2 |
| All cards queued at once, up to `max_cards` 150 | `card_window` |
| `card_investigator` maxToolCalls was 24, against the asset's `card_tool_calls` 12 | taken from the asset |
| Model cost disappears from smart-human's run report | 9, cost report |

Second review, read as the implementing agent and checked against the code:

| Problem | Fixed by |
|---|---|
| Packaging order did not match the worker: it is support → group → consolidate → repeats → consolidate again → tier0 → prioritize | chain in section 3 (`insight_group`, `insight_repeats`, tier0 before prioritize) |
| Score and repair were treated as existing code; the worker has neither | moved to 13a |
| The coverage fill pass (worker s06) was missing | fill round in section 3 |
| Support verdicts were said to use `c###` ids; the worker uses finding ids | 5.1 shapes |
| Specialist groups were said to come from `areas_v1.json`; they come from the hunches' `library_group` | section 7 |
| Nothing set the run status, and the review is queued only when the status is `ready` | "Run status" in section 3 |
| A delayed Cloud Task named after the context id alone would be dropped as `AlreadyExists` | `enqueue_advance` in section 3 |
| The snapshot test did not say which half of the prompt it compares | PR B test |
| The fan-out requests' inputs were not specified | "Step inputs" in section 3 |
| Applying the prioritize order had no step that runs when the model fails | `insight_order` |

Still open, for PR D to find out:
- whether the platform skips later steps when a TOOL step fails;
- whether a platform AGENT step with no tool call ends cleanly (it should become a `failed` item at settle).
