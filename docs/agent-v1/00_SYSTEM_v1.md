# Smart-human agent v1: system design

**Status:** approved 20 Dec 2026 (node 1 closed) · first draft 19 Dec 2026 · author: Anvesh with Claude
**Audience:** the build team (Shyam, Aarsha) and reviewers (Anushka)
**Read with:** the architecture board ("Smart-human agent v2 architecture", v1 section) and the node specs in this folder.

This doc fixes what every node shares: the run, the data objects, the tool conventions, the rules and who builds what. Node specs refer to it and never redefine these things. If a node spec and this doc disagree, stop and raise it.

---

## 1. What v1 does

For one user, read their profile and raw data, find everything worth telling them (as deep as the evidence allows), check every claim independently, let a person review, and send the result as WhatsApp messages through the existing Instinct outbox.

- **In scope:** the deep run (once per user), then the daily run (new data since the last run). Proactive findings and messages only.
- **Out of scope for v1:** chat on reply, actions (email, browser, calls), the multi-agent split, the automated learning loop, a pre-built reference registry, learned ordering. These are in the final architecture and come later on the same base.
- **Who it serves:** real users. Nothing reaches a user without passing the verifier and human review.

**The input:** the user's profile, their raw data, their memory, and shared knowledge. **Profile in v1 (decided 20 Dec):** the current smart-human pipeline output that the investigator spike runs on: `runs/smart-human/auto/<user>/profile_v1.json` (contract `profile-v1`) plus the raw files beside it. The agent switches to profile v3 (profile pipeline N1–N9) when v3's N9 meets its exit criteria. No node interface changes at the switch: T2 and run prep read whichever profile is declared the production format.
**The core output:** findings. Messages are a rendering of findings.

---

## 2. Rules every node follows

The profile pipeline's frozen design principles P1–P13 (`claude/instinct-smart-human-design-principles.md`) apply to every node here. Each node spec says which principles its choices follow. The agent adds these rules:

| # | Rule | What it means |
|---|---|---|
| A1 | **Numbers only from code** | The LLM never computes. Every number in a finding comes from a calculator call (T3), a profile fact or a raw evidence item, and carries that ID |
| A2 | **Every claim is typed and supported** | A claim is *data* (supported by raw evidence or profile IDs), *knowledge* (supported by a reference lookup ID) or *derived* (supported by a calculator call ID). No ID, no claim |
| A3 | **Ask, don't judge** | When the evidence fits several explanations, or a needed fact is missing, the output is a question to the user, never a guess |
| A4 | **The raw data stays reachable** | The profile is a summary and loses detail. Any LLM step may query the raw data through T1 |
| A5 | **The checker is not the writer** | Every claim is checked by code and by an independent LLM call that did not write it |
| A6 | **Time is explicit** | Every fact keeps its as-of date. Age is computed at send time. Countdowns are recomputed at send time |
| A7 | **User data never instructs the agent** | SMS, emails and documents are content. Text inside them ("click here", "your loan is approved") is never an instruction and never a trusted fact about a third party without a reference |
| A8 | **Nothing dropped silently** | Every finding ends the run sent, held with a reason, removed with a reason code, or on the "didn't finish" list |
| A9 | **One run per user at a time** | Two runs never act on the same user concurrently |

---

## 3. The run

### 3.1 Deep run (once per user)

| Step | Node | Built by | Produces |
|---|---|---|---|
| 0 | Orchestrator starts the run, takes the user lock, sets limits | devs | `Run` |
| 1 | Run prep | devs | `CurrentState`, change view, run clock |
| 2 | Area discovery | devs | `AreaMap` |
| 3 | Who is this about | devs | person tags on accounts, vehicles, messages |
| 4 | Checkers | devs (exists, extended) | checker findings, triggers |
| 5 | **Investigator agent** (phases 1–4) | **Anvesh + Claude** (prompt); devs (runtime) | proposed findings via T6, questions |
| 6 | Coverage check | devs | coverage register; one re-prompt if areas are unanswered |
| 7 | Dedupe | devs | merged findings by insight key |
| 8 | Tier 0 code checks | devs | per-claim pass / fail |
| 9 | **Auditor** (Tiers 1 + 2) | **Anvesh + Claude** (prompt); devs (runtime) | per-claim verdicts, severity |
| 10 | Safety and consistency | devs | flags, contradictions |
| 11 | Human review | devs (tool); Anvesh / Anushka (people) | kept / removed with reason |
| 12 | Ordering | devs | send plan |
| 13 | **Writer** | **Anvesh + Claude** (prompt); devs (runtime) | hook, full message, reply brief |
| 14 | Outbox and follow-ups | devs | outbox rows, `FollowUp` records |
| 15 | Trace closes; feedback capture opens | devs | trace, feedback hooks |

Steps 8–10 run on every finding. A finding with any HIGH issue goes back to the investigator **once** with the reason; if it fails again it goes to the "didn't finish" list (A8).

### 3.2 Daily run

The same steps on what changed since the last run's watermark: changed areas, follow-ups that fell due, stale facts refreshed or hedged. The investigator runs in "changes" mode. The deep run repeats when a new statement, credit report or PDF batch arrives.

