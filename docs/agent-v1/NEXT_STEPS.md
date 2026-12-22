# Insight agent on agent-platform: next steps, tool review and placeholders

**Status, 21 Dec 2026:**
- **Package:** `@arthvit/smart-human-client` is published (GitHub Packages, arthvit org).
- **Code:** the tool service, the 33 tools, the trigger and the spec generator are built in smart-human (branch
  `agent-v1`, not committed). There are 85 tests on TEST01; all pass and one is skipped.

**Update, later on 21 Dec:**
- **O1 done:** `@arthvit/smart-human-client@0.1.0` is confirmed.
- **O2 drafted:** in agent-platform, on local branch `smart-human-insight-tools`, not committed.
- **O4 written:** `smart_human/agent/platform_seed.py` (see §2.1).

**Reads with:**
- `PLATFORM_BUILD_SPEC.md` (design)
- `CURSOR_HANDOFF.md` (publish and deploy)
- `PLATFORM_PLAN.md` (background)

---

## 1. The workflow end to end

```
profile built ──► trigger (smart-human)            build context: W2-01 run prep, W2-02 area map, person, checkers
                    │                              _active/<user> = ready
                    │ POST /v1/requests  intent insight_user_run  requestId <context>:run  (async)
                    ▼
agent-platform: one task = one Temporal workflow per user
   s1 insight_context ─► s2 insight_load_profile
   g1…g6 area_investigator × 6 groups (parallel)      ◄── tools: insight_area_brief, t1_*, t2_*, t3_*, t4_*, t5_*,
   s9 insight_coverage ─► s10 coverage_fill                     t6_propose_finding, record_coverage
   s11 insight_dedupe_tier0 ─► s12 finding_auditor ─► s13 insight_safety_order
   s14 insight_close  ──► _active/<user> = in_review
                    │ response on the client's responseTopic: "N findings ready for review"
                    ▼
human review (step 11): approve / edit / drop per finding      ◄── NOT BUILT (no spec, no screen)
                    │ POST /v1/requests  intent insight_send  requestId <context>:send
                    ▼
agent-platform: insight_writer ─► insight_send (outbox)  ──► recommendation-platform / whatsapp   ◄── outbox NOT BUILT
```

Every box in the platform part exists as a tool or will be config. What's missing is the content (§3), the review step
and the outbox (§4).

---

## 2. Orchestration plan: what to do, in order

| # | Step | Who | Needs | Done when |
|---|---|---|---|---|
| O1 | **Confirm the package** | you | | **done: 0.1.0** |
| O2 | **agent-platform change** (small PR, no logic change):<br>• dependency `@arthvit/smart-human-client`<br>• `minimumReleaseAgeExclude` entry<br>• one line in `src/clients/tool-packages.ts`<br>• `TOOL_BASE_URLS` (staging)<br>• `AF_CONFIG_TASK_TOKEN_BUDGET`, `…MAX_TOOL_CALLS_PER_STEP`, `…MAX_MODEL_TURNS_PER_STEP` | I draft it, you or the platform team merge | O1; the service URL from O3 | deployed in staging |
| O3 | **Deploy the tool service** in staging:<br>• `APP_SERVICE=agent`<br>• `[agent]` config<br>• **internal-only network** (the platform sends no credentials)<br>• TEST01 data on the `source` path<br>• `trigger --user TEST01` | you | the Dockerfile as it is | `/healthz` from the cluster; TEST01 context `ready` |
| O4 | **Seed script** `scripts/seed_platform.py`. It reads `clients/js/openapi.json` (`x-agent-platform` flags), `routes.py` and `roles.toml`, and writes, in this order:<br>• 33 tools<br>• 5 agents<br>• 2 templates<br>• intents<br>• client `smart-human-insights`<br>It has `--dry-run`, refuses prod, and re-runs with PUT | me | O1 | dry run prints valid bodies |
| O5 | **Seed staging** | me, **after your OK** | O2, O3, O4 | `GET /v1/config/intents/insight_user_run` |
| O6 | **Wiring test without any model**: intent `insight_probe`, TOOL steps only: `insight_context` → `insight_load_profile` → `t1_facets` → `insight_area_brief(cross)` → `insight_coverage` | me | O5 | the task completes; every step's output is visible in the dashboard |
| O7 | **First agent**: `insight_profile_summary`. Its `profile_explainer` instructions are ours, not a placeholder | me | O6 | an answer grounded in the profile; passes the platform's number check |
| O8 | **One area**: `insight_area_deep` on one area | me | O6; **real investigator prompt and area rules** (§3) | a finding stored with checks 1–9 passed; coverage recorded |
| O9 | **Full run**: `insight_user_run` on TEST01; measure tokens, tool calls and seconds per group step; set the limits | me | O8 | close says `in_review`; per-group cost known; no step near the 120 s attempt limit |
| O10 | **Answers back**: a consumer of the `responseTopic` in smart-human (or polling `GET /v1/tasks/{id}` first) | me | Q3 (topic name) | the run's result is recorded against the context |
| O11 | **Review step (11)** and **`insight_send` / outbox (14)** | spec owners + me | review spec, writer prompt, outbox spec | a reviewed finding becomes one sent message |
| O12 | **Automatic trigger**: after `profile_job.build`, for users in `allowed_users` | me | O9 | a new profile starts a run |

