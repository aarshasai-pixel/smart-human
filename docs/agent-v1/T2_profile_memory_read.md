# T2 · Profile and memory read: dev handover spec

**Status:** closed 20 Dec 2026, ready to build (v2; replaces the 19 Dec draft) · **Built by:** devs · **Accepted by:** Anvesh + Claude · **Capability:** C2 · **Wave:** 1
**Read first:** `00_SYSTEM_v1.md` (IDs §5.1, CurrentState §5.3, tool conventions §6)
**All examples below use made-up data.**

---

## 1. T2 in one paragraph

T2 lets the investigator, the auditor and the writer read three things: the user's **profile** (the summary the pipeline built), the user's **memory** (what we have said to them and what they have told us) and the run's **current state** (what is true right now). It is **pure code, with no LLM inside it**, and it only reads. The profile is the map; T1 is the territory. The agent looks at T2 for the big picture, then goes to T1 for detail and proof.

```
Investigator / Auditor / Writer (LLM)  ──asks──▶  T2 (code)  ──reads──▶  profile file · memory store · CurrentState
```

## 2. What is expected of it

| T2 must | So that |
|---|---|
| Show which parts of the profile exist and how complete each is | the agent doesn't read "not built" as "nothing there" |
| Give every profile value a **stable ID** | a finding can cite it, and the auditor can open the same value |
| Return values with their as-of date and evidence | no bare numbers (P9) |
| Never cut a section silently; let the agent page or drill into a big one | nothing is lost (the spike lost most of 13WF's loans section) |
| Carry reviewed **warnings** about known-bad sections | the agent checks those against raw data |
| Show what changed since the last run | daily runs talk about what's new |
| Return the user's memory and the current state | the agent doesn't repeat itself or contradict the user |

## 3. Six operations

| Operation | Question it answers | Example |
|---|---|---|
| `profile_outline` | "What's in the profile, and how complete is each part?" | "identity: not built" |
| `profile_section` | "Show me one section (or one part of it)." | "the loans from the credit report" |
| `profile_fact` | "Give me these exact values." | "the overdue amount on loan 0" |
| `changes` | "What changed since the last run?" | "score 708 → 661" |
| `memory` | "What have we said, and what has the user told us?" | "the SBI card is his brother's" |
| `current_state` | "What is true right now?" | "Finagle loan closed on 2 Oct" |

## 4. A worked example, start to finish

Made-up user **TEST01**, a deep run.

**Step 1. What's in the profile?**
```json
profile_outline()
→ {"profile": {"file": "profile_v1.json", "contract": "profile-v1", "built_at": "2026-11-04",
               "window": {"start": "2025-08-01", "end": "2026-10-17"}},
   "sections": [
     {"section": "loans", "status": "partial", "why": ["12 loans from the credit report; SMS repayments not linked"],
      "size": {"chars": 77781, "lists": {"from_credit_report": 12, "from_documents": 3, "findings": 9}},
      "warnings": []},
     {"section": "cashflow", "status": "partial", "why": ["…"], "size": {"chars": 32961},
      "warnings": ["Known errors (24 Nov 2026): totals mix transfers with spending. Check against raw data before citing."]},
     {"section": "identity", "status": "not_built", "why": ["no identity data"], "size": {"chars": 40}, "warnings": []},
     "… 12 more"],
   "query_id": "q:TEST01:0101"}
```
The agent learns three things: identity isn't built (go to T1), cash flow has a known problem (check raw data), and loans is big (page through it).

**Step 2. Read part of a big section.**
```json
profile_section({"section": "loans", "path": "from_credit_report", "offset": 0, "limit": 5})
→ {"section": "loans", "path": "from_credit_report", "total": 12, "offset": 0, "next_offset": 5,
   "items": [
     {"id": "fact:loans.from_credit_report[0]",
      "value": {"lender": "Ram Fincorp", "type": "personal loan", "last4": "4417", "outstanding": 22836,
                "overdue": 22836, "status": "open", "opened": "2026-06-14"}},
     {"id": "fact:loans.from_credit_report[1]",
      "value": {"lender": "IDFC First", "type": "consumer loan", "last4": "2953", "emi": 2595, "overdue": 10399}},
     "… 3 more"],
   "as_of": "2026-10-28", "warnings": [], "query_id": "q:TEST01:0102"}
```

**Step 3. Cite one exact value.**
```json
profile_fact({"fact_ids": ["fact:loans.from_credit_report[0].overdue"]})
→ {"facts": [{"id": "fact:loans.from_credit_report[0].overdue", "value": 22836,
              "section": "loans", "as_of": "2026-10-28", "evidence": ["bureau:EXP-2610/…4417"],
              "section_status": "partial", "warnings": []}],
   "not_found": []}
```
The finding says "₹22,836 overdue to Ram Fincorp" and cites this ID. The auditor opens the same ID and gets the same number.

**Step 4. What do we already know from the user?**
```json
memory({"kinds": ["answers", "messages_sent", "open_questions"]})
→ {"answers": [{"id": "user:A1", "text": "The SBI card is my brother's", "date": "2026-11-07", "question_id": "q:Q3"}],
   "messages_sent": [{"finding_id": "find:R7/4", "insight_key": "costly_loan:overdue:ram_fincorp:2026-10",
                      "sent_at": "2026-11-06T10:02", "read_at": "2026-11-06T12:40"}],
   "open_questions": [{"question_id": "q:Q5", "text": "Is the shop your main income?", "asked_at": "2026-11-08"}]}
```

**Step 5. What's true right now?**
```json
current_state()
→ {"lines": [
     {"text": "Finagle loan closed (no-dues certificate)", "source": "email:TEST01:9a1c", "as_of": "2026-10-02"},
     {"text": "SMS ends 17 Oct, 18 days before the cut-off", "source": "run", "as_of": "2026-11-04"},
     {"text": "Asked: 'Is the shop your main income?' (not answered)", "source": "q:Q5", "as_of": "2026-11-08"}],
   "built_by": "run prep"}
```

**Step 6 (daily run). What changed?**
```json
changes({"since": "previous_run"})
→ {"first_run": false, "from": "profile of 2026-11-04", "to": "profile of 2026-11-11",
   "changed": [{"id": "fact:credit_report.scores[0].score", "old": 708, "new": 661}],
   "added":   [{"id": "fact:loans.from_credit_report[12]", "value": {"lender": "Anytime Rupee", "…": "…"}}],
   "removed": []}
```
On a user's first deep run this returns `{"first_run": true}` and nothing else.

## 5. The profile in v1

- **File:** `runs/smart-human/auto/<user>/profile_v1.json`, contract `profile-v1` (decided 20 Dec; 00_SYSTEM §1). Profile v3 replaces it when v3's N9 meets its exit criteria; T2's interface does not change.
- **15 top-level sections:** `meta`, `coverage`, `identity`, `accounts`, `cashflow`, `income`, `loans`, `cards`, `credit_report`, `obligations`, `events`, `protection`, `savings`, `areas`, `questions`.
- Every section has a `status` (`complete` · `partial` · `no_data` · `not_built`) and a `why` list, then its own content (`items`, `findings`, `months`, `scores`, `from_credit_report` …). Sections are shaped differently; T2 **does not reshape them**.
- **Measured (VALIDATED, 20 Dec):** on 13WF every section is `partial` and `identity` is `not_built`. Largest sections: 13WF loans 77,781 characters, cash flow 32,961; 1Ztq cash flow 26,406, loans 19,548.

## 6. Fact IDs

**Rule:** `fact:<section>.<path>`, where the path walks keys with `.` and list positions with `[n]`.

| Points to | ID |
|---|---|
| a whole section | `fact:loans` |
| a list | `fact:loans.from_credit_report` |
| one item | `fact:loans.from_credit_report[0]` |
| one value | `fact:loans.from_credit_report[0].overdue` |
| a value in a keyed map | `fact:cashflow.months.2026-09.out_total` |

- Deterministic: the same file always gives the same IDs (P12). IDs are only valid within the profile version they came from; `changes` handles moves between versions (§7.4).
- Keys containing `.`, `[` or `]` are written in quotes: `fact:cashflow.months."2026.09"` (none seen in profile-v1; the rule is there so nothing breaks).
- The spike already uses this scheme and resolves it (`build/agent_v2/spike/tools.py`, `resolve_fact`). With v3, T2 uses N9's own fact IDs instead.

## 7. Operations in detail

### 7.1 `profile_outline`
- **Input:** none.
- **Output:** `profile` (file, contract, built_at, window); `sections[]`, each with `section`, `status`, `why[]`, `size` (`chars`, and the length of each top-level list), `warnings[]`; `query_id`. Small enough to sit at the top of the investigator's prompt.

### 7.2 `profile_section`
- **Input:** `section` (required); optional `path` (inside the section, same syntax as fact IDs); optional `offset`, `limit` (default 20, max 100) when the target is a list.
- **Output:** `section`, `path`, the content with an `id` on every list item; for lists `total`, `offset`, `next_offset` (empty when done); `as_of` where the section has one; `section_status`; `warnings[]`; `query_id`.
- **Size rule:** if the requested content is over 12,000 characters, T2 does not return it whole. It returns `too_large: true`, the sub-paths with their sizes and list lengths, and the agent asks again with a `path` or a page. Never a silent cut.

### 7.3 `profile_fact`
- **Input:** `fact_ids[]`, up to 50.
- **Output:** `facts[]`, each with `id`, `value` (as stored), `section`, `as_of` (nearest one on the path or the section), `evidence[]` (any evidence or source IDs stored on the path), `section_status`, `warnings[]`; `not_found[]`.

### 7.4 `changes`
- **Input:** `since`: `previous_run` (default) or a stored profile version.
- **Output:** `first_run` (true when no earlier profile is stored); `from`, `to`; `changed[]` (`id`, `old`, `new`), `added[]`, `removed[]`.
- **Matching list items between versions:** by a per-section key from `profile_keys_v1.json` (for example loans and cards: `lender` + `last4` + `type`), else by the item's full content. An item whose key fields changed shows as removed + added.
- Every profile a run reads is stored with the run (00_SYSTEM §8), so the next run can diff against it.

### 7.5 `memory`
- **Input:** `kinds[]`: `answers` · `messages_sent` · `open_questions` · `follow_ups` · `feedback`.
- **Output:** the records of those kinds, each with its ID:
  - *answers*: the user's words verbatim, date, the question answered (`user:` ID); his answer wins on meaning, the data wins on amounts and dates (decided 24 Nov);
  - *messages_sent*: finding ID, insight key, text shown, sent and read times;
  - *open_questions*: asked, not yet answered;
  - *follow_ups*: FollowUp records (00_SYSTEM §5.8) with status;
  - *feedback*: Useful / Not useful / Not mine or wrong, per message.
- The store is written by the outbox and feedback nodes, never by T2 or an LLM. **Until it exists, T2 returns empty lists** (every v1 user starts empty).

### 7.6 `current_state`
- **Input:** none. **Output:** the CurrentState block run prep built (00_SYSTEM §5.3), unchanged: `lines[]` with `text`, `source`, `as_of`. T2 never builds it.

## 8. Section warnings

A small reviewed file, `build/agent_v2/config/profile_warnings_v1.json`, lists known problems per section. T2 attaches them to every answer from that section.

```json
{"version": 1,
 "warnings": [
   {"section": "cashflow", "text": "Known errors (24 Nov 2026): check against raw data before citing.", "since": "2026-11-24", "reviewed_by": "Anvesh"},
   {"section": "income", "text": "Known errors (24 Nov 2026): check against raw data before citing.", "since": "2026-11-24", "reviewed_by": "Anvesh"}]}
```

- Generic text, never user data. A warning is removed when the problem is fixed.
- The spike hard-coded this note in `profile_outline`; this replaces it with a reviewed file.

## 9. Rules

1. **Read-only.** T2 changes nothing (P7).
2. **Values travel with context:** section, status, as-of date, evidence and warnings wherever the profile has them (P9).
3. **Data cut-off.** Run prep picks a profile whose window ends on or before the run's `data_cutoff`. If `meta.window.profile.end` is after the cut-off, every operation returns `{error: "profile_after_cutoff"}`, and the run continues on raw data with "no usable profile" in `missing_sources[]`. Memory records dated after the cut-off are not returned.
4. **Masked as in T1 (P13):** phone numbers, 9+ digit runs to the last 4, third-party personal names as stable tokens (the same tokens T1 uses for that user). Lender and merchant names are not masked.
5. **Honest status:** a section's `status` and `why` are always returned with its content.
6. **No silent truncation:** totals always shown; big content is paged or drilled into (§7.2).
7. **Stable IDs and order (P12).**
8. **Trace event per call:** operation, input, IDs returned.

## 10. How to build

- Read the profile file once per run; keep it in memory; build the ID index by walking the JSON.
- Store a copy of the profile with the run record, for the next run's `changes`.
- Memory: read the per-user store (design constraint 2, 25 Nov) when it exists; until then return empty lists.
- `current_state`: return what run prep wrote.
- **Reference implementation:** `build/agent_v2/spike/tools.py` (`profile_outline`, `profile_section`, `resolve_fact`). It differs from this spec: `profile_section` returns only a 12,000-character preview of a large section (13WF's 77,781-character loans section came back mostly cut), there is no `path` or paging, no `profile_fact`, `changes`, `memory` or `current_state`, and the warning is hard-coded. Use it as a guide, not as the build.

## 11. Edge cases

| Case | Handling |
|---|---|
| Section not in the file | `status: not_built`, empty content |
| Section `not_built` or `no_data` | returned with its status and `why`; never an error |
| Fact ID not found or bad path | listed in `not_found` |
| Content over 12,000 characters | `too_large: true` + sub-paths and sizes (§7.2) |
| No earlier profile stored | `changes` returns `first_run: true` |
| Memory store missing or empty | empty lists, not an error |
| Profile newer than the cut-off | `profile_after_cutoff` (§9.3) |
| Profile file missing or unreadable | `{error: "no_profile"}`; run prep has flagged "no profile" |

## 12. Acceptance tests

Run on 13WF and 1Ztq and on made-up rows. Never tuned on sealed users.

| # | Test | Pass when |
|---|---|---|
| 1 | `profile_outline` on 13WF | 15 sections; statuses, `why` and list lengths match the file; identity `not_built` |
| 2 | Big section: `profile_section("loans")` on 13WF | `too_large: true` with sub-paths; paging `from_credit_report` 5 at a time returns every item exactly once |
| 3 | `profile_fact` on 10 IDs taken from `profile_section` | every value identical to the file |
| 4 | IDs on a rerun | identical IDs for the same file |
| 5 | Bad IDs (`fact:loans.nope[99]`, `fact:zzz`) | listed in `not_found`; no error for the others |
| 6 | Warnings | cash flow and income answers carry their warning; other sections none |
| 7 | `changes` between two made-up profiles with 3 known edits, one of them a new list item | exactly those 3; the new item shows as added, not as every later item changed |
| 8 | `changes` with no earlier profile | `first_run: true` |
| 9 | `memory` with a seeded answer, sent message and open question (made-up) | each returned with its ID; answer verbatim |
| 10 | `memory` with no store | empty lists |
| 11 | Cut-off before the profile's window end | `profile_after_cutoff` from every profile operation |
| 12 | Masking: a made-up profile with a phone number, a 12-digit account number and a person's name | phone masked, last 4 only, name as the same token T1 gives it |

## 13. Decided (20 Dec 2026)

| # | Decision | Evidence |
|---|---|---|
| D1 | v1 reads `profile_v1.json`; switch to v3 at N9 | the file the spike runs on (00_SYSTEM §1) |
| D2 | Fact IDs from the value's place in the file | the spike already cites and resolves `fact:<section>.<path>` on 13WF |
| D3 | Sections returned as they are, not reshaped | reshaping profile-v1 would be throwaway work once v3 lands |
| D4 | Paging and `path` for big sections | 13WF loans is 77,781 characters; the spike's 12,000-character cut lost most of it |
| D5 | `changes` kept, matched by per-section keys; `first_run` when nothing stored | needed for daily runs; list positions shift between versions |
| D6 | `memory` returns empty until the store exists | every v1 user starts empty; writing belongs to the outbox and feedback nodes |
| D7 | Reviewed per-section warnings file | cash flow and income flagged wrong on 24 Nov; the spike hard-coded the note |

**How much the agent uses T2 (spike, 13WF):** Opus 7 of 146 tool calls (all `profile_section`: credit report, income, obligations, loans, cash flow); Haiku run 2: 4 of 78. The agent leans on raw data (T1); T2 is the map.

## 14. Dependencies and scope

- **Depends on:** the profile file (§5); run prep (CurrentState, cut-off, choosing the profile); the per-user memory store (outbox and feedback nodes); T1's name tokens for masking.
- **Out of scope for v1:** writing to memory from the LLM; editing the profile; reshaping profile-v1 into a standard fact format; cross-user reads.
- **Principles:** P7 (no LLM writes) · P9 (values with context) · P12 (same answer on rerun) · P13 (masked) · A6 (as-of dates kept).
