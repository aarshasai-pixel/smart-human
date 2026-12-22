# Insight agent on agent-platform: integration plan

**Status:** proposal, 21 Dec 2026 · **Reads with:** `BUILD_PLAN.md`, `00_SYSTEM_v1.md`, agent-platform `README.md`
**Question it answers:** how do we generate insights from the profile and raw data by reusing agent-platform for
orchestration, with T1–T6 and the profile loader as platform tools and a few standalone intents?

> **Superseded in part (21 Dec 2026):** the run shape is now **one standalone task per user** (`insight_user_run`),
> not one task per area. See `PLATFORM_BUILD_SPEC.md` for the build spec and `PUBLISH_CLIENT.md` for the package.
> The gaps (§3) and the agents/tools rationale here still apply.

---

## 1. The decision in one paragraph

agent-platform runs the **LLM work and its orchestration**: request intake, intents with fixed plans, Temporal
(retries, deadlines, cancel), model calls on Vertex, the per-step limits, the number grounding check on every reply,
templates, delivery to clients (sync, async, Kafka), traces and metrics. smart-human keeps **the data and every
check that is code**: it serves T1–T6, the profile loader and run prep as one HTTP service (`APP_SERVICE=agent`),
published as `@arthvit/smart-human-client`, so each operation registers as a platform tool. The deep run's
150-call investigator does not fit one platform task (limits in §3), so the deep run becomes **one small standalone
task per area**. smart-human's orchestrator starts them and keeps the code steps around them (prep, coverage, dedupe,
Tier 0, close).

```
smart-human orchestrator (batch, per user)                 agent-platform
 ├─ 0–4  start, run prep, areas, person, checkers (code)
 ├─ 5    per has_signal area ── POST /v1/requests ───────►  intent insight_area_scan  (STANDALONE, async)
 │                                                           s1 TOOL insight_context
 │       ◄── Kafka response (summary) ───────────────────    s2 TOOL insight_area_brief
 │                                                           s3 AGENT area_investigator ── calls T1/T2/T3/T5/T6 ──┐
 ├─ 6–8  coverage, dedupe, Tier 0 (code)                                                                          │
 ├─ 9    per finding ─────────── POST /v1/requests ───────►  intent insight_audit_finding                         │
 ├─ 10–12 safety, review, ordering (code)                                                                         │
 ├─ 13   per finding to send ─── POST /v1/requests ───────►  intent insight_write_message ──► recommendation-platform / whatsapp
 └─ 15   close (A8)                                                                                               │
                         smart-human tool API (APP_SERVICE=agent) ◄────────────────────────────────────────────────┘
                         the same handlers as smart_human/agent/tools, user from gs-user-id
```

---

## 2. Who does what

| Concern | agent-platform | smart-human |
|---|---|---|
| Intake, routing, dedupe of requests | ✓ `POST /v1/requests`, `af.requests.*` topics | sends requests |
| Plans | ✓ intent `planSteps` (TEMPLATE); TOOL and AGENT steps, `{inputs.x}`, `{steps.s1.output.y}` | defines the intents (config API) |
| Model calls, tool loop, limits | ✓ AgentClient over Vertex; turn, tool-call and token limits; thinking per agent | prompts (agent `instructions`) |
| Durable execution | ✓ Temporal: retries, deadlines, cancel, history, payload offload to GCS | — |
| Reply number check | ✓ every number in a reply must be in tool data (H.1) | — |
| Delivery | ✓ sync / async (202) / client `responseTopic`; WhatsApp adapters | — |
| Raw data, profile, masking | — | ✓ adapter, T1 index, T2 reader, masker |
| Exact checks | — | ✓ T3 inputs, T6 checks 1–9, T4 page fetch and numbers |
| Run state (findings, coverage, calcs, refs) | — | ✓ run store (GCS) |
| Code steps (prep, areas, coverage, dedupe, Tier 0, close) | — | ✓ `smart_human/agent/steps` |

The platform's grounding check and T6 do different jobs, and we keep both. T6 checks each claim against **its own
cited** sources before the finding exists. The platform checks the final text against **all** tool data of the
step.

---

## 3. Where the platform does not fit as it is, and what we do

Checked in agent-platform code (`src/config/af-config.ts`, `src/services/agent-tools.ts`,
`src/services/tool-provider/client.ts`, `src/models/config.ts`).