**Steps O1–O7 do not wait on any placeholder.** O8 onward needs the content in §3.

### 2.1 Done so far

**O2: agent-platform, branch `smart-human-insight-tools` (4 files, 6 lines, not committed).**
- `package.json`: dependency `"@arthvit/smart-human-client": "0.1.0"`.
- `pnpm-workspace.yaml`: `minimumReleaseAgeExclude` entry for it.
- `src/clients/tool-packages.ts`: import plus the `TOOL_PACKAGES` line.
- `src/services/adapters/registry.ts`: `'smart-human-insights': new ServiceAdapter()`. This answers **Q2**: a new client
  id needs a code adapter, otherwise every request fails with AF-REQ-008 ("no adapter").

Still to do on that branch, by someone with access:
1. Run `pnpm install` to update `pnpm-lock.yaml`. CI installs with `--frozen-lockfile`, and the install needs a GitHub
   Packages read token, which this machine has no access to.
2. Run `pnpm typecheck && pnpm test`.
3. Add our URL to `TOOL_BASE_URLS` in `deploy/agent-platform-activity-worker/staging/configmap.yaml` once O3 gives it.
4. Decide on the `AF_CONFIG_*` limits (Q5). They are deployment-wide, so they also apply to chat.

**O4: the seed, `python -m smart_human.agent.platform_seed`.**
- **What it writes:**
  - templates;
  - the 33 tools, taken from the published package's spec;
  - agents;
  - intents;
  - the client `smart-human-insights` and its channel `smart-human-insights.batch`.

  It uses POST, then PUT on 409. It checks that the model exists first and refuses a URL that looks like production.
- **Checked offline:**
  - all 42 rows validate against agent-platform's own OpenAPI schemas;
  - a test replays the platform's write-time checks: side-effect tools are not cacheable, steps depend only on earlier
    steps, targets exist, plans with no agent step have a response template, and template placeholders appear in every
    language.
- **Today it writes:**
  - 33 tools, 4 templates, the client and its channel;
  - 1 agent: `profile_explainer`, whose instructions are in the seed;
  - 2 intents: `insight_probe` and `insight_profile_summary`.

  The other 4 agents and 4 intents are **skipped while their prompts are placeholders**. Once the prompts are real, the
  same command writes all 6 intents; there's a test for that too.
- **Model:** `--model` defaults to `gemini-2.5-flash`, which the platform's migrations seed.
- **Note:** a tool row can be written before the platform change is deployed, but its calls fail until it is.

