# T6 · propose_finding

**Status:** v2 handover · 20 Dec 2026 · closed, handed to devs · **Built by:** devs · **Capability:** part of C7, C14, C16 · **Wave:** 1
**Read first:** `00_SYSTEM_v1.md` (Finding §5.6, Claim §5.5, rules A1–A3)
**Replaces:** the 19 Dec draft. Measured on all spike findings with `agent_v2/spike/t6_offline.py` (no LLM, no network).

---

## 1. What T6 is, in one example

The investigator proposes: *"Two short loans cost you ₹22,596 in fees and interest."* It cites four calculator results, one per loan. None of them says ₹22,596. The model added them up itself.

T6 answers: `rejected · claim 1: ₹22,596 is not in any cited source. Use calc "sum" and cite its result.`
The investigator calls the calculator, cites `calc:31`, and proposes again. Accepted.

(This is a real case from the Opus spike run, find:18.)

**T6 is pure code.** It is the only way a finding enters the run. It accepts or rejects; it never edits. It runs only checks that are **exact** (code can say yes or no) and that the investigator **can fix right away**. Judgment checks live later: Tier 0 (step 8), the auditor (step 9), safety and consistency (step 10).

## 2. Why: what the spike showed

All spike runs on 13WF (Haiku and Opus, 61 findings). The spike's T6 checked only the numbers the model chose to list.

| Measurement (Opus run, 24 findings) | Result | Tag |
|---|---|---|
| ₹ amounts and % in claims not listed in `numbers[]` | 33 of 105 | VALIDATED |
| Same issue in two runs getting the same key | 1 of 3 (key built from the title) | VALIDATED |
| Finding with an area not on the list (`insurance_expiry`) | 1 (also in a Haiku run) | VALIDATED |
| Rejected calls per run with the spike's checks | about 2 | VALIDATED |

## 3. Decisions (agreed 20 Dec)

| # | Decision | Data |
|---|---|---|
| **K1** | **Code traces every number.** For each ₹ amount, % and count in a claim's text, T6 looks for it in the claim's own cited sources. Reject only if it is in none of them. `numbers[]` becomes optional: the model uses it only to point a number at a specific source. | Tried both ways on the spike findings. **"Model must list every number":** 13 of 24 Opus findings rejected, almost all for numbers that *were* in the cited sources: busywork, and retry loops. **"Code traces it":** 5 of 24 rejected. About 4 are real: a gap in days the model worked out itself, a total it added up itself, a threshold not in the count it cited, and the unknown area. About 1 is the number finder misreading. Haiku: 5 of 20 and 3 of 9. |
| **K2** | **The key is area : subject**, with no month and no words from the title. `subject` is a value the investigator copies from a tool result: a T1 `counterparty`, a credit-report account key (`bureau:` record), or a vehicle number. T6 checks the value exists in the user's data. With none, the subject is `general`. | Title-based keys: 1 of 3 shared issues matched across runs. I also tried "the most-cited sender": 2 of 3 matched, but it picked the wrong sender in a Haiku run (a salary bank instead of the lender). It also put **personal email addresses into keys**, so it was dropped. The month differed between runs for the same issue (Oct vs Nov), so it is dropped too. "Already told him" uses the key plus the 30-day window instead. **The subject approach is NOT TESTED** (it needs T1's `counterparty`; test 12). |
| **K3** | **Only exact checks in T6.** Cause words move to the auditor. Unmasked names are fixed at the source (T1/T2 masking), with Tier 0 as the last check. URLs and app paths go to Tier 0 (as T5 says). Contradicting the current state goes to safety and consistency. | Each rule lives in one place (P1). Fuzzy checks in a tool the model calls cause loops: Haiku looped on a strict schema in the T4 replay. |
| **K4** | **Finding type (`kind`) is a free label**, not checked and not in the key. | 15 different types in 24 findings. Leaving type out of the key means two findings on the same loan in the same area merge: one message per loan. |

## 4. Input

A Finding (§5.6) without the fields code fills (`finding_id`, `insight_key`, `verification`, `status`).

- **Required:** `area`, `subject`, `person`, `depth`, `title`, `claims[]` (at least one), `produced_by`.
- **Optional:** `kind`, `action`, `money_at_stake`, `deadline`, `questions[]`, `related[]`.

Each claim has `text`, `type`, `support[]`, `as_of`, `strength`, and optionally `numbers[]` (`{value, source}`).

## 5. Output

- **Accepted:** `{status: "proposed", finding_id, insight_key, warnings[]}`
- **Rejected:** `{status: "rejected", problems[]}`. Each problem names the claim or field, what is wrong, and what fixes it, in plain words.
- **Limit reached:** `{status: "rejected", problems: ["limit_reached"]}`. The orchestrator puts the finding on the "didn't finish" list (A8).

## 6. The 8 checks (all exact)

