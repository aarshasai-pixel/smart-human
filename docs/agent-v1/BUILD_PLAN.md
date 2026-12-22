# Insight agent v1: build plan

**Status:** draft for review · 20 Dec 2026 · **For:** the build team (Shyam, Aarsha) and Anvesh
**Read with:** `00_SYSTEM_v1.md` and the T1–T6, W2-01 and W2-02 specs in this folder. This plan says *how* to build what the specs say; where they disagree, the spec wins and the plan is fixed.

**Decided (20 Dec):**
- The code is a new package, `smart_human/agent/`, in this repo.
- Data comes through a swappable adapter; the first adapter reads this repo's N3–N8 files and `profile_v1.1.json`.
- The LLM is Gemini on Vertex.
- Only made-up data goes to the model.
- T4 fetches each cited page.
- We build and test on a **made-up user**; real users come later.

---

## 1. How the pieces fit

```
                         ┌──────────────── Orchestrator (code) ───────────────────┐
  CLI / job ───────────► │ lock → Run → steps 1..15 in order → close              │
                         │ RunContext: run, clock, store, tools, llm, trace, limits │
                         └────────┬──────────────────────────────┬────────────────┘
                                  │ code steps call tools        │ LLM steps run the agent loop
                                  ▼                              ▼
          ┌──────── Tool registry (one place) ────────┐   ┌──── Agent loop ────────────────────┐
          │ t1_* t2_* t3_* t4_* t5_* t6_* + runtime  │◄──│ prompt + tool declarations (by role)│
          │ each op: name, JSON schema, handler,     │   │ model → function calls → dispatch   │
          │ allowed roles, trace wrapper             │──►│ → function responses → model … stop │
          └───────────────────┬───────────────────────┘   └──────────────┬─────────────────────┘
                              ▼                                          ▼
               DataSource adapter (facts_v1)                 LLM provider (Gemini Vertex | mock)
               T1 index · profile · ledger · memory
```

**Rules for adding a tool or step:**
- **A tool** is one handler function plus one `ToolSpec`. The registry turns the spec into Gemini function declarations for each role that may use it. Code steps call the same handler directly, so the LLM and code share one path.
- **A step** is one module with `run(ctx)`, listed once in `steps/registry.py`. A step that isn't built yet is a stub: it logs "not built" and passes data through.
- **Prompts, rules, word lists and libraries** are files in `prompts/` and `assets/`, loaded through one loader. A file still marked as a placeholder is recorded in `run.placeholders[]`. The outbox refuses to send while any placeholder is in use.
- **Structured LLM output goes through a submit tool,** never JSON mode. The investigator submits with `t6_propose_finding`, the auditor with `submit_verdict` and the writer with `submit_message`. Function calling and JSON mode don't combine reliably on Gemini, and a submit tool is checked by code.

### Package layout

```
smart_human/agent/
  run.py                    CLI: python -m smart_human.agent.run --user TEST01 --source facts_v1:<dir> [--llm mock|gemini]
  context.py                RunContext
  model/objects.py, ids.py  00_SYSTEM §5 objects; ID makers
  core/                     trace, runstore, lock, errors, mask, assets (loader + placeholder register), clock
  sources/                  base.py (DataSource), facts_v1.py, legacy_phase.py (stub), mappings/facts_v1.toml
  llm/                      base.py (Provider), vertex_gemini.py, mock.py, agent_loop.py, roles.py
  tools/                    base.py (ToolSpec, registry), t1_raw/, t2_profile/, t3_calc/, t4_reference/, t5_howto/, t6_propose/, runtime.py
  steps/                    registry.py, s00_start … s15_close
  prompts/                  investigator.md, auditor.md, writer.md, t4_lookup.md, verify_support.md
  assets/                   areas.json, area_rules_v1.json, howto_v1.json, profile_warnings_v1.json, profile_keys_v1.json,
                            domains_v1.json, institution_keys_v1.jsonl, limits.toml, review_reasons.json
tests/agent/                fixtures/make_test_user.py, test_*.py (one per tool/step), acceptance/
```

---

## 2. Foundation (built first; everything uses it)