Open questions for the platform team (`PLATFORM_BUILD_SPEC.md` §11):
- **Q1:** network protection for tool services.
- **Q2:** does a new client need a code adapter? **Answered from the code: yes. Added in O2.**
- **Q3:** the `responseTopic` name.
- **Q4:** what happens on a repeated `requestId`.
- **Q5:** a separate deployment, or per-intent limits.

---

## 3. Placeholders: what is still to fill

There are 11 placeholder files: 7 assets and 4 prompts. One real file, `howto_v1.json`, has no approved entries.

`insight_send` refuses to send while any placeholder is in use. That's intended.

### 3.1 The content you said you would provide

| File | What it does | What happens now | Blocks | Priority |
|---|---|---|---|---|
| `assets/area_rules_v1.json` | maps every raw item to areas (W2-02 §5): noise types, msg_type, sender+type pairs, payees, sender types, words, sources | **Empty: every item lands in `unmapped`.** The area map has one area with data; groups g1–g5 find nothing and only `cross` works | any meaningful run (O8, O9) | **1** |
| `assets/areas.json` | the area list (id, name, required sources, profile sections, derived) | 30 ids from the specs, no descriptions or sources; the spec expects 34 reviewed areas | area statuses (`partial` needs `required_sources`), profile facts per area | **1** |
| `assets/institution_keys_v1.jsonl` | the institution directory (Brief C): which domains belong to which lender/insurer/telco | empty: **no web source counts as "institution"**. T4 can never confirm a `price_or_plan`, and confirms the other kinds only from government sites | findings that need an institution's own page (plans, charges, rates) | 2 |
| institution website domains | the directory holds email domains, not website domains (for example HDFC Bank has `hdfc.bank.in` and `hdfcbank.net`, not `hdfcbank.com`) | citations from main bank websites often come out as `aggregator`. Placeholder reason: `institution website domains not in the directory` | `institution` source labels (directory owner: Shyam) | 2 |
| `assets/domains_v1.json` | government and news domains for T4 | 7 government patterns; the news list is empty | little: government sources work | 3 |
| `assets/profile_warnings_v1.json` | reviewed per-section warnings T2 shows with profile data (T2 §8) | no warnings: profile sections look fully trusted | model reads weak sections as solid | 3 |

### 3.2 The four prompts (front matter: owned by Anvesh + Claude)

| Prompt | Where it runs | What happens now | Blocks |
|---|---|---|---|
| `prompts/investigator.md` | **on agent-platform**, as the `area_investigator` and `coverage_fill` agents' instructions | the local CLI step skips with a real model. On the platform it would run with no real instructions, so I won't seed it until the prompt exists | O8, O9 |
| `prompts/auditor.md` | on agent-platform: the `finding_auditor` agent | same | the audit step of O9 |
| `prompts/writer.md` | on agent-platform: the `insight_writer` agent | same | O11 |
| `prompts/verify_support.md` | **inside smart-human**: T6 check 5 asks Gemini whether a quoted sentence supports a knowledge claim | **Guarded today:** with a real model and the placeholder prompt it does not run; the claim comes back `unchecked` and check 5 rejects it. So no knowledge claim can pass until this prompt exists | findings with knowledge claims (`ref:` citations) |

For O6 and O7 no prompt is needed: the probe has no agent, and `profile_explainer` gets short instructions written into
the seed.

### 3.3 Other placeholders

| File | Owner | What happens now | Priority |
|---|---|---|---|
| `assets/limits.toml` | investigator interface spec | safe defaults (150 calls, 2M tokens, 80 proposals per run). On the platform the per-step limits are `AF_CONFIG_*`; only `max_proposals` still applies here | 3: set after O9 measures real runs |
| `assets/area_groups_v1.json` | us, after `areas.json` | a first split of the 30 ids into 6 groups | 2: redo when areas are final, sized so each group fits ~2 min |
| `assets/howto_v1.json` (real file) | reviewers | **all 17 entries are `draft`**: `t5_find` returns nothing, so a finding whose action has steps can't cite a how-to (check 8) | 2: approve the entries that are right |