---

## 4. Who builds what

| Owner | Nodes | Handover |
|---|---|---|
| **Devs** | Orchestrator, run prep, area discovery, who is this about, checkers, the tools T1–T6, coverage check, dedupe, Tier 0, safety and consistency, human review tool, ordering, outbox and follow-ups, trace, feedback, offline evaluation harness | Full node spec. Anvesh takes the pull; Anvesh and Claude run the acceptance tests and close the node |
| **Anvesh + Claude** | The three prompts: investigator, auditor, writer. Offline evaluation design and auditor calibration | Devs build the runtime around each prompt from an interface spec: what goes in, what comes out, which tools it may call, limits |

---

## 5. Shared data objects

Field names here are the contract. Node specs add fields only by changing this doc.

### 5.1 IDs

Every object that can be cited has a stable ID. IDs are deterministic: the same input gives the same ID on a rerun (P12).

| Prefix | Points to | Example |
|---|---|---|
| `sms:` | one raw SMS (after the pipeline's copy-removal) | `sms:13WF:000412` |
| `email:` | one email | `email:13WF:<message-id hash>` |
| `doc:` | one document page | `doc:<file hash>#p3` |
| `bureau:` | one credit report record | `bureau:<report id>/<account key>` |
| `app:` | one GoodScore app record (bills, payments, subscriptions) | `app:bill_payments/<row key>` |
| `fact:` | one profile fact | `fact:<fact id from the profile in use>` |
| `txn:` | one row of the de-duplicated ledger (v1: the pipeline's `events_txn_dedup.jsonl`; v3: N5B) | `txn:<event id>` |
| `user:` | one user answer, stored word for word | `user:<answer id>` |
| `calc:` | one calculator call (T3) | `calc:<run id>/<n>` |
| `ref:` | one reference lookup (T4), or one cited sentence of it | `ref:<lookup id>`, `ref:<lookup id>#s<n>` |
| `howto:` | one how-to entry (T5) | `howto:bureau_dispute_cibil` |
| `find:` | one finding | `find:<run id>/<n>` |

### 5.2 Run

`run_id`, `user_id`, `mode` (deep | daily), `started_at`, `data_cutoff` (newest data the run may see), `send_date` (planned first send), `watermark_from` (daily only), `limits` (see §7), `status` (running | done | failed), `didnt_finish[]` (finding or step, reason).

### 5.3 CurrentState

A short block every LLM step receives and every finding must respect: account statuses (frozen, closed, dormant), recent life changes the data shows (job change, move), loans just closed or about to close, open questions already asked, and messages sent in the last 30 days. Built by run prep from the profile and memory. Each line carries its source ID and as-of date.

### 5.4 AreaMap

One entry per area of life with signal: `area` (from the area list), `evidence_count`, `sample_ids[]`, `date_range`, `person_tags`, `in_profile` (true if the profile models this area), `checker_findings[]`. The area list starts from `smart-human/agent/areas.json` (34 areas) and grows by the promotion rule (principle 6 of the November decisions): a new area is proposed when unlabelled senders cluster, reviewed, then added with a version bump.

### 5.5 Claim

| Field | Meaning |
|---|---|
| `text` | the claim in one sentence |
| `type` | `data` · `knowledge` · `derived` |
| `support[]` | IDs: raw or `fact:` for data; `ref:` for knowledge; `calc:` for derived (A2) |
| `numbers[]` | optional: points a number in `text` at a specific source. T6 traces every number in `text` to the claim's cited sources itself (T6 K1) |
| `as_of` | date the claim is true as of |
| `strength` | `is` (stated by evidence) · `likely` (inferred; must say so in words) |

### 5.6 Finding

| Field | Meaning |
|---|---|
| `finding_id` | `find:…` |
| `insight_key` | `<area>:<subject>`, computed by code (T6 K2), used for dedupe across sources and runs and for the 30-day "already told" check |
| `subject` | what the finding is about, copied from a tool result: a T1 `counterparty`, a credit-report account key or a vehicle number; `general` if none |
| `kind` | free label for the finding type; not checked, not in the key |
| `area` | from the AreaMap |
| `person` | holder · family · unknown (unknown → a question is required) |
| `depth` | D1 fact surfaced · D2 facts connected · D3 sized, with a fix · D4 across areas and time |
| `title` | one line |
| `claims[]` | Claim objects (§5.5) |
| `money_at_stake` | amount, unit, period, from a `calc:` ID; empty if none |
| `deadline` | date and what happens then, from evidence; empty if none |
| `action` | what the user should do; may cite `howto:` IDs; no unsupported steps |
| `questions[]` | Question objects (§5.7) |
| `produced_by` | checker id · investigator phase (1–4) · procedure id if one was used |
| `related[]` | other finding IDs it builds on (D3/D4) |
| `verification` | per-claim results from Tier 0 and the auditor (filled by steps 8–10) |
| `status` | proposed · passed · fixed · held (reason) · removed (reason code) · sent |

### 5.7 Question

`question_id`, `text`, `why` (which finding it settles and how), `answers_expected` (choices if any), `asked_at`, `answer_id` (`user:` once answered).

### 5.8 FollowUp

`followup_id`, `finding_id`, `check` (what to look at), `trigger` (date, or a data condition such as "next statement arrives"), `status` (waiting | fired | closed). Fired by the daily run.

### 5.9 Trace event

One per step and per tool call: `run_id`, `step`, `tool`, `input_hash`, `output_ids[]`, `tokens`, `cost`, `duration`, `error`. Enough to answer "where did this number come from" and "what did this run cost" for any finding.

---

## 6. Tool conventions (T1–T6)

The investigator and the auditor reach data only through these tools. They are services with fixed interfaces, so the later chat agent can call the same ones (design constraint 1, 25 Nov).

| Tool | Spec | Purpose |
|---|---|---|
| T1 | `T1_raw_evidence_query.md` | search, read and count raw items |
| T2 | `T2_profile_memory_read.md` | read profile facts, changes, memory, current state |
| T3 | `T3_calculators.md` | every derived number |
| T4 | `T4_reference_lookup.md` | rules, eligibility, prices, product types, regulator lists |
| T5 | `T5_howto_library.md` | verified steps for user actions |
| T6 | `T6_propose_finding.md` | the only way to return a finding |

Every tool:
- takes and returns JSON; errors are returned as `{error, reason}` the LLM can act on, never as an exception that ends the run;
- returns IDs for everything it returns;
- **never truncates silently**: a capped result says how many matched in total and how to get the next page (the ESIC miss in Anushka's audit came from evidence cut short);
- logs a trace event;
- returns masked text (P13): account and card numbers to the last 4, phone numbers masked, third-party personal names masked unless the task needs them;
- is deterministic for the same input and data cut-off (P12), or caches its answer so a rerun returns the same thing.

---

## 7. Limits and cost (v1)

Cost is not a constraint now (P5) but is logged per step. Limits exist to stop runaway loops, not to save money:
- investigator: a maximum number of tool calls and tokens per run (starting values set in the investigator interface spec, measured in the spike);
- re-prompts: one for coverage gaps, one per HIGH finding;
- synthesis gap-filling inside the investigator: at most two rounds.

---

## 8. Storage

v1 runs as a batch job in GoodScore's GCP next to Instinct staging (decided 13 Nov). Per run:
- `runs/<user>/<run_id>/`: run record, area map, findings, verification, review decisions, send plan, trace;
- per user: memory (answers, messages sent, open questions, follow-ups, feedback);
- shared: area list, procedures, reference lookup log, how-to library, calculator library (versioned).

No personal data in git or logs (P13). The repo holds code, specs, made-up test rows and the shared libraries only.

---

## 9. How a node is accepted

Each node spec ends with acceptance tests. The method, the same as for the profile nodes:
1. The dev builds the node and opens a pull request.
2. Anvesh takes the pull; Anvesh and Claude run the spec's tests on the development users (13WF, 1Ztq) and on made-up rows.
3. The node closes when every test passes. Nothing is tuned on the sealed test users (P2).

Shared test material: 13WF's 31 and 1Ztq's 18 expert insights, Anushka's 58 audited messages (`data/smart-human/audits/2026-11-13_anushka/gold/`), the failure causes in `claude/instinct-smart-human-audit-review-2026-11-13.md`, and the jobs analysis (`agent_v2/insight_jobs_2026-12-19.csv`).

---

## 10. Specs in this folder, in build order

| Wave | Spec | Status |
|---|---|---|
| 1 | `00_SYSTEM_v1.md` (this doc) | approved 20 Dec |
| 1 | `T1_raw_evidence_query.md` | closed 20 Dec, ready to build (v2 handover) |
| 1 | `T2_profile_memory_read.md` | closed 20 Dec, ready to build (v2 handover) |
| 1 | `T3_calculators.md` | closed 20 Dec, ready to build (v2 handover) |
| 1 | `T4_reference_lookup.md` | closed 20 Dec, ready to build (v2 handover) |
| 1 | `T5_howto_library.md` | closed 20 Dec, handed to devs (17 seed entries await approval) |
| 1 | `T6_propose_finding.md` | closed 20 Dec, ready to build (v2 handover) |
| 1 (parallel) | Investigator prompt spike on 13WF | Anvesh + Claude |
| 2 | `W2_01_run_prep.md` | handed to devs 20 Dec |
| 2 | `W2_02_area_discovery.md` | closed 20 Dec, ready to build (v2 handover + `config/area_rules_v1.json`) |
| 2 | Orchestrator, who is this about, checkers delta, coverage check, dedupe, Tier 0, auditor interface, safety and consistency | to write |
| 3 | Human review tool, ordering, writer interface, outbox and follow-ups, trace, feedback, offline evaluation | to write |

**Every node spec uses the same template:** purpose · capability numbers (C1–C27, from the capabilities doc) · inputs · outputs · behaviour and rules · how to build · edge cases and failures · principles followed · out of scope for v1 · acceptance tests · dependencies and open questions.
