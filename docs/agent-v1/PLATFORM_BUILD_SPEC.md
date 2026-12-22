# Insight agent on agent-platform: build spec

> **Status (21 Dec 2026):** B1–B6 are built in smart-human (`smart_human/agent/service`, `smart_human/api/agent.py`,
> `tools/insight.py`, `trigger.py`, `api_spec.py`, `clients/js/`). The code's route table
> (`smart_human/agent/service/routes.py`) is the source of truth for §3–§4. Publishing and deploying:
> `CURSOR_HANDOFF.md`.

Build spec for running the insight agent (`smart_human/agent`) on agent-platform. Each section is a work item you can
hand to an engineer or to Cursor. The order is in §10.

- **Background:** `PLATFORM_PLAN.md` (why the platform, gaps G1–G12).
- **This file:** the design decided after that plan: **one standalone task per user** (intent `insight_user_run`),
  plus a few small standalone intents.
- **Publishing:** how to publish the client package is in `PUBLISH_CLIENT.md`.

Constraints that stay in force:
- Made-up users only (TEST01) until approved.
- Masked data only in tool results.
- Nothing personal in git or logs.

---

## 1. Facts about agent-platform this spec relies on

Checked in the agent-platform code.

| # | Fact | Where | Consequence for us |
|---|---|---|---|
| F1 | A tool is one operation in a published `@arthvit/<svc>-client` package. The platform finds it by `operationId` in the package's bundled `apiSpec` | `src/services/tool-provider/resolve.ts` | every tool = one operationId in our OpenAPI spec |
| F2 | Packages are a **static list compiled into the platform**: a new package is a dependency plus a line in `src/clients/tool-packages.ts`, plus a deploy. `TOOL_PACKAGE_SPECS` (load a spec from a file) is refused when `NODE_ENV=production`, and staging runs with `NODE_ENV=production` | `src/clients/tool-packages.ts`, `deploy/agent-platform-activity-worker/staging/configmap.yaml` | **one small agent-platform PR is unavoidable** (§8) |
| F3 | Base URL per package from env `TOOL_BASE_URLS` (JSON, package → URL) | `src/config/env.ts`, activity-worker configmaps | add our URL in staging and prod |
| F4 | Non-legacy package: every path must start with `/{apiVersion}/` (we use `/v1/`); the user arrives only in the `gs-user-id` header | `resolveOperation` | all our paths are `/v1/insight/...`; never put `userId` / `user_id` in a body or query |
| F5 | The model's input for a tool is `{path?, query?, body?}`, built from the operation. A plan TOOL step fills them with dotted param names (`body.context_id`) | `toolInputSchema`, `src/services/plan-params.ts` | we use **POST + JSON body only**, no path or query params, so every tool input is `{body: {...}}` |
| F6 | Headers sent: `gs-user-id`, `idempotency-key` (side-effect tools only), `Content-Type`. **No auth header** | `src/services/tool-provider/client.ts` | the service must only be reachable from the platform (network-level), §2.4 |
| F7 | Status mapping: 4xx → AF-TOOL-003 "Tool refused with HTTP n" (the body is dropped for the model); 429 → AF-TOOL-002; 5xx/timeout → AF-TOOL-001 (retried, but **side-effect tools are not retried**); a 2xx body that fails the response schema → AF-TOOL-004 | `client.ts` | answer **200 with `{error, reason}`** for anything the model should read and fix; 5xx only for transient faults |
| F8 | Tool args and results are logged by the platform, successful calls included (`logToolCall`) | `client.ts` | results must be masked (they already are) |
| F9 | `timeoutMs` per tool is at most 60000 | openapi `Tool` | context build must happen before the task, not in a tool |
| F10 | AGENT step: 120 s per attempt, 3 attempts, resumes from its transcript; it sees its `params`, the request `inputs` and **the outputs of the steps in its `dependsOn`** | `src/workflows/options.ts`, `agent-step-run.ts`, `plan-params.ts` | keep each agent step small (about 2 minutes of work); outputs of earlier steps must be compact |
| F11 | Limits `AF_CONFIG_TASK_TOKEN_BUDGET` (60000), `AF_CONFIG_MAX_TOOL_CALLS_PER_STEP` (6), `AF_CONFIG_MAX_MODEL_TURNS_PER_STEP` (8), deployment-wide | `src/config/af-config.ts` | raise them (§8) |
| F12 | Template plans: many steps, `dependsOn` and `optional`; a failed optional step still "settles", so its dependents run; no replan; no loops | `progress-check.ts` | fixed plan, everything optional except context and close |
| F13 | Standalone: no clarifying questions, no approvals (a tool with `requiresApproval` fails the task, AF-PRM-001) | README | `requiresApproval: false` on every tool; human review happens between two requests |