| # | Piece | What to build | Done when |
|---|---|---|---|
| F1 | **Objects** | Dataclasses for Run, CurrentState, AreaMap entry, Claim, Finding, Question, FollowUp, TraceEvent, exactly per 00_SYSTEM §5, plus `subject` and `kind` (T6). `to_json` / `from_json` | round-trip tests |
| F2 | **IDs** | Raw IDs (`sms:`, `email:`, `doc:<hash>#pN`, `bureau:`, `app:`, `txn:`) from the adapter's stable keys, ordered by (date, source key), so the same input gives the same IDs. Run counters for `calc:`, `count:`, `find:`, `ref:`, `q:` | rerun gives identical IDs |
| F3 | **Trace** | `trace.event(step, tool, input, output_ids, tokens, cost, duration, error)` appended to `trace.jsonl`; input hashed (P13). A decorator wraps every tool handler | every tool call leaves one event |
| F4 | **Run store** | `RunStore` with local-folder and GCS backends. Per run: `runs/<user>/<run_id>/{run.json, prep_report.json, current_state.json, area_map.json, findings.jsonl, coverage.jsonl, verification.jsonl, review.jsonl, send_plan.json, outbox.jsonl, trace.jsonl, calc/, profile_snapshot.json}`. Shared: `shared/{ref_cache, page_cache, lookup_log, howto_proposals}`. Per user: `memory/<user>/…` | write, read, list on both backends |
| F5 | **Lock (A9)** | A `UserLock` interface: a lock file locally; a Firestore document with a lease and heartbeat in staging. Losing the lock is a hard failure | a second run on the same user is refused |
| F6 | **Masking** | One module used by T1, T2 and run prep: 9+ digit runs → last 4; phones → `[phone]`; PAN, Aadhaar and similar removed; third-party names → `[person N]`, stable per user, from the adapter's name list | T1 test 6, T2 test 12 |
| F7 | **Asset loader** | `assets.load(name)` with a JSON schema check per file, a version, and placeholder detection (`"_placeholder": true`, or `status: placeholder` front matter in prompts). Records into `run.placeholders[]` | a missing file loads its placeholder and the run says so |
| F8 | **Config** | An `[agent]` section in the TOML files: run store root, memory backend, lock backend, model per role, thinking level per role, `allow_placeholders` (prod: false), `howto_include_drafts` (local only). `APP_SERVICE=agent` | `settings().missing("agent")` works |
| F9 | **Errors** | Tools return `{error, reason}` and never raise into the loop. `StepError` (a step stops, recorded); `HardFail` (the run stops) | — |

---

## 3. Data access: the DataSource adapter

**Interface** (`sources/base.py`). Every method is read-only, cut off at `data_cutoff`, and returns normalised rows with a stable `source_key`:

| Method | Returns | facts_v1 source (this repo) |
|---|---|---|
| `messages()` | SMS and email: `source_key, source, event_date, seen_date, sender, subject, text` | `run/n3/messages.jsonl` (copies already folded by N3) |
| `labels()` | per message: `sender_type, msg_type, msg_class, entity, amounts[]` | `run/n4/labelled_messages.jsonl` |
| `counterparties()` | per message: payee or payer and payee type | `run/n7/ledger_categorised.jsonl` joined to `run/n5/ledger.jsonl` message links |
| `ledger()` | money movements, copies removed: `row_id, event_at, amount, direction, payee_type, entity, lender, account, message_ids` | `run/n5/ledger.jsonl` + N7 categories |
| `events()` | dues, mandates, bills, failures | `run/n5/events.jsonl` |
| `doc_pages()` | `doc_hash, page, text, kind, locked, text_quality` | `run/n6/documents.json` + `run/n6/text/*.txt` split on form feed |
| `bureau()` | tradelines, report date, scores | `run/n8/bureau.json` |
| `app_records()` | bills, payments, subscriptions | `run/n8/app_data.json` |
| `profile()` | the profile JSON, its contract and window | `run/n9/profile_v1.1.json` |
| `party_names()` | names to mask | `run/_private/party_codes.json` |
| `freshness()` | newest date per source | computed from the above |

