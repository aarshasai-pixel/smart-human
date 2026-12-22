---
node: Run prep (step 1)
version: v1 (deep run)
status: handed to devs 20 Dec (node 1 closed)
built by: devs · owner: Anvesh · acceptance: Anvesh + Claude
date: 2026-12-20
depends on: 00_SYSTEM_v1.md (§5 shared objects), T1 raw evidence query
---

# W2-01 · Run prep (deep run)

## 1. Purpose

Run prep fixes the time frame and the facts that every later step works from: which data the run may see, how fresh each source is, and what is true about the user right now. It is code only. It finds nothing and judges nothing.

It runs once per run, right after the orchestrator takes the user lock (A9), and before area discovery.

**Not in scope:** deciding which areas exist (area discovery, step 2); deciding whose account or vehicle something is (who is this about, step 3); anything daily-run specific (§9).

## 2. Inputs

| Input | Source |
|---|---|
| `Run` (run_id, user_id, mode=deep, started_at, send slot calendar) | Orchestrator |
| Raw SMS, emails, document text, bureau reports, app records | Data pipeline |
| Profile (v1: current smart-human pipeline output; profile v3 later, see 00_SYSTEM §1) | Profile pipeline |
| User memory (answers, stop-topics) | Memory store |
| Outbox history (messages sent, questions asked) | Instinct outbox |

## 3. Steps

### 3.1 Load and index raw data
- Remove copies first (same sender, same text, within the pipeline's copy window).
- Give every item a stable ID per 00_SYSTEM §5.1 (`sms:`, `email:`, `doc:<hash>#pN`, `bureau:`, `app:`). The same input always gives the same ID.
- Mask before anything leaves this step: phone numbers → `[phone]`; any run of 9+ digits → `…` + last 4 digits.
- Build the T1 index over the masked items.

### 3.2 Check inputs and flag what is missing
The run **always continues** (partial run). Every missing or degraded source is recorded by name.

| Check | If it fails |
|---|---|
| Each source present: SMS, email, bureau, app records, documents | Add `missing_sources[]` entry: source name + "no data" |
| PDFs extracted | Each locked or unreadable PDF listed by file hash and sender in `missing_sources[]` ("locked PDF") |
| Profile present and its version recorded | If absent, run continues on raw data only; flag "no profile" |
| Bureau present | Flag "no bureau report"; no credit-report claims possible this run |

`missing_sources[]` goes into the run record, the CurrentState block (§3.4) and the prep report. The investigator prompt must see it, so it asks the user rather than concludes "nothing there".

### 3.3 Run clock
| Field | Rule |
|---|---|
| `data_cutoff` | Newest item date across **all** sources, capped at `started_at` |
| `send_date` | Next send slot after the run is expected to finish |
| `source_freshness[]` | Per source: newest item date, age in days at `data_cutoff` |
| Stale flag | SMS or email newest item more than **21 days** before `data_cutoff`; bureau report more than **45 days** old |

A stale source gets a warning line ("SMS ends 17 Oct, 18 days before cut-off; absence of SMS after that is not evidence"). All later ages, countdowns and "overdue for N days" are computed against this clock (A6).

*Why:* in the spike the cut-off was first set from the SMS end date (17 Oct), and true email and bureau facts from 2–4 Nov were rejected.

### 3.4 CurrentState block
Facts only, each line with source ID and as-of date. Cap: 40 lines (overflow listed in the prep report).

| Section | Contents |
|---|---|
| Account status | Frozen, closed, dormant, limit cut |
| Loans | Closed recently (no-dues seen) · about to close (≤ 2 EMIs left) |
| Life changes | New job, salary stopped, move, new vehicle (only where data shows it) |
| Already said | Messages sent in the last 30 days (topic + date) · open questions · topics the user asked us not to raise |
| User answers | Word for word, as `user:` IDs; these override inferred facts |
| Data warnings | `missing_sources[]`, stale sources, gaps |

For a new user the "already said" and "user answers" sections are usually empty; they are still emitted, empty.

### 3.5 Prep report
Written to the trace: cut-off, freshness table, item counts per source, copies removed, masking counts, `missing_sources[]`, CurrentState overflow.

## 4. Outputs

| Output | Consumer |
|---|---|
| Updated `Run` (data_cutoff, send_date, source_freshness, missing_sources) | All steps |
| `CurrentState` | Every LLM step (top of prompt); auditor and consistency check |
| T1 index | Investigator, auditor |
| Prep report | Trace, human review |

## 5. Limits
- No LLM calls.
- Target: under 2 minutes per user on the deep run.

## 6. Failure handling
- Only a hard failure stops the run: raw data cannot be read at all, or the user lock is lost. The orchestrator records it in `didnt_finish[]`.
- Anything else is a flag, never a silent skip (A8).

## 7. Acceptance tests
1. Two runs on the same input give identical IDs, CurrentState and prep report.
2. 13WF: `data_cutoff` = 2026-11-04 (not 17 Oct); SMS flagged stale.
3. A loan closed with a no-dues certificate appears under "closed recently".
4. A user with no bureau report: run completes, `missing_sources[]` contains "no bureau report", CurrentState shows it.
5. A locked PDF appears in `missing_sources[]` by file hash and sender.
6. No unmasked phone number or 9+ digit number anywhere in the outputs.

## 8. Decided (20 Dec)
- Stale limits: 21 days for SMS and email, 45 days for the bureau.
- Missing sources: run continues as a partial run; every missing source is flagged by name.

## 9. Deferred to the daily run (separate spec)
`watermark_from` · new items since the watermark by area · changed facts (old → new) · follow-ups due · stale facts to refresh or hedge · big event (new bureau, statement or PDF batch) switches to a deep run.