---

## 2. smart-human: the HTTP service (`APP_SERVICE=agent`)

### 2.1 Shape

- **App:**
  - a new WSGI app `smart_human/api/agent.py`, in the same style as `api/profile.py` (no framework);
  - started by `serve.py` when `APP_SERVICE=agent` (replace today's "no HTTP service" exit);
  - gunicorn `-w 2 --threads 8 --timeout 90`.
- **Endpoints:**
  - `GET /healthz`;
  - every tool is `POST /v1/insight/<group>/<op>`, with a JSON body, answering `200 application/json`.
- **One dispatcher.** The route table maps a path to a registry tool name (§3). The handler:
  1. reads `gs-user-id`, and answers **400** if it is missing. A 400 is right here: it is a platform misconfiguration, not something the model can fix;
  2. checks the user against the privacy allowlist (§2.4); a user who isn't allowed gets
     `200 {"error":"user_not_allowed"}`;
  3. resolves the context (§2.2);
  4. for side-effect tools, looks up the `idempotency-key` (§2.3);
  5. calls `registry.call(ctx, name, body)` as code (no role check). This is the code path the local runs already use: the
     registry turns exceptions into `{error, reason}` and writes the trace event;
  6. saves the run state the call changed (§2.2) and answers 200 with the result.
- **Transient faults** (GCS, BigQuery, Firestore, Vertex): answer 503. The platform retries read tools; side-effect tools
  are never retried by the platform, so make them safe to call again (§2.3).
- **Roles.** The platform's agent `toolIds` decide which agent sees which tool, so this list is the role boundary. The
  service calls tools without a role check; `ToolSpec.roles` still drive the local CLI run. `verify_support` and
  `submit_support` stay internal: T6 check 5 calls them inside smart-human with its own Gemini call.

### 2.2 Context = a stored `Run`

The platform is stateless between calls. Our tools need a run (cut-off, T1 index, counters, findings). So:

- **Building the context** (W2-01 run prep + W2-02 area discovery):
  - it is done **before** the task, by the trigger (§7), never inside a platform tool (F9);
  - it is code that already exists: `orchestrator.run_user(..., only=[0, 1, 2])` builds a run under `[agent] runs`;
  - `context_id` = the `run_id`.
- **One active context per user** (A9): `<runs>/_active/<user>.json` → `{context_id, status: building|ready|closed,
  data_version}`.
- **Every tool body** takes an optional `context_id`. If it's left out, the user's active `ready` context is used. Agents
  never need to pass it; plan TOOL steps pass `{inputs.context_id}`.
- **Per process**, cache the loaded `Context` by `context_id`, with the T1 index built once (LRU, 4 entries).
- **Concurrency: required change.** Up to 6 investigator steps call tools in parallel, on different gunicorn
  workers/instances. Today's run files are append-only JSONL plus an in-memory counter, which is not safe there. Change
  to:
  - **findings:** one object per finding, `findings.jsonl.d/<finding_id>.json`. A changed finding (a verdict, Tier 0)
    replaces its object. `RunContext.rows()` reads the single file and the objects, so the CLI and the service see the
    same run;
  - **run-scoped IDs** (`find:`, `calc:`, `count:`, `q:`, `ref:`): the per-run counter is kept, but each process numbers
    under its own random tag (`find:<run>/<tag>-<n>`), so two processes never hand out one ID. A content hash was
    considered and dropped: T6 keeps several findings with one key (dedupe merges them later), and a retried call is
    already answered by its idempotency key (§2.3);
  - **coverage:** `coverage.jsonl.d/<area>.json` (last write wins: one area belongs to one group);
  - **trace:** one object per event, `trace.jsonl.d/<time>-<rand>.json`. `Trace.read()` merges them;
  - **T1 index:** the SQLite file is copied into the runs store (`t1/t1_index.sqlite`) when the store is GCS; a process
    fetches it on first use. Each thread opens its own SQLite connection;
  - **`max_proposals`:** counted per process (a soft limit).

### 2.3 Idempotency (side-effect tools)

- **Store answers.** `<run>/idem/<sha256(idempotency-key)>.json` holds the first answer. The same key returns it
  unchanged.
- **Missing key.** A side-effect tool called without a key answers `200 {"error":"missing_idempotency_key"}`. The
  platform always sends one, so this only catches misuse.

### 2.4 Security and privacy

- **Network: open question.** The platform sends no credentials (F6) and `gs-user-id` is trusted as given. Anyone who can
  reach the service can read any user's masked data. Deploy it so that **only the platform's activity worker can reach
  it**: internal ingress, the same VPC or cluster, a NetworkPolicy. Do not expose it like `api/facts.py` (Cloud Run IAM
  needs a token the platform does not send).
  → Ask the platform team how the existing `goodscore-*` services are protected (Q1 in §11).
- **Made-up users only.** `[agent] allowed_users = ["TEST01"]` in `config/staging.toml`. Any other `gs-user-id` gets
  `user_not_allowed`.
- **Masking.** Every result goes through the masker (it already does in the registry path); the platform logs results
  (F8).
- **Data source for staging.** `[agent] source = "facts_v1:gs://<staging-bucket>/agent-test-users/{user}"`. Upload
  TEST01 there with `tests/agent/fixtures/make_test_user.py`.

### 2.5 Response schema

The platform validates every 2xx body against the operation's response schema (F7). Use one lenient schema for all
tools:

```yaml
InsightResult:
  type: object
  additionalProperties: true
  description: Tool result. On a problem the model can fix it holds error (a code) and reason (what to change).
  properties:
    error:  {type: string, description: Problem code; absent on success}
    reason: {type: string, description: What was wrong and how to call again}
```

### 2.6 The OpenAPI spec is generated, not hand-written

`python -m smart_human.agent.api_spec > clients/js/openapi.json` builds the spec from the tool registry:

- **Tools:** for every row of §3, path, `operationId`, `summary` = `ToolSpec.description`, and request body =
  `ToolSpec.params` plus an optional `context_id`;
- **Extra operations:** the code-step tools from §4;
- **Root:** `info.version` = the package version, `servers: []`, and **no `x-legacy-service`**.

So the description the model reads on the platform is the same text the local agent uses, and the spec can't drift from
the code. Add a test that generates it and checks:
- every tool in §3 has exactly one operation;
- the operationIds are unique;
- every path starts with `/v1/`;
- no `userId` / `user_id` field appears anywhere.

---

## 3. Tool mapping: registry tool → endpoint → platform tool

- `toolId` = the registry name, so the prompts do not change.
- Model input = `{body: <params>}`.
- Common settings: `requiresApproval false`, `approvalTemplateId null`, `description null` (the package text is used).

| toolId | operationId | POST path | Code it calls | sideEffect | cacheable | timeoutMs | Used by |
|---|---|---|---|---|---|---|---|
| `insight_context` | `insightContext` | `/v1/insight/context/get` | read the stored run: cut-off, send date, missing and stale sources, current-state lines (short), area-map summary by group (area, status, item count) | no | no | 10000 | TOOL s1 |
| `insight_load_profile` | `insightLoadProfile` | `/v1/insight/profile/load` | **profile loader**: the latest profile of the context (contract, built_at, window, freshness) + `t2.outline` | no | yes | 15000 | TOOL s2; `profile_explainer` |
| `insight_area_brief` | `insightAreaBrief` | `/v1/insight/areas/brief` | body `{group}` or `{area}`: for each area, the AreaMap entry, 3 samples read in full (masked), search words, the matching profile facts, coverage so far, open findings | no | no (coverage changes) | 15000 | first call of each `area_investigator` |
| `t1_facets` | `t1Facets` | `/v1/insight/raw/facets` | `t1_raw.facets` | no | yes | 10000 | investigator, auditor |
| `t1_search` | `t1Search` | `/v1/insight/raw/search` | `t1_raw.search` | no | yes | 10000 | investigator, auditor |
| `t1_get` | `t1Get` | `/v1/insight/raw/get` | `t1_raw.get` | no | yes | 10000 | investigator, auditor |
| `t1_count` | `t1Count` | `/v1/insight/raw/count` | `t1_raw.count` (stores a count, ID is a content hash) | no | no | 10000 | investigator |
| `t1_timeline` | `t1Timeline` | `/v1/insight/raw/timeline` | `t1_raw.timeline` | no | yes | 10000 | investigator |
| `t2_outline` | `t2Outline` | `/v1/insight/profile/outline` | `t2_profile.outline` | no | yes | 10000 | all agents |
| `t2_section` | `t2Section` | `/v1/insight/profile/section` | `t2_profile.section` | no | yes | 10000 | all agents |
| `t2_fact` | `t2Fact` | `/v1/insight/profile/fact` | `t2_profile.fact` | no | yes | 10000 | all agents |
| `t2_changes` | `t2Changes` | `/v1/insight/profile/changes` | `t2_profile.changes` | no | yes | 10000 | investigator |
| `t2_memory` | `t2Memory` | `/v1/insight/profile/memory` | `t2_profile.memory` | no | yes | 10000 | all agents |
| `t2_current_state` | `t2CurrentState` | `/v1/insight/profile/current-state` | `t2_profile.current_state` | no | yes | 10000 | all agents |
| `t3_calc` | `t3Calc` | `/v1/insight/calc/run` | `t3_calc.calc` (stores; ID by hash) | no | no | 10000 | investigator |
| `t3_calc_list` | `t3CalcList` | `/v1/insight/calc/list` | `t3_calc.calc_list` | no | yes | 5000 | investigator |
| `t3_get` | `t3Get` | `/v1/insight/calc/get` | `t3_calc.get` | no | yes | 5000 | all agents |
| `t4_lookup` | `t4Lookup` | `/v1/insight/reference/lookup` | `t4_reference.lookup` (web search + page fetch, shared cache) | **yes** (spends money) | no | 60000 | investigator |
| `t4_get_ref` | `t4GetRef` | `/v1/insight/reference/get` | `t4_reference.get_ref` | no | yes | 5000 | all agents |
| `t5_find` | `t5Find` | `/v1/insight/howto/find` | `t5_howto.find` | no | yes | 5000 | investigator |
| `t5_get` | `t5Get` | `/v1/insight/howto/get` | `t5_howto.get` | no | yes | 5000 | all agents |
| `t5_propose` | `t5Propose` | `/v1/insight/howto/propose` | `t5_howto.propose` | **yes** | no | 10000 | investigator |
| `t6_propose_finding` | `t6ProposeFinding` | `/v1/insight/findings/propose` | `t6_propose.propose` (checks 1–9; check 5 calls `verify_support` inside smart-human) | **yes** | no | 30000 | investigator, coverage_fill |
| `record_coverage` | `recordCoverage` | `/v1/insight/coverage/record` | `runtime.record_coverage` | **yes** | no | 5000 | investigator, coverage_fill |
| `get_finding` | `getFinding` | `/v1/insight/findings/get` | `runtime.get_finding` | no | no (verdicts change it) | 5000 | auditor, writer |
| `list_findings` | `listFindings` | `/v1/insight/findings/list` | **new**: the context's findings, `{status?}` filter, short form (id, area, title, depth, status) | no | no | 5000 | auditor |
| `submit_verdict` | `submitVerdict` | `/v1/insight/findings/verdict` | `runtime.submit_verdict` | **yes** | no | 5000 | auditor |
| `submit_message` | `submitMessage` | `/v1/insight/messages/submit` | `runtime.submit_message` | **yes** | no | 5000 | writer |

Not platform tools: `submit_support` and `verify_support` (internal to check 5).

**Raw data and the profile are both covered.** T1 (`t1_*`) reads every raw source: SMS, email, document pages, bureau
and app records. The profile has a loader (`insight_load_profile`) plus the T2 reads.

**Small code changes in the tools.**
- **`t3_calc`:** `inputs` stays a JSON **string**, so the handlers do not change.
- **`t5_propose`:** `entry` stays a JSON string too.
- These two can become real objects later: OpenAPI and the platform accept nested objects.

---

## 4. Code-step tools (new endpoints, for TOOL steps only)

These are the run's code steps, exposed so the plan can call them. No agent gets them in its `toolIds`.

| toolId | operationId | POST path | What (spec step) | sideEffect | timeoutMs |
|---|---|---|---|---|---|
| `insight_coverage` | `insightCoverage` | `/v1/insight/steps/coverage` | step 6: compare the area map with `coverage/`; return `{missing: [areas], weak: [areas with nothing_found but no query]}` (short) | yes (writes the report) | 30000 |
| `insight_dedupe_tier0` | `insightDedupeTier0` | `/v1/insight/steps/dedupe` | steps 7–8: merge duplicates by key, Tier 0 code checks again on every finding; return the count per status | yes | 60000 |
| `insight_safety_order` | `insightSafetyOrder` | `/v1/insight/steps/safety` | steps 10 and 12: safety and consistency rules, ordering, build the review bundle | yes | 60000 |
| `insight_close` | `insightClose` | `/v1/insight/steps/close` | step 15: the A8 check (every area has coverage or is on `didnt_finish`; every finding has a final status), costs, `ended_at`, the active context set to `closed`. Returns `{findings_ready, held, removed, didnt_finish, review_url}` | yes | 30000 |
| `insight_send` | `insightSend` | `/v1/insight/steps/send` | step 14 outbox, after human review: refuses while placeholders are in use (as today) | yes | 30000 |

Steps 6–14 are stubs in the code today (`steps/stubs.py`). The first versions of these endpoints may simply:
- call the stub;
- return `{status: "not_built"}`;
- still write what close needs.

That way the plan runs end to end now and each step fills in later.

---

## 5. Agents (`POST /v1/config/agents`)

- **Instructions:** come from `smart_human/agent/prompts/*.md`; while a prompt is a placeholder, use a short stand-in.
- **Model:** `gemini-…` (the whitelisted Vertex model on the platform).
- **webSearch:** `false` everywhere; T4 does the lookups.

| agentId | Instructions | toolIds | thinking | Notes |
|---|---|---|---|---|
| `area_investigator` | `prompts/investigator.md` + "You work only on the areas of the group in your params. Start with insight_area_brief for that group. End every area with record_coverage." | `insight_area_brief`, `t1_facets`, `t1_search`, `t1_get`, `t1_count`, `t1_timeline`, `t2_outline`, `t2_section`, `t2_fact`, `t2_changes`, `t2_memory`, `t2_current_state`, `t3_calc`, `t3_calc_list`, `t3_get`, `t4_lookup`, `t4_get_ref`, `t5_find`, `t5_get`, `t5_propose`, `t6_propose_finding`, `record_coverage` | low | one agent, six steps (one per group) |
| `coverage_fill` | the investigator prompt + "Only the areas listed as missing or weak." | same as `area_investigator` | low | one pass |
| `finding_auditor` | `prompts/auditor.md` + "Audit every finding from list_findings, one at a time; one submit_verdict each." | `list_findings`, `get_finding`, `t1_get`, `t2_fact`, `t2_current_state`, `t3_get`, `t4_get_ref`, `t5_get`, `submit_verdict` | medium | sees only s11's output, never the investigators' transcripts (A5) |
| `profile_explainer` | short: "explain what the profile says now, only from tool results" | `insight_load_profile`, `t2_section`, `t2_fact`, `t2_changes`, `t2_current_state` | none | standalone intent |
| `insight_writer` | `prompts/writer.md` | `get_finding`, `t2_memory`, `t2_current_state`, `t3_get`, `t4_get_ref`, `t5_get`, `submit_message` | low | after review |

**Area groups.** New asset `assets/area_groups_v1.json` (a placeholder, edit freely). An area not listed goes to `cross`:

| group | areas |
|---|---|
| `money_in` | income, business_income, employer_contributions, people_flows, rewards |
| `loans_credit` | costly_loan, gold_loan, credit_overdue, report_error, credit_cards, due_soon |
| `bills` | telecom, utilities, mandates_subscriptions, rentals, education |
| `banking` | bank_fees, bank_bounces, account_freeze, bank_limits, scams_fraud, trading_platforms |
| `govt_protect` | govt_tax, vehicle_legal, insurance, health, savings |
| `cross` | unusual_month, synthesis, praise, unmapped/unknown |

---

## 6. Intents (`POST /v1/config/intents`)

Every intent needs a `safeTemplateId`. Templates (`POST /v1/config/templates`):
- `insight_safe`: "The insight run could not finish; it is recorded for review."
- `insight_run_done`: filled from the close output, e.g. "{findings_ready} findings ready for review,
  {didnt_finish} areas did not finish".

### 6.1 `insight_user_run`: the whole run for one user (one task, one workflow)

`timeoutSeconds: 3600`. Inputs: `context_id` (set by the trigger).

```json
[
 {"id":"s1","type":"TOOL","target":"insight_context","dependsOn":[],"optional":false,
  "params":{"body.context_id":"{inputs.context_id}"}},
 {"id":"s2","type":"TOOL","target":"insight_load_profile","dependsOn":["s1"],"optional":true,
  "params":{"body.context_id":"{inputs.context_id}"}},

 {"id":"g1","type":"AGENT","target":"area_investigator","dependsOn":["s1","s2"],"optional":true,"params":{"group":"money_in"}},
 {"id":"g2","type":"AGENT","target":"area_investigator","dependsOn":["s1","s2"],"optional":true,"params":{"group":"loans_credit"}},
 {"id":"g3","type":"AGENT","target":"area_investigator","dependsOn":["s1","s2"],"optional":true,"params":{"group":"bills"}},
 {"id":"g4","type":"AGENT","target":"area_investigator","dependsOn":["s1","s2"],"optional":true,"params":{"group":"banking"}},
 {"id":"g5","type":"AGENT","target":"area_investigator","dependsOn":["s1","s2"],"optional":true,"params":{"group":"govt_protect"}},
 {"id":"g6","type":"AGENT","target":"area_investigator","dependsOn":["s1","s2"],"optional":true,"params":{"group":"cross"}},

 {"id":"s9","type":"TOOL","target":"insight_coverage","dependsOn":["g1","g2","g3","g4","g5","g6"],"optional":true,
  "params":{"body.context_id":"{inputs.context_id}"}},
 {"id":"s10","type":"AGENT","target":"coverage_fill","dependsOn":["s1","s9"],"optional":true,"params":{}},
 {"id":"s11","type":"TOOL","target":"insight_dedupe_tier0","dependsOn":["s10"],"optional":true,
  "params":{"body.context_id":"{inputs.context_id}"}},
 {"id":"s12","type":"AGENT","target":"finding_auditor","dependsOn":["s11"],"optional":true,"params":{}},
 {"id":"s13","type":"TOOL","target":"insight_safety_order","dependsOn":["s12"],"optional":true,
  "params":{"body.context_id":"{inputs.context_id}"}},
 {"id":"s14","type":"TOOL","target":"insight_close","dependsOn":["s1","s2","g1","g2","g3","g4","g5","g6","s9","s10","s11","s12","s13"],
  "optional":false,"params":{"body.context_id":"{inputs.context_id}"}}
]
```

`responseTemplateId: insight_run_done`, `complianceTemplateId: null`, `safeTemplateId: insight_safe`.

**Why it is shaped like this:**
- **Only s1 and s14 are required.** There is no replan (F12), so a failed group must not end the run. Its areas end up
  on `didnt_finish` at close (A8).
- **g1–g6 run in parallel.** Each is one agent step with its group's areas, sized to finish in about 2 minutes (F10).
  A group with no `has_signal` areas ends in one turn, after `record_coverage … skipped`.
- **s1's output is short**, because every agent step that depends on it sees it (F10).
- **The auditor depends only on s11.** It never sees the investigators' work (A5).

### 6.2 Small standalone intents

| intentId | Inputs | Plan | Use |
|---|---|---|---|
| `insight_profile_summary` | `context_id` | s1 `insight_context` → s2 `insight_load_profile` → s3 AGENT `profile_explainer` | "what does the profile say now" |
| `insight_area_deep` | `context_id`, `area` | s1 `insight_context` → s2 AGENT `area_investigator` (params `area`) → s3 TOOL `insight_coverage` | rerun one area, or try a new prompt on one area |
| `insight_audit_finding` | `context_id`, `finding_id` | s1 TOOL `get_finding` → s2 AGENT `finding_auditor` (params `finding_id`) | audit one finding again |
| `insight_send` | `context_id` | s1 AGENT `insight_writer` → s2 TOOL `insight_send` | after human review (step 11); blocked while placeholders are in use |

### 6.3 Client (`POST /v1/config/clients`)

- **id:** `smart-human-insights`, with one channel, `batch`.
- **Response topic:** a `responseTopic` for async answers. The Kafka response topic name is to be agreed with the
  platform team (Q3).
- **Adapter:** the client needs a code-registered adapter. Use `ServiceAdapter`, the same as `recommendation-platform`;
  this is part of the agent-platform PR (§8) if a new client id needs a line in `src/services/adapters/`. Check with the
  platform team (Q2). The alternative is to reuse an existing service client id.

---

## 7. Triggers

The platform has no trigger, schedule or cron concept. A run starts when a request arrives. The trigger lives in
smart-human.

New module `smart_human/agent/trigger.py`. Function `start(user, cfg) -> {context_id, request_id}`:
1. Take the per-user lock and check the allowlist.
2. Build the context: `run_user(..., only=[0, 1, 2])` (W2-01, W2-02). Mark `_active/<user>.json` `ready`.
3. If the user already has a `ready` context for the same data version, stop. Sending again would repeat the run (A9).
4. Send the platform request:
   ```json
   POST {AF_API_URL}/v1/requests        header gs-user-id: <user>
   {"clientId":"smart-human-insights","requestId":"<context_id>:run","clientChannel":"batch",
    "intentId":"insight_user_run","delivery":"async","inputs":{"context_id":"<context_id>"}}
   ```
   `requestId` is deterministic, so a retry of the trigger does not start a second task. Whether the platform
   de-duplicates a repeated requestId is still to be confirmed (Q4).
5. Record `request_id` in the run.

Callers of `start`:

| Trigger | How | When |
|---|---|---|
| Manual | `python -m smart_human.agent.trigger --user TEST01` | now, for testing |
| Profile built | at the end of `jobs/profile_job.build`, if the user is in `allowed_users`, enqueue `start` (Cloud Task to a new `POST /v1/insight/runs` on the agent service) | once testing passes |
| Daily | Cloud Scheduler → `POST /v1/insight/runs/due`: users whose data changed and whose last run is older than N days | later |
| After review | the review tool sends `insight_send` with `requestId <context_id>:send` | once step 11 exists |

The answer comes back on the response topic: a consumer in smart-human, or poll `GET /v1/tasks/{taskId}` at first.
Findings stay in smart-human (`<runs>/<context_id>/findings/`).

---

## 8. agent-platform: the change you need to ask for (one PR plus env)

Nothing in the platform's logic changes. All of this is registration (F2, F3, F11):

1. `package.json`: dependency `"@arthvit/smart-human-client": "0.1.0"`; then `pnpm install`.
2. `pnpm-workspace.yaml`: add `'@arthvit/smart-human-client@0.1.0'` under `minimumReleaseAgeExclude`. A freshly
   published version is otherwise held back.
3. `src/clients/tool-packages.ts`:
   - `import * as smartHuman from '@arthvit/smart-human-client';`
   - add `'@arthvit/smart-human-client': smartHuman as ToolPackageEntry,` to `TOOL_PACKAGES`.
4. `deploy/agent-platform-activity-worker/{staging,prod}/configmap.yaml`: add
   `"@arthvit/smart-human-client":"<agent service URL>"` to `TOOL_BASE_URLS`.
5. Limits: env on all three deployments (`agent-platform`, `agent-platform-api`, `agent-platform-activity-worker`), to
   be safe about where each is read. Starting values; measure on TEST01:
   - `AF_CONFIG_TASK_TOKEN_BUDGET=3000000`
   - `AF_CONFIG_MAX_TOOL_CALLS_PER_STEP=40`
   - `AF_CONFIG_MAX_MODEL_TURNS_PER_STEP=40`

   They are deployment-wide, so chat gets the same ceilings (Q5).
6. If needed: a `ServiceAdapter` line for client `smart-human-insights` (§6.3).

Every later release of the client is a version bump in steps 1–2, plus a platform deploy.

---

## 9. Configuration seed (done after the package is published)

`scripts/seed_platform.py` in smart-human:
- **What it writes:** the entities of §3–§6, through `GET/POST/PUT /v1/config/{entity}` in dependency order: tools →
  agents → templates → intents → client and channel.
- **Re-running:** it does `PUT` when an entity exists, so it is idempotent.
- **Safety flags:** `--dry-run` prints the bodies; `--api` is required; it refuses a prod URL unless `--prod` is
  passed.
- **Source:** reads the tool rows from the same table as the spec generator (§2.6), so a tool can't be registered with a
  different operationId.

**Smoke test:**
1. Seed staging.
2. `trigger --user TEST01`.
3. Watch the task in the dashboard (s1–s14).
4. Check `<runs>/<context_id>/findings/` and `close` output.

---

## 10. Build order

| # | Work | Who | Done when |
|---|---|---|---|
| B1 | Concurrency-safe run store (§2.2): findings/coverage/trace as one object each, hash finding IDs, `_active` pointer, idempotency store | Cursor | existing 75 tests pass; a new test with 6 threads proposing findings loses none |
| B2 | `api/agent.py` dispatcher + route table (§2.1, §3) + `serve.py` start + allowlist | Cursor | a test calls every route on TEST01 with the WSGI test client; a missing `gs-user-id` gives 400; an error gives 200 `{error}` |
| B3 | `insight_context`, `insight_load_profile`, `insight_area_brief`, `list_findings`, area groups asset | Cursor | tests on TEST01; `insight_context` output under 4 KB |
| B4 | Code-step endpoints §4 (stubs allowed) | Cursor | the plan's TOOL steps answer 200 on TEST01 |
| B5 | Spec generator §2.6 + spec test | Cursor | `openapi.json` generated; the test passes |
| B6 | Client package + publish (`PUBLISH_CLIENT.md`) | you | `@arthvit/smart-human-client@0.1.0` on GitHub Packages |
| B7 | Deploy the agent service in staging (internal only, §2.4); upload TEST01 | you | `GET /healthz` from inside the cluster |
| B8 | agent-platform PR §8 | you / platform team | deployed in staging |
| B9 | `scripts/seed_platform.py` + seed staging | me | `GET /v1/config/intents/insight_user_run` returns it |
| B10 | `trigger.py` + the TEST01 run through the platform | me | task completes; findings and close stored; dashboard shows s1–s14 |

B1–B5 are independent of the platform and can go to Cursor now.

---

## 11. Open questions for the platform team

| # | Question | Why |
|---|---|---|
| Q1 | How are tool services protected, given that the platform sends no auth header? | our service exposes masked user data keyed by a header (§2.4) |
| Q2 | Does a new client id need a code-registered adapter, or can `smart-human-insights` use `ServiceAdapter` from config alone? | §6.3 |
| Q3 | Which Kafka topic should we use as `responseTopic`, and who creates it? | async answers |
| Q4 | What happens on a repeated `requestId`: deduped, refused, or a second task? | trigger retries (§7) |
| Q5 | Can we get a separate deployment, or per-intent limits, instead of raising the limits for everyone? | the limits are deployment-wide (F11) |
| Q6 | How were the `goodscore-*-client` packages built: `gs publish-client` from a spec, or something else? | to publish ours the same way (`PUBLISH_CLIENT.md` §2) |