- `sources/mappings/facts_v1.toml` maps each normalised field to a source field. Changing the mapping changes no code.
- The `legacy_phase.py` stub has the same interface, for the old `phase0–3` outputs if they're ever needed.
- **Made-up test user:** `tests/agent/fixtures/make_test_user.py` writes a complete made-up user, **TEST01**, in this repo's layout. It plants every case the spec tests name, with known answers:

  | Planted case | Exercises |
  |---|---|
  | 12 house-tax bills (`govt_tax`) | T1 `facets` |
  | Jar paid through bank mandate notices | the `counterparty` filter |
  | 7 months of ESIC messages | T1 `count` by month |
  | A hospital payment captured twice (₹1,285 + ₹400) | copy removal |
  | Wi-Fi cut off in 10 of 13 months | T1 `timeline` |
  | 3 challans | text search |
  | 26 lender repayments in one month | T3 ledger filter |
  | KreditBee-style EMI loan, a 21-day short loan, a gold margin call | T3 audit cases |
  | Balance ₹2,104.83 against a ₹4,597 EMI | `balance_shortfall` |
  | One locked PDF | run prep |
  | One loan closed with a no-dues certificate | CurrentState |
  | Phones, account numbers and names in the text | masking |

  This user is the main test bed for every tool and step.

---

## 4. Tools

Each tool lists its operations, how it is built, how it reaches the LLM, and its tests. Exposure by role: **I** investigator, **A** auditor, **W** writer, **C** code steps.

### T1 · Raw evidence query (spec `T1_raw_evidence_query.md`)

- **Build:**
  1. An index per run: SQLite with an `items` table (every field in T1 §5), an FTS5 table on normalised text (lower case, runs of whitespace collapsed, T1 D4), and indexes on `sender_type, msg_type, entity, counterparty, area, person, event_date`.
  2. Built by run prep from the adapter, **after masking**. Text is stored masked, so unmasked text never leaves the tool.
  3. Operations (spec §6):
     - `facets(by, filters, top)`
     - `search(filters, sort, limit≤200, cursor)`: true `total_matched`; text preview 600 characters
     - `get(ids≤50)`
     - `count(filters, definition*, distinct_by)`: stores a `count:` record with every ID, paged past 500
     - `timeline(filters, bucket)`
  4. One SQL filter builder shared by every operation. Ties sorted by `id`. Unknown label values return a hint.
  5. `set_area(ids, areas)` and `set_person(ids, person)`: write-backs used only by steps 2 and 3.
- **Integration:**
  - LLM tools `t1_facets`, `t1_search`, `t1_get`, `t1_count`, `t1_timeline` (I, A).
  - Code calls the same handlers (Tier 0, T3 input checks, T6).
  - `user_id` and the cutoff come from `RunContext`, never from the model.
- **Tests:** spec tests 5–9, 12 and 13 on made-up rows; tests 1–4 and 10–11 as TEST01 equivalents; the real-user versions run later.

### T2 · Profile and memory read (spec `T2_profile_memory_read.md`)

- **Build:**
  1. Load the profile once per run; walk the JSON into an ID index (`fact:<section>.<path>`, keys with dots quoted).
  2. `profile_outline()`: status, `why`, size and list lengths per section, plus warnings.
  3. `profile_section(section, path, offset, limit)`: anything over 12,000 characters returns `too_large` with its sub-paths.
  4. `profile_fact(ids≤50)`: nearest `as_of`, evidence IDs on the path.
  5. `changes(since)`: diff against the previous run's stored profile, matching list items by `profile_keys_v1.json`.
  6. `memory(kinds)`: reads the memory store; empty lists until that exists.
  7. `current_state()`: returns what run prep wrote.
  8. Masking through F6; refuses a profile dated after the cutoff (`profile_after_cutoff`).
- **Profile v1.1:** sections are returned as they are (T2 D3). The outline lists whatever top-level sections v1.1 has, and test 1 is rewritten for v1.1. v1.1 stores each figure as `{value, unit, as_of, evidence, trust…}`, so `profile_fact` reads `as_of` and `evidence` from that wrapper first.
- **Integration:** `t2_outline`, `t2_section`, `t2_fact`, `t2_changes`, `t2_memory`, `t2_current_state` (I, A, W; the writer mainly uses memory and current state). The outline is also put at the top of the investigator prompt.
- **Tests:** spec tests 2–12 on a made-up v1.1 profile; test 1 rewritten.

### T3 · Calculators (spec `T3_calculators.md`)