First versions that are real files but should be reviewed: `current_state_rules.json` (word lists) and `person_rules.json`.

---

## 4. Not built yet (code or spec)

| Item | Today | Needed for |
|---|---|---|
| Steps 6–10, 12 specs (coverage, dedupe, Tier 0, auditor interface, safety, ordering) | first versions in `tools/insight.py`: coverage gaps, Tier 0 re-checks and review order are real; dedupe only links same-key findings; safety is `not_built` | better quality; not blocking O9 |
| Step 11 human review | nothing: no spec, no screen | anything sent (O11) |
| Step 13 writer, step 14 outbox | the tool stores a message; the outbox refuses | anything sent (O11) |
| Step 4 checkers | the framework is there; `CHECKERS = []` | deterministic findings without a model |
| `gs://` data source | `facts_v1` reads a local folder | staging and prod data without a volume |
| Firestore lock and memory | file backends only | several instances sharing T2 memory (`messages_sent`, answers) |
| Response consumer | none | O10 |
| Real users | refused everywhere (`allowed_users`, `is_fixture`) | your approval |

---

## 5. Tool review

The review is against the code as it stands, with the placeholders above.

| Tool | Works now | Depends on | Notes |
|---|---|---|---|
| `insight_context` | yes | area map (rules) | output under 4 KB, checked by test |
| `insight_load_profile` | yes | the user's profile | drops the file path; flags a profile newer than the cut-off |
| `insight_area_brief` | yes | **area rules** | with empty rules only `unmapped` has data |
| `t1_facets` `t1_search` `t1_get` `t1_count` `t1_timeline` | yes | area filter needs rules; everything else works on labels and words | per-thread SQLite fixed; query IDs per process |
| `t2_outline` … `t2_current_state` | yes | `profile_warnings` (empty) | memory is a file store per instance |
| `t3_calc` `t3_calc_list` `t3_get` | yes | | 17 calculators; numbers only from cited sources or ledger filters |
| `t4_lookup` `t4_get_ref` | yes, with Gemini | **institution keys** (empty), domains | costs money (side effect); personal-data gate on the question |
| `t5_find` `t5_get` `t5_propose` | find returns nothing | **how-to approvals** | propose stores drafts for review |
| `t6_propose_finding` | yes | check 5 needs **verify_support prompt**; check 8 needs approved how-tos | IDs tagged per process; retries answered by idempotency key |
| `record_coverage` `get_finding` `list_findings` | yes | | |
| `submit_verdict` | yes | | now stores the verdict and the status |
| `submit_message` | yes | | stores `messages.jsonl` |
| `insight_coverage` `insight_dedupe_tier0` `insight_safety_order` | yes (first versions) | specs | see §4 |
| `insight_close` | yes | | A8 accounting; context → `in_review` |
| `insight_send` | refuses (by design) | placeholders, outbox | |

**Change made during this review:** `verify_support` never calls a real model while its prompt is a placeholder. It
answers `unchecked`, and check 5 then refuses the claim. Before, Gemini would have run with no instructions, the same
gap the investigator step already guarded against. There's a test for it. The service behaviour changed, the spec did
not, so no new package version is needed.

---

## 6. What I need from you

1. **Version.** The published package version (or a read token in `~/.npmrc` so I can check it).
2. **Placeholders, in priority order:**
   1. `area_rules_v1.json` and `areas.json`;
   2. `institution_keys_v1.jsonl`;
   3. `domains_v1.json`;
   4. `profile_warnings_v1.json`.
3. **Prompts.** When the four prompts will come from Anvesh. The investigator and verify_support prompts unblock O8.
4. **Approvals.** OK to draft the agent-platform PR (O2) and write the seed script (O4) now. Seeding staging (O5) I'll ask
   for separately.