| # | Platform fact | Effect on us | What we do |
|---|---|---|---|
| G1 | `task_token_budget` 60,000 · `max_tool_calls_per_step` 6 · `max_model_turns_per_step` 8, deployment-wide (`AF_CONFIG_*`) | the deep investigator (150 calls, 2M tokens) cannot run as one task | split by area (§6.1); make each area task cheap with macro tools (`insight_area_brief`); **ask the platform team for per-agent / per-intent limits** (§8 Q1). Until then 6 calls per step is the design limit |
| G2 | a tool is an operation in a published `@arthvit/<svc>-client` package, called over HTTP with `gs-user-id` | our tools are Python functions | an HTTP layer over the same registry (§4.1) plus an OpenAPI spec, published as `@arthvit/smart-human-client` |
| G3 | a 4xx answer reaches the model only as `Tool refused with HTTP 422`; **the body is dropped** | T6 rejections and T3 refusals would lose their "what to fix" text | tools answer **200** with `{error, reason}` or `{status: rejected, problems}`, as they do today; 4xx only for real contract errors |
| G4 | an AGENT step ends in a **text draft**, with no structured output | the investigator's findings cannot be "the answer" | findings go in through `t6_propose_finding` (a side-effect tool); the draft is a short summary for the caller. The auditor and writer use `submit_verdict` / `submit_message` the same way |
| G5 | tool calls are stateless; only `gs-user-id` comes along | T1–T6 need a run (cut-off, index, counters) | `insight_context` creates or reuses a **context** (= our `Run`) per user and data version; the other tools take `contextId` (optional: default is the user's latest ready context) |
| G6 | the tool service runs on many Cloud Run instances | the T1 SQLite index is a local file; `ctx.counter` is in memory | the index is **rebuilt on demand** on any instance (deterministic, P12: same data and cut-off give the same IDs) and cached in GCS. Run-scoped IDs become **content hashes** (`calc:<ctx>/<sha8 of calculator+inputs>`), with no counter to share |
| G7 | side-effect tools get an `idempotency-key` and are not retried in a run | a retried T6 could store a finding twice | `t6_propose_finding`, `record_coverage`, `t5_propose` store under the idempotency key; a repeat returns the first answer |
| G8 | STANDALONE: no `ask_clarifying_question`, no approvals (`AF-PRM-001`) | none of our tools needs approval | every insight tool has `requiresApproval: false` |
| G9 | no replan (HIP D65): a failed required step fails the task | a failed context build fails the area task | `insight_context` is required; `insight_area_brief` optional; the orchestrator puts failed areas on `didnt_finish` (A8) |
| G10 | agent `webSearch` gives grounding links but no page text | weaker than T4 (page fetch, numbers on the page, source type) | keep **T4 as a tool** in smart-human; leave `webSearch` off on insight agents |
| G11 | `TOOL_TIMEOUT_MAX_MS` 60 s | context build on a big user (12k SMS) may take longer | `insight_context` answers `{status: building}` at once and builds in the background; s1 polls (or the orchestrator builds before it sends requests) |
| G12 | a response over 128 KB is moved to GCS | — | T1/T2 already page (≤200 items, 12,000-character sections) |

---

## 4. Tools on the platform

### 4.1 The smart-human tool API

- `APP_SERVICE=agent` serves `/v1/insight/*` (today `serve.py` exits for `agent`; this replaces that).
- One generic handler: path → tool name → `ToolRegistry.call(ctx, name, args)`. **No second implementation.**
  The user always comes from `gs-user-id`, never from the body (T1 rule: user and cut-off come from the run).
- Role checks move to the platform: an agent's `toolIds` decide what it may call. The registry's role lists stay as
  the source for that config (§5 is generated from `assets/roles.toml`).
- Privacy guard on the server: while "made-up data only" holds, `insight_context` refuses users that are not
  fixtures unless `[agent] allow_real_users` is on. Results are masked as today.
- OpenAPI spec `api/insight.yaml` → client package `@arthvit/smart-human-client` (operationIds below).
  **Open:** how a Python repo publishes that package (§8 Q2).

### 4.2 Tool list

| toolId | Operation | What | sideEffect | cacheable | timeoutMs |
|---|---|---|---|---|---|
| `insight_context` | `POST /v1/insight/context` | run prep (W2-01) + area discovery (W2-02) + person for the user; reuses a ready context for the same data version. Returns `contextId`, cut-off, send date, missing sources, current state, area-map summary | yes (creates a run) | no | 60000 |
| `insight_load_profile` | `GET /v1/insight/profile` | **the profile loader**: loads the user's latest stored profile (contract, built_at, window, freshness), records it in the context, returns the T2 outline | no | yes | 15000 |
| `insight_area_brief` | `GET /v1/insight/areas/{area}` | one area in one call: AreaMap entry, samples read in full (masked), search words, profile facts, open findings, checker findings | no | yes | 15000 |
| `t1_facets` `t1_search` `t1_get` `t1_count` `t1_timeline` | `POST /v1/insight/raw/{op}` | T1 | no (`t1_count` stores a count: idempotent by hash) | yes | 10000 |
| `t2_section` `t2_fact` `t2_changes` `t2_memory` `t2_current_state` | `POST /v1/insight/profile/{op}` | T2 reads (outline comes with the loader) | no | yes | 10000 |
| `t3_calc` `t3_calc_list` `t3_get` | `POST /v1/insight/calc` … | T3 | `t3_calc` stores (idempotent by hash) | `t3_get` yes | 10000 |
| `t4_lookup` `t4_get_ref` | `POST /v1/insight/reference` … | T4 with page fetch; shared cache | lookup: yes (spends money, writes the cache) | get: yes | 60000 |
| `t5_find` `t5_get` `t5_propose` | `POST /v1/insight/howto/{op}` | T5 | propose: yes | find/get: yes | 5000 |
| `t6_propose_finding` | `POST /v1/insight/findings` | T6 | yes | no | 20000 (check 5 calls the support check) |
| `record_coverage` `get_finding` | `POST /v1/insight/coverage`, `GET /v1/insight/findings/{id}` | runtime | coverage: yes | get: yes | 5000 |
| `submit_verdict` `submit_message` | `POST /v1/insight/findings/{id}/verdict` … | auditor / writer answers, stored | yes | no | 5000 |

Function schemas: the platform shows the model the OpenAPI operation's schema. Nested objects are fine there, so T3
`inputs` and T5 `entry` can become real objects in the spec (they are JSON strings today only because of our own
Gemini declarations).

---

## 5. Agents

`instructions` = our `prompts/<role>.md` (placeholders until written); model `gemini-3.x` on `vertex`; `webSearch: false`.

| agentId | From role | toolIds | thinking |
|---|---|---|---|
| `area_investigator` | investigator (one area) | t1_*, t2_section, t2_fact, t2_current_state, t3_calc, t3_get, t4_lookup, t4_get_ref, t5_find, t5_get, t6_propose_finding, record_coverage | medium |
| `profile_explainer` | new | t2_section, t2_fact, t2_changes, t2_current_state, t1_count, t3_calc | low |
| `dues_explainer` | new | t1_get, t2_current_state, t3_get, t5_find | low |
| `finding_auditor` | auditor | t1_*, t2_section, t2_fact, t2_current_state, t3_get, t4_get_ref, t5_get, get_finding, submit_verdict | medium |
| `insight_writer` | writer | get_finding, t2_memory, t2_current_state, t3_get, t4_get_ref, t5_get, submit_message | low |

`verify_support` and `t4_lookup`'s own search stay inside smart-human (T4 calls Gemini itself). They are internal
calls of a tool, not platform agents.

---

## 6. Intents (standalone)

All take `inputs` and set `intentId`, so intent detection is skipped. All run `STANDALONE` with `delivery: async`
from the orchestrator, or `sync` from a console. `safeTemplateId: failure_default`. Params use the platform syntax:
`{inputs.x}`, `{steps.s1.output.path}`, dotted names for `body.` / `query.` / `path.`.

### 6.1 `insight_area_scan`: the deep run, one area at a time
Inputs: `area`, optional `contextId`. Timeout 300 s.
```json
[
 {"id": "s1", "type": "TOOL",  "target": "insight_context",    "dependsOn": [],           "optional": false, "params": {}},
 {"id": "s2", "type": "TOOL",  "target": "insight_area_brief", "dependsOn": ["s1"],       "optional": false,
  "params": {"path.area": "{inputs.area}", "query.contextId": "{steps.s1.output.contextId}"}},
 {"id": "s3", "type": "AGENT", "target": "area_investigator",  "dependsOn": ["s1", "s2"], "optional": false,
  "params": {"area": "{inputs.area}"}}
]
```
The agent sees the context (current state, missing sources) and the brief. It has ≤6 tool calls (G1): typically one
search or count, one calc, `t6_propose_finding`, `record_coverage`. It ends with a one-line summary; the findings are
already stored. `unmapped` and `partial` areas use the same intent (the brief says "ask, don't conclude").

### 6.2 `insight_profile_summary`: what the profile says now
Inputs: none. s1 `insight_context` → s2 `insight_load_profile` → s3 AGENT `profile_explainer`. Answers a person (a
console, or the app later) in plain words. Every number passes the platform grounding check against the T2 results.

### 6.3 `insight_upcoming_dues`: the crunch in the next days
Inputs: `month` (YYYY-MM). s1 `insight_context` → s2 TOOL `t3_calc` with
`{"body.name": "cash_calendar", "body.inputs.month": "{inputs.month}"}` → s3 AGENT `dues_explainer`. Almost all
code: the agent only explains the calc result and cites a how-to.

### 6.4 `insight_loan_cycle`: are new loans paying old ones
Inputs: `from`, `to`. s1 context → s2 TOOL `t3_calc` `loan_flow` → s3 AGENT `area_investigator` (with the calc in
view: proposes the finding when the timing view is above chance).

### 6.5 `insight_audit_finding`: step 9
Inputs: `findingId`. s1 TOOL `get_finding` → s2 AGENT `finding_auditor` (read-only, all the data; never the
investigator's transcript, A5) → `submit_verdict`.

### 6.6 `insight_write_message`: step 13
Inputs: `findingId`, `language`. s1 `get_finding` → s2 AGENT `insight_writer` → `submit_message`. Sent through the
**recommendation-platform** client (its `whatsapp` channel uses `ServiceWhatsAppAdapter`), so the WhatsApp format and
the reply number check come from the platform. The outbox (step 14) stays in smart-human: it decides **whether** to
send (placeholders, review, privacy guard); the platform decides **how**.

### 6.7 Clients
A new client `smart-human-insights` (no channels), with `tools` = every insight toolId, `responseTopic` =
`af.responses.smart-human-insights`. Only this client offers the insight tools, so chat users never reach them.

---

## 7. Build order

| # | Work | Repo | Done when |
|---|---|---|---|
| P1 | Content-hash run IDs (G6); idempotency key on side-effect tools (G7); context = Run in the runs store, T1 index rebuilt or loaded on demand | smart-human | tests pass; two processes on one context give the same IDs |
| P2 | `insight_context`, `insight_load_profile`, `insight_area_brief` as registry tools | smart-human | unit tests on TEST01 |
| P3 | HTTP layer `APP_SERVICE=agent` over the registry + `api/insight.yaml`; 200 for tool errors (G3); privacy guard | smart-human | every tool callable over HTTP with `gs-user-id`; contract test against the spec |
| P4 | Publish `@arthvit/smart-human-client` | smart-human + platform tooling | package installs in agent-platform |
| P5 | Register client, tools, agents, intents §4–§6 through `/v1/config/*` (a seed script kept in smart-human) | config | `POST /v1/requests` with `intentId: insight_area_scan` on TEST01 in staging returns a summary and stores a finding |
| P6 | Orchestrator step 5 → fan out `insight_area_scan` per area (async; collect on the response topic) | smart-human | deep run on TEST01 end to end through the platform; failed areas on `didnt_finish` |
| P7 | Steps 9 and 13 through `insight_audit_finding` / `insight_write_message` | smart-human | once the auditor and writer specs and prompts exist |

P1–P3 need nothing from the platform team; P4–P5 need Q2 and Q3 answered.

---

## 8. Questions to settle

| # | Question | For | Recommendation |
|---|---|---|---|
| Q1 | Per-agent (or per-intent) limits: 6 tool calls and 60k tokens are too small even for one area on big users | platform team | add `maxToolCallsPerStep` / `maxModelTurnsPerStep` on agents and `tokenBudget` on intents (default = today's env values); until then design for 6 |
| Q2 | How a Python service publishes an `@arthvit/*-client` package | platform team | generate it from `api/insight.yaml` with the same `gs` path `publish-client` uses |
| Q3 | Base URL and auth: platform → smart-human tool API (Cloud Run IAM?) | platform + infra | Cloud Run IAM with the activity-worker's service account; base URL in `TOOL_BASE_URLS` |
| Q4 | Real users: platform tool results go to Gemini through the platform's agents | you | keep "made-up data only" enforced in `insight_context` until approved (masking stays on in both cases) |
| Q5 | Do intents that need `inputs` stay out of intent detection for chat requests? | platform team | confirm; the client-scoped tool list (§6.7) already keeps the tools out of chat |
| Q6 | Context build time on the largest users vs the 60 s tool timeout | us, measured | build in the orchestrator before fan-out; the tool only reuses (G11) |