- **Build:**
  1. **Registry:** an `@calculator(name, version, inputs_schema, formula, assumptions)` decorator around plain functions. `calc_list()` comes from the registry.
  2. **Input checker:**
     - a cited number `{value, source}` is confirmed by opening the source (T1 `get`, T2 `profile_fact`, a stored `calc:`) and finding the number with the T6 number finder;
     - a ledger filter (`direction, payee_type, entity, lender, from, to`) runs against `DataSource.ledger()` and returns every `txn:` row used;
     - a typed list of transactions is rejected (rule 1).
  3. **Result store:** `calc:<run>/<n>` with inputs, rows used, result with units, formula, assumptions, warnings. Rounding only in the result.
  4. **Library:**
     - `legacy.py`: the 16 `calc.py` functions. They return `not_ported` until the file arrives; their tests are already written from the spec's §10 expected values.
     - `new.py`: `sum_evidence`, `fees_total`, `utilisation`, `cheapest_money_order`, `loan_flow` (with chance level), `proven_cycle`, `cash_calendar`, `balance_shortfall`, `unusual_months`, `money_at_stake`.
  5. **Chance level** helper: the share of days in the period that fall within the window after an event.
- **Integration:** `t3_calc(name, inputs)`, `t3_calc_list()`, `t3_get(calc_id)` (I; A and W only `t3_get`). Tier 0 and the writer read by `calc:` ID and never recompute.
- **Tests:** spec tests 1–17. Tests 1–7 wait for `calc.py`; the rest run on TEST01.

### T4 · Reference lookup (spec `T4_reference_lookup.md`, with page fetching)

- **Build, in order:**
  1. **Privacy gate (code):** rejects 6+ digit runs, phones, emails, names from the user's name list. Runs before anything is sent.
  2. **Cache:** the key is the normalised question + kind + entity, kept until `valid_until`. Shared across users.
  3. **Search call:** Gemini with `googleSearch` and the `t4_lookup.md` prompt, plain text (no JSON). Parse `groundingMetadata`: each answer segment with its source indices; each source's link and title.
  4. **Page fetch:** follow each source link (Vertex returns redirect links) to the final URL. Save the page text in `shared/page_cache` (HTML to text; PDFs through `pdftotext`, as N6 does), keyed by URL, with the fetch date. Record the final domain.
  5. **Sentences:** split the answer into sentences, each with the sources of the segments it overlaps.
  6. **Checks per sentence:**
     - `in_results`: the source came from this search's grounding;
     - `numbers_ok`: every 2+ digit number appears in the fetched page text, using T6's number matching;
     - the stored `cited_text` is the page passage around the matched numbers, or the best-overlap passage;
     - `usable` = at least one source passing both checks.
  7. **Source type** from the final domain: `domains_v1.json` (government, news), `institution_keys_v1.jsonl` (the institution asked about), otherwise aggregator.
  8. **Status by code** from kind × source type (spec §5.6); "Sources disagree:" sets `conflict: true`.
  9. **`verify_support(sids, claim)`:** a small LLM call with the claim and the page passages, answer through a `submit_support` tool (`yes`, `partly`, `no` + reason), cached.
  10. Write the lookup log.
- **Integration:** `t4_lookup` (I), `t4_get_ref` (I, A, W). `verify_support` is code-only, called by T6 check 5 and the auditor. While the domain and institution lists are placeholders, every source is an aggregator, so status is never better than `unsure`, which is the safe default.
- **Tests:** spec tests 2–9c with the mock provider and recorded grounding responses; test 1 (the replay) and the gold set later with real calls.

### T5 · How-to library (spec `T5_howto_library.md`)

- **Build:**
  1. Load `howto_v1.json` (received) through F7, with a schema check and area IDs checked against `areas.json`.
  2. `find(area, words, kind)`: approved entries only (drafts too when `howto_include_drafts` is on, locally); area matches first, then word overlap with `action` + `steps`; at most 5; `stale` when past `recheck_by`.
  3. `get(ids)` returns any status. `propose(entry)` stores a draft in `shared/howto_proposals` with `proposed_by`.
  4. Helper for Tier 0 (H5): every URL, phone and app path in an entry.
- **Integration:** `t5_find`, `t5_get`, `t5_propose` (I; W only `t5_get`). T6 check 8 and Tier 0 use the helper.
- **Tests:** spec tests 1–11.

### T6 · propose_finding (spec `T6_propose_finding.md`)

- **Build:**
  1. JSON schema for the input (spec §4).
  2. Checks c1–c8 plus the subject check, one module each, each returning a problem in plain words.
  3. **Number finder:**
     - extracts ₹ amounts (lakh, k), percentages and counts (digits and words);
     - skips years, dates, last-4s, vehicle and policy numbers;
     - matches within 0.5 across source formats; a percentage also matches its fraction.

     Shared with T3 and T4. It gets the most tests (spec §9).
  4. **Subject index:** counterparties (T1), bureau account keys, vehicle numbers, built once per run.
  5. **Key:** `insight_key = <area>:<normalised subject>`.
  6. Warnings (spec §7).
  7. On acceptance: append to `findings.jsonl` with status `proposed`; return `finding_id`.