| # | Check | Rejects when | Example from the spike |
|---|---|---|---|
| 1 | Fields and allowed values | a required field is missing; `area` not on the run's area map; `person` or `depth` not allowed | area `insurance_expiry` |
| 2 | IDs exist, right kind | a cited ID doesn't exist for this user and run; data claim without raw/`fact:`/`txn:`/`chk:` support; knowledge without `ref:`; derived without `calc:`/`count:` | — |
| 3 | **Every number traced** (K1) | a ₹ amount, % or count in the text is in none of the claim's cited sources | ₹22,596 summed by hand; "16 days later" worked out by hand |
| 4 | Money at stake | `money_at_stake` not from a `calc:` result | "save ₹X" typed by the model |
| 5 | Knowledge is supported | a knowledge claim cites a `ref:` that is `not_found` or `conflicting`, or not a supported sentence (`ref:<id>#s<n>`, per T4) | — |
| 6 | Person unknown | `person: unknown` and no question | — |
| 7 | Time | a claim's `as_of` is missing or after the data cut-off | 3 times in the spike |
| 8 | How-to approved | a cited `howto:` id is a draft or retired (T5) | — |
| + | Subject exists (K2) | `subject` is not a value present in the user's data | — |

**How check 3 finds numbers:**
- **What counts:** ₹ amounts (including "lakh" and "k"), percentages, counts written as a number or a word ("3 EMIs", "seven months", "twice").
- **Skipped:** years, dates (checked through `as_of`), account and card last-4s, vehicle and policy numbers.
- **Matching:** within 0.5, in the formats the source uses ("Rs.8104.00", "₹8,104", "8104"). A percentage also matches its fraction in a calculator result (36% = 0.36). Lakh in the source is read as ×100,000.
- **Where it looks:** the cited item's text, a `fact:` value, a checker finding, or the whole `calc:`/`count:` record (inputs and result).
- **Reuse the profile pipeline's amount and date parsers (N5).**

## 7. Warnings (accepted, flagged for the auditor)

- A count of 10 or less that was traced only to raw text, not to a `count:` or `calc:`. A small number can appear in a long email by chance (the Opus run had 6 counts traced only to raw text).
- D3 or D4 with no `calc:` anywhere.
- No deadline and no money at stake.
- `kind` is empty.
- The key matches a message sent in the last 30 days.

## 8. Behaviour rules

1. **Code computes the key** (P10): `insight_key = <area>:<subject>`, with the subject normalised (lower case, spaces and punctuation removed). Same issue, same key, across sources and runs.
2. **Never edits the finding** (P7).
3. **Every call is traced**, rejections too, with the check number. That tells us which rules the model breaks most (P11).
4. **Questions are first-class** (A3). A finding may be one data claim plus a question.
5. **Several findings with the same key in one run are accepted.** Dedupe (step 7) merges them.

## 9. How to build

- A JSON schema check for structure, then one small function per check, each with its own unit tests.
- A shared number finder (check 3) with tests for the skip cases. It is the piece most likely to cause wrong rejections.
- `subject` lookup: an index of the user's counterparties (from T1), credit-report account keys and vehicle numbers, built once per run.
- Problems in plain words the model can act on: *"claim 2: ₹1,000 is not in count:7 or the two SMS. If it is the count's threshold, put it in the count's definition."*

## 10. Acceptance tests

| # | Proposed finding | Pass when |
|---|---|---|
| 1 | The ₹22,596 total over four calcs, no sum calc (spike find:18) | rejected by check 3; accepted after citing a `sum` calc |
| 2 | "the new loan followed 16 days later", no `days_between` calc (spike find:2) | rejected by check 3 |
| 3 | Area `insurance_expiry` | rejected by check 1 |
| 4 | Claim says "₹8,104"; cited SMS says "Rs.8104.00" | accepted |
| 5 | Claim says "36%"; cited calc result holds 0.36 | accepted |
| 6 | Claim says "₹2 lakh"; cited reference says "2,00,000" | accepted |
| 7 | Claim mentions "loan …2953 EMI", "October 2026", "UP32…8511" | none of these is treated as a number to trace |
| 8 | 1LkC hospital payment as ₹2,970 citing SMS with ₹1,285 and ₹400 (audit) | rejected by check 3 |
| 9 | "Save ₹X by closing early" with money typed, not from a calc (0jGg audit) | rejected by check 4 |
| 10 | Vehicle finding, `person: unknown`, no question | rejected by check 6 |
| 11 | Re-run the replay on the Opus spike findings | rejects only find:2, find:3, find:11, find:18 and the `insurance_expiry` finding, or fewer if the number finder improves; no new rejections |
| 12 | Two runs on 13WF with the same tools, after T1 ships `counterparty` | the IDFC loan, the Ram Fincorp loan and the Anytime Rupee loan each get the same key in both runs |
| 13 | `subject` not in the user's data | rejected |
| 14 | Unit tests for every check on made-up findings | pass |

## 11. Principles followed

P1 (each rule in one place) · P4 (every rejection says what fixes it) · P6 · P7 · P9 (every number traced) · P10 (key decided once, in code) · P11 (rule hits logged) · P13 (no personal data in keys) · A1–A3, A6.

## 12. Dependencies and open items

**Depends on:** T1 (IDs, `count`, `counterparty`), T2 (facts), T3 (`calc:`), T4 (`ref:` sentence status), T5 (approved entries), N5 parsers.

**Moved out of T6 (owners to note):**
- **Auditor:** cause words ("because", "kyunki").
- **T1/T2:** mask third-party names at the source. One full name reached a spike finding. Email sender fields can hold personal addresses.
- **Tier 0:** URLs and app paths.
- **Safety and consistency:** current-state contradictions.

**Open:** test 12 runs once T1 is built.