- **Integration:** `t6_propose_finding` (I only): the only way a finding enters the run. A rejection goes back to the model as the tool result, so it can fix and resubmit. Rejection counts per check go into the trace (P11). When the run's limit is reached it returns `limit_reached`.
- **Tests:** spec tests 1–14 as TEST01 equivalents; test 11 (the spike replay) when the spike outputs arrive.

### Runtime tools (not in the specs: need agreement)

| Tool | For | Why |
|---|---|---|
| `record_coverage(area, status: findings \| nothing_found \| not_enough_data \| skipped, query_ids[], finding_ids[], note)` | I | The coverage contract (W2-02 §10) needs a "checked, nothing" with what was searched; T6 only takes findings. Query IDs must come from T1 calls in this run; `nothing_found` needs them. Stored in `coverage.jsonl` for step 6 |
| `submit_verdict(finding_id, verdict: pass \| fix \| hold \| remove, reason, fix, checked_ids[])` | A | the auditor's structured output (minimal form until the auditor interface spec) |
| `submit_message(text, finding_ids[], question_ids[], language)` | W | the writer's structured output (minimal form until the writer interface spec) |
| `get_finding(finding_id)` | I, A, W | reads a finding as stored |

---

## 5. LLM layer

| Piece | Build |
|---|---|
| **Provider interface** | `generate(role, system, contents, tools, thinking, max_tokens) → {text, function_calls[], usage, cost}` and `search(question, system) → {text, grounding}` |
| **Gemini provider** | Built from the supplied `vertex_gemini.py`. Auth: `VERTEX_ACCESS_TOKEN`, else google-auth with application default credentials (works locally and on Cloud Run; no `gcloud` subprocess). Multi-turn `contents` with `functionCall` / `functionResponse` parts, `tools: [{functionDeclarations}]`, thinking level per role, retries on 429/5xx, cost from `usageMetadata`, at most 8 calls at once. Model per role from config |
| **Mock provider** | Replays a script (a JSON list of turns: function calls or text) for a role. Used for tests and for end-to-end runs without Gemini |
| **Agent loop** | `run_agent(role, prompt, initial_context, tools, limits)`: send → run every function call through the registry (the role's allowed tools only) → append results → repeat until the model stops calling tools, a submit tool marks the session done, or a limit is hit (tool calls, tokens, cost, wall time). Each turn is traced. Tool results over 20k characters are refused by the tools themselves (paging), not cut |
| **Roles** | `roles.py`: the tool subset, prompt file, model and thinking level for each role. Adding a role is configuration |
| **Privacy guard** | While "made-up data only" is in force, `llm.allow_real_users = false`: the provider refuses to run unless the run's source is a fixture |

---

## 6. Orchestrator

- **Step registry** (`steps/registry.py`): `Step(name, module, kind: code|llm, modes: {deep, daily}, built: bool)` in the order of 00_SYSTEM §3.1.
- **Run loop:**
  1. Take the lock (F5) and create the Run (`run_id`, mode, limits from `limits.toml`).
  2. Run each step with `ctx`. A step reads and writes run-store artefacts through `ctx.store`. A `StepError` is recorded and the run continues where the specs allow; a `HardFail` stops it.
  3. **The fix loop (00_SYSTEM §3.1):** after steps 8–10, every finding with a HIGH problem goes back to the investigator **once**, in `fix` mode, with the reasons. The revised finding goes through T6, then 8–10 again. A second failure puts it on `didnt_finish` (A8).
  4. **The coverage loop:** step 6 may trigger one investigator re-prompt with the list of gaps.
  5. **Close:** every finding has an end state (sent, held, removed, didn't finish), checked in code (A8). Release the lock.
- **Resuming:** each step records its output's hash; `--from <step>` reruns from that step on stored artefacts (useful in development).
- **Entry points:** the CLI first. A Cloud Run Job (`APP_SERVICE=agent`) later; the trigger is still to be decided.

---

## 7. Steps (nodes)

| Step | Spec | How we build it | Uses | Status |
|---|---|---|---|---|
| **0 Start** | 00_SYSTEM §3, §7 | lock, Run record, limits, placeholder register | F4, F5, F7 | build |
| **1 Run prep** | W2-01 | 1) load from the adapter, check copies (N3 already folds them; report counts); 2) build the masked T1 index; 3) `missing_sources[]` (each source, locked PDFs by hash and sender, no profile, no bureau); 4) the run clock: `data_cutoff` = newest item across sources, capped at `started_at`; freshness; stale at 21 days for SMS and email, 45 for the bureau; 5) CurrentState from rules in `current_state_rules` (account status from N5 accounts and the bureau; closed recently from N8 loans + no-dues documents; ≤2 EMIs left; life changes only where a rule fires; memory lines; data warnings), at most 40 lines, each with source and as-of; 6) prep report | adapter, T1 index, F6 | build |
| **2 Area discovery** | W2-02 | A generic rule engine driven only by `area_rules_v1.json`: lookups 0 → 1 → 2a → bills → 3 → 2b → 4 → word-only additions → end; fact, offer or noise (offer types + fact words); status per area; samples (5, or 10 for unmapped; one per template first); search words; profile join (`in_profile`, `profile_facts[]` from the T2 outline); write `area` back to T1. Output `area_map.json` + trace report | T1, T2, rules | build (rules to come) |
| **3 Who is this about** | not written | Code-only first version: an account owner from N5 accounts (`SELF` / `H1…`) → `holder` / `family`; everything else `unknown`. Written back to T1 `person`; `person_tags` on the AreaMap. Rules go in an asset so the spec can change them | T1, adapter | stub + simple rule |
| **4 Checkers** | not written ("exists, extended") | A `Checker` interface: `run(ctx) → [CheckerFinding]` with `chk:` IDs, triggers for the investigator, and a registry. Existing checkers are ported when we know where they live | T1, T3 | interface + stub |
| **5 Investigator** | interface spec not written | The agent loop with role `investigator`. Context: CurrentState, the T2 outline, the AreaMap, checker findings, `missing_sources`. Tools: T1–T6 + `record_coverage`. Phases 1–4 run as separate sessions (configurable), each starting from the stored findings and coverage, not the previous transcript. Modes: `deep`, `fix` (one finding + reasons), `coverage` (gap list), `changes` (daily). Limits from `limits.toml` | agent loop, T1–T6 | runtime; prompt to come |
| **6 Coverage check** | not written | Every `has_signal` area, `unmapped` with facts and each `partial` area needs a finding, a coverage record or a question. A "checked, nothing" counts only if its query IDs include a label or payee filter for the area or a word from its list (T1 §13). Gaps → one re-prompt → anything still open goes to `didnt_finish` | trace, AreaMap | build |
| **7 Dedupe** | not written | Group by `insight_key`: merge claims and support, keep the deepest `depth`, union `related` and questions, list `merged_from`. A key that matches a message sent in the last 30 days → held (`already_told`) | memory | build |
| **8 Tier 0** | not written | Per-claim code checks: rerun T6's checks on the merged finding; every `calc:` and `ref:` exists and is usable; URLs, phones and app paths only from a cited how-to or T4 passage (T5 H5); eligibility conditions against the user's facts (T4 5b); no unmasked data; `as_of` ≤ cutoff; countdowns recomputed (A6) | T1–T6 | build |
| **9 Auditor** | interface not written | The agent loop with role `auditor`, one session per finding, read-only tools (T1, T2, `t3_get`, `t4_get_ref`, `get_finding`); searches **all** the data, not only what was cited; `submit_verdict` per claim (supported / partly / unsupported, severity HIGH/MED/LOW, reason). Never sees the investigator's transcript (A5) | agent loop | runtime; prompt to come |
| **10 Safety and consistency** | not written | Code rules: a claim that contradicts a CurrentState line (e.g. "overdue" on a loan marked closed); two findings that disagree on the same subject; a user answer overrides on meaning (memory); quoted instruction-like text (A7); sensitive-topic flags. Output: flags + HIGH problems for the fix loop | CurrentState, memory | build |
| **11 Human review** | not written | v1: export a review bundle (per finding: claims, sources, verdicts, flags, as Markdown or HTML + JSON) and import a decisions file (kept / removed + reason code from `review_reasons.json`). A UI later | run store | build (file-based) |
| **12 Ordering** | not written | Rules in config: score by severity, money at stake and how close the deadline is; at most N per day; gap between messages; questions first when they unblock findings; send plan with dates | config | build (simple) |
| **13 Writer** | interface not written | The agent loop with role `writer`, one finding at a time; reads only the finding and what it cites; `submit_message`. Then the Tier 0 text checks again on the message (every number, URL and path must be in the finding or its sources) | agent loop, Tier 0 | runtime; prompt to come |
| **14 Outbox and follow-ups** | not written | An `Outbox` interface: `FileOutbox` (local), `InstinctOutbox` (stub until we know how to write to Instinct). Blocks when placeholders are in use, the finding isn't kept by review, or it's a real user while the privacy guard is on. Recomputes countdowns at send time (A6). Writes memory `messages_sent`. Creates FollowUps from findings with deadlines | memory | file version + stub |
| **15 Close** | 00_SYSTEM §3 | A8 check, cost and tokens per step from the trace, close the run record, feedback hooks per message | trace | build |
| **Daily run** | not written | Hooks only in v1: `mode=daily`, `watermark_from`, T2 `changes`, changes-mode investigator, follow-ups due | — | later |
| **Offline evaluation** | not written | Runs the pipeline on fixtures and scores the findings against the expected planted findings for TEST01; extended to gold sets later | — | later |

---

## 8. The inputs you are providing: a plan for each

When a file arrives:
1. it replaces its placeholder in `assets/`;
2. its schema check runs;
3. its tests run;
4. the placeholder flag clears.

### 8.1 Areas list (`assets/areas.json`)
- **Expected:** a version, and for each area `id`, `name`, `description`, `derived` (true for `unusual_month`, `synthesis`, `praise`) and `required_sources[]` (for example, the credit areas need the bureau).
- **Loader checks:** unique IDs; every area ID used in the rules file, `howto_v1.json` and `domains_v1.json` exists here.
- **Used by:** area discovery (the list and statuses), T6 check 1 (`area` must be on the run's AreaMap), T5 area IDs, coverage.
- **Until it arrives:** a placeholder with the area IDs the specs name (`govt_tax`, `telecom`, `mandates_subscriptions`, `costly_loan`, `gold_loan`, `credit_overdue`, `report_error`, `vehicle_legal`, `scams_fraud`, `savings`, `employer_contributions`, `bank_fees`, `bank_bounces`, `utilities`, `health`, `education`, `rentals`, `trading_platforms`, `rewards`, `account_freeze`, `bank_limits`, `income`, `business_income`, `people_flows`, `due_soon`, `insurance`, `credit_cards`, `unusual_month`, `synthesis`, `praise`).

### 8.2 Area mapping spec + rules (`assets/area_rules_v1.json` + `area_map_reference.py`)
- **Expected sections:** `noise_types`, `msg_type_rows` (lookup 1), `pair_rows` (2a), `bill_rows`, `payee_rows` (3), `sender_type_rows` (2b), `classify_words` per area (lookup 4, 203 words), `word_guide` per area (282 words), `word_only_areas`, `offer_types`, `fact_words`, sample settings.
- **Engine:** a generic, ordered lookup pipeline; each lookup reads only its section. `area_map_reference.py` is used to write comparison tests (same input → same areas).
- **One integration risk: label names.** The rules are keyed on the old pipeline's labels (`entity_type`, `type`, `counterparty_category`), and this repo's N4/N7 labels may use different values. Plan: a label crosswalk in `sources/mappings/facts_v1.toml` translates this repo's values into the rules' vocabulary, and a check lists every label value seen in the data that the crosswalk doesn't cover, so nothing falls into `unmapped` silently. Rules and words stay as reviewed.
- **Tests:** W2-02 tests 5–9 on TEST01 and made-up rows; tests 1, 2, 4 and 8 later on dev users.

### 8.3 Profile warnings (`assets/profile_warnings_v1.json`)
- **Expected:** T2 §8's format (`version`, `warnings[]` with `section`, `text`, `since`, `reviewed_by`).
- **Loader check:** each `section` exists in the profile contract in use. v1.1 section names may differ from profile-v1's, so an unknown section is a load warning, not silently ignored.
- **Used by:** T2 attaches the text to every answer from that section; run prep adds a data-warning line to CurrentState.
- **Tests:** T2 test 6.

### 8.4 Domain lists (`assets/domains_v1.json`)
- **Expected:** `government[]` and `news[]` as domain patterns (`*.gov.in`, `*.nic.in`, `rbi.org.in`, `npci.org.in`, `pfrda.org.in`, `irdai.gov.in`, `sebi.gov.in` …), plus `version` and `reviewed_by`.
- **Used by:** T4 step 7, on the final domain after the page fetch. The match is a suffix match on registered domains.
- **Tests:** a table of domains to expected types; T4 test 8 (an aggregator-only price is `unsure`).

### 8.5 Institution keys (`assets/institution_keys_v1.jsonl`)
- **Expected:** one row per institution: `key`, `names[]` / aliases, `domains[]`, `type` (bank, NBFC, insurer, telecom…).
- **Used by:**
  - T4: a source is `institution` only when its domain belongs to the entity asked about; `price_or_plan` is `found` only from the institution's own site.
  - Optionally T6 and T1: normalise entity spellings for `subject`.
- **Tests:** the made-up questions in T4 tests 4 and 9a, with recorded responses.

---

## 9. Build order

Each milestone ends green on TEST01 and the made-up rows.

| M | Contents | Can run |
|---|---|---|
| **M1** | F1–F9, adapter interface + the TEST01 generator, step registry with 15 stubs, mock provider, CLI | `run --user TEST01 --llm mock` walks every step and writes a run record listing stubs and placeholders |
| **M2** | facts_v1 adapter, masking, T1, T2 | T1/T2 tests; run prep's index |
| **M3** | T3 (new calculators; the legacy ones when `calc.py` arrives), number finder, T6, T5 | T3/T5/T6 tests |
| **M4** | Run prep, area discovery (engine now, rules when they arrive), who is this about (simple), checker interface | prep report, CurrentState, AreaMap on TEST01 |
| **M5** | Gemini provider, agent loop, roles, investigator runtime, runtime tools, T4 with page fetch | the investigator on TEST01 with scripted mock answers, then with Gemini (made-up data is allowed) |
| **M6** | Coverage, dedupe, Tier 0, safety and consistency, the fix and coverage loops | full checking on TEST01 |
| **M7** | Auditor and writer runtimes, review export and import, ordering, file outbox, follow-ups, close | the full deep run, end to end, on TEST01 |
| **Later** | daily run, Instinct outbox, review UI, offline evaluation, dev users once approved | — |

**Suggested split:**
- **Dev A:** adapter → T1 → T2 → run prep → area discovery → T3.
- **Dev B:** foundation → number finder + T6 → T5 → LLM layer → T4 → orchestrator loops.
- **Together:** M6 and M7.

---

## 10. Still open (not blocking M1–M4)

1. The prompts: investigator, auditor, writer, `verify_support`. Interface specs for the investigator, auditor and writer, including limits.
2. Specs for steps 3, 4, 6–14 and the daily run. The rows above are proposals until those exist.
3. `calc.py`, spike code and outputs, test and gold material.
4. Agreement on the runtime tools in §4 (`record_coverage`, `submit_verdict`, `submit_message`, `get_finding`).
5. How a run starts, the Instinct outbox interface, and the memory and lock store in staging.

---

## 11. Build status (21 Dec 2026, branch `agent-v1`, not committed)

Built: foundation · facts_v1 adapter · made-up user TEST01 · T1–T6 · runtime tools · LLM layer (Gemini, mock, agent loop) ·
orchestrator + CLI · steps 0, 1 (W2-01), 2 (W2-02), 3 (simple owner rule), 4 (interface), 5 (investigator runtime), 15 (close).
Steps 6–14 are stubs in place. Tests: `pip install -r requirements-dev.txt; python -m pytest tests/agent` (75 pass, 1 skipped:
needs dev user 13WF). End to end: `python -m smart_human.agent.run --user TEST01 --source facts_v1:<dir> --llm mock --script tests/agent/fixtures/mock_investigator.json`
(make the user with `python -m tests.agent.fixtures.make_test_user <dir>`).

Found while building:
- **W2-01 test 2 contradicts its own stale rule:** 13WF's SMS ends 17 Oct, 18 days before the 4 Nov cut-off, so with the 21-day
  limit SMS is not stale, yet the test expects it flagged. Either the limit or the test changes. TEST01 uses an SMS end of 10 Oct.
- T6 takes the finding as a flat object (no JSON-string form); T3 `inputs` and T5 `entry` stay JSON strings for Gemini.
- IDs never carry full account numbers (an app bill ID did; now last 4 only); the profile snapshot is stored masked and T2
  `changes` masks the current profile before the diff.
- New derived assets (not placeholders): `current_state_rules.json` (W2-01 §3.3–3.4), `person_rules.json` (step 3 first version).
