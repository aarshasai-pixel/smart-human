# T1 · Raw evidence query: dev handover spec

**Status:** closed 20 Dec 2026, ready to build (v2; replaces the 19 Dec draft) · **Built by:** devs · **Accepted by:** Anvesh + Claude · **Capability:** C1 · **Wave:** 1
**Read first:** `00_SYSTEM_v1.md` (IDs §5.1, tool conventions §6)
**All examples below use made-up data.**

---

## 1. T1 in one paragraph

T1 is the agent's only door into a user's raw data: SMS, emails, document pages, credit report records and GoodScore app records. It is **pure code, with no LLM inside it**. The investigator and the auditor (the LLM steps) decide what to ask for; T1 runs the filters and returns exactly what matches, with an ID on every item. The same question on the same data always gives the same answer.

```
Investigator / Auditor (LLM)  ──asks──▶  T1 (code)  ──reads──▶  per-user index of raw items
                               ◀─items, counts, IDs─┘
```

Why it exists: the profile is a summary and loses detail. 46% of the expert insights needed data the profile doesn't hold (telecom, vehicles, insurance reminders, tax, KYC, utilities, scams). T1 is also the auditor's main tool: to check a claim, the auditor searches **all** of the user's data, not only the items the investigator cited.

## 2. What is expected of it

| T1 must | So that |
|---|---|
| Find items by **labels** (sender type, message type, payee, area) and by **words** | the agent can reach any item |
| Show **what is in the data** before the agent knows what to search for (`facets`) | the agent doesn't miss whole topics (the house-tax miss) |
| Always report the **true total**, even when it returns one page | nothing is lost by a cut-off page |
| Count with a **written definition** and return every ID counted | every count in a finding can be checked |
| Never show data after the run's cut-off | no peeking into the future |
| **Mask** personal data in everything it returns | privacy (P13) |
| Return the **same IDs in the same order** on a rerun | reproducible runs (P12) |

## 3. Five operations

| Operation | Question it answers | Example |
|---|---|---|
| `facets` | "What is in here?" | "Which sender types does this user have, and how many messages each?" |
| `search` | "Show me the items that match." | "Telecom messages saying barred or suspended, since Nov" |
| `get` | "Show me these items in full." | "The full text of these 3 messages" |
| `count` | "How many, by this definition?" | "Months in which the Wi-Fi was cut off" |
| `timeline` | "How often, over time?" | "Cut-off messages per month" |

## 4. A worked example, start to finish

Made-up user **TEST01**. The investigator is going through the areas of life.

**Step 1. What's in the data?**
```json
facets({"by": "sender_type"})
→ {"total_items": 16540,
   "by": "sender_type",
   "values": [{"value": "bank", "count": 4493}, {"value": "lender", "count": 3640},
              {"value": "telecom", "count": 1132}, {"value": "utility", "count": 85},
              {"value": "govt_tax", "count": 12}, {"value": "unknown", "count": 565}, "…"],
   "query_id": "q:TEST01:0001"}
```
The investigator sees `govt_tax: 12`, a topic it would not have searched for by words.

**Step 2. Look at those items.**
```json
search({"sender_type": "govt_tax", "sort": "date_desc", "limit": 5})
→ {"total_matched": 12,
   "items": [
     {"id": "sms:TEST01:007731", "source": "sms", "event_date": "2025-10-17", "seen_date": "2025-10-17",
      "sender": "LMCHTX", "sender_type": "govt_tax", "msg_type": "bill_generated",
      "counterparty": null, "area": "unknown", "person": "unknown",
      "text": "Your house bill for House ID …9157 is ₹5,008. Pay online at …",
      "amounts": [{"value": 5008, "role": "bill_amount"}], "truncated": false},
     "… 4 more"],
   "next_cursor": "5", "query_id": "q:TEST01:0002"}
```
The text never says "house tax", so a word search would have missed it. The label filter finds all 12.

**Step 3. Read one in full.**
```json
get({"ids": ["sms:TEST01:007731"]})
→ {"items": [{"id": "sms:TEST01:007731", "…": "…", "text": "<full masked text>"}], "not_found": []}
```

**Step 4. Count, with a definition.**
```json
count({"sender_type": "govt_tax", "msg_type": "bill_generated",
       "definition": "House-tax bills from the municipal body, one per bill amount",
       "distinct_by": "amount"})
→ {"count": 2, "definition": "House-tax bills from the municipal body, one per bill amount",
   "distinct_by": "amount",
   "groups": [{"key": "5008", "ids": ["sms:TEST01:007731", "…"]},
              {"key": "5354", "ids": ["sms:TEST01:008102", "…"]}],
   "ids": ["… all 12 …"], "total_items": 12, "query_id": "q:TEST01:0003"}
```
The finding can now say "2 house-tax bills (₹5,008 and ₹5,354)", and each number points to IDs.

**Step 5. A payee hidden inside a bank's messages.**
```json
facets({"msg_type": "mandate_upcoming", "by": "counterparty"})
→ {"total_items": 324, "by": "counterparty",
   "values": [{"value": "Jar", "count": 255}, {"value": "Navi", "count": 11}, {"value": null, "count": 40}, "…"]}
```
The sender of these messages is a bank, but the payee is Jar (a gold-savings app). Only a payee view shows it.

**Step 6. How often over time.**
```json
timeline({"sender_type": "telecom", "text_any": ["barred", "suspended"], "bucket": "month"})
→ {"total_matched": 14,
   "rows": [{"period": "2025-11", "count": 2, "sum_amount": 2598, "ids_sample": ["sms:TEST01:004512", "…"]},
            {"period": "2025-12", "count": 1, "sum_amount": 1299, "ids_sample": ["…"]}, "…"]}
```

## 5. The item (what every result row looks like)

| Field | Meaning | Example |
|---|---|---|
| `id` | stable ID (00_SYSTEM §5.1) | `sms:TEST01:007731` |
| `source` | `sms` · `email` · `doc` · `bureau` · `app` | `sms` |
| `event_date` | when it happened (or was sent) | `2025-10-17` |
| `seen_date` | when it arrived | `2025-10-17` |
| `sender` | sender ID, or file name for a document | `LMCHTX` |
| `sender_type` | pipeline label for the sender | `govt_tax` |
| `msg_type` | pipeline label for the message | `bill_generated` |
| `entity` | the institution the pipeline resolved | `Lucknow Nagar Nigam` |
| `counterparty` | **the other side of a money message (payee or payer)**, when the pipeline found one | `Jar` |
| `area` | from area discovery; `unknown` until it exists | `govt_tax` |
| `person` | holder · family · unknown, from "who is this about"; `unknown` until it exists | `unknown` |
| `text` | masked; in `search`, the first 600 characters + `truncated: true` | `"Your house bill …"` |
| `amounts[]` | parsed amounts, with their role if known | `[{value: 5008, role: "bill_amount"}]` |
| `text_quality` | `garbled` when N6 flagged the page | — |
| `locked` | true for a locked PDF that was never opened | — |

## 6. Operations in detail

### 6.1 Shared filters (used by `facets`, `search`, `count`, `timeline`)

| Filter | Meaning |
|---|---|
| `sources` | any of `sms`, `email`, `doc`, `bureau`, `app` |
| `sender` | exact sender ID, or a prefix (`JIO`) |
| `sender_type`, `msg_type`, `entity`, `counterparty`, `area`, `person` | exact label values (as `facets` shows them) |
| `date_from`, `date_to` | inclusive, on `event_date` |
| `text_any` | list of words or phrases; matches if any appears |
| `text_all` | list; matches only if all appear |
| `regex` | one pattern, for codes and formats |
| `amount_min`, `amount_max` | on parsed amounts |

`user_id` is set by the runtime, never by the LLM.

### 6.2 `facets` (new in v2)
- **Input:** shared filters, plus `by`: one of `source`, `sender_type`, `msg_type`, `entity`, `counterparty`, `area`, `person`, `month`. Optional `top` (default 30, max 200).
- **Output:** `total_items` (items matching the filters), `values[]` (`value`, `count`), sorted by count, then by value; `other_count` (items in values beyond `top`); `query_id`. Items with no value for `by` appear as `value: null`.

### 6.3 `search`
- **Input:** shared filters, plus `sort` (`date_asc` default · `date_desc`), `limit` (default 50, max 200), `cursor`.
- **Output:** `total_matched` (always the true total), `items[]`, `next_cursor` (empty when done), `query_id`.

### 6.4 `get`
- **Input:** `ids[]`, up to 50.
- **Output:** each item in full (masked), plus for documents the file name, page number and document type; `not_found[]`.

### 6.5 `count`
- **Input:** shared filters, plus a required `definition` (one sentence: what is counted), optional `distinct_by`: `month`, `day`, `sender`, `counterparty`, `amount`, or a regex capture group.
- **Output:** `count`, `definition`, `distinct_by`, `groups[]` (`key`, `ids[]`), `ids[]` of **every** item counted (paged with `cursor` past 500), `total_items`, `query_id`.
- Every count in a finding must come from `count` or a T3 calculator. This fixes the audit's "counting inconsistently" cause (52, 51 and 55 gold loans in one user's messages).

### 6.6 `timeline`
- **Input:** shared filters, plus `bucket`: `day`, `week`, `month`.
- **Output:** `total_matched`, `rows[]` (`period`, `count`, `sum_amount` where amounts are parsed, `ids_sample[]` up to 5), `query_id`.

## 7. Rules

1. **Data cut-off.** No operation ever returns or counts an item dated after the run's `data_cutoff`.
2. **Copies removed.** Items are the pipeline's de-duplicated set: the same SMS captured twice is one item. (The audit's ₹2,970 hospital payment was ₹1,285 + ₹400 with copies counted twice.)
3. **No silent truncation.** `total_matched` / `total_items` are always the real totals. Asking for 50 when 400 match shows "400".
4. **Masking (P13), on everything returned:** account and card numbers to the last 4 digits; phone numbers → `[phone]`; Aadhaar, PAN and similar removed; third-party personal names → stable tokens (`[person 3]`, the same token for the same name within a user). Amounts, dates, merchant and institution names are not masked. Unmasked text never leaves the tool.
5. **Stable IDs and order (P12).** Ties in sorting are broken by `id`.
6. **Read-only.** T1 changes nothing.
7. **Literal search.** Words match as written; no semantic search in v1. Before matching, both the query and the text are lower-cased and every run of spaces, tabs or line breaks becomes one space, so "house\ntax" matches "house tax".
8. **Trace.** Every call logs a trace event: operation, filters, `total`, IDs returned.

## 8. How to build

- **Store:** one index per user and run. A per-user SQLite table with FTS is enough for v1; the interface must not depend on the engine.
- **Sources for v1** (the current smart-human pipeline output, per 00_SYSTEM §1; read-only):

| T1 field | v1 source (per user, `runs/smart-human/auto/<user>/`) |
|---|---|
| items (SMS, email) | `phase0/messages.jsonl` (`msg_id`, `source`, `observed_at`, `sender`, `subject`, `text`) |
| `sender_type`, `msg_type`, `entity`, `counterparty`, `amounts` | `phase2/labelled_messages.jsonl` (`entity_type`, `type`, `entity`, `counterparty`, `amounts`), joined on `msg_id` |
| bureau and app records | `phase0/records_app_bureau.jsonl` |
| document pages | `attachments/text/*.txt` and `v2/text/*.txt`, one item per page (split on form feed) |
| `area`, `person` | written later by area discovery and "who is this about"; `unknown` until then |

  When the agent switches to profile v3, the same fields come from N3 (messages), N4 (labels), N5A (amounts), N6 (documents), N7 (`counterparty`). The interface does not change.
- **Masking:** applied when items are returned, from the user's private identifiers (bureau names, phones, PAN) and a per-user name list.
- **Interface:** exposed to the LLM runtime as tool definitions with these exact field names; the same functions callable from code (Tier 0 uses `get` and `count`).
- **Reference implementation:** `build/agent_v2/spike/tools.py` (`Store`, `raw_search`, `raw_get`, `raw_count`, `raw_timeline`) works on 13WF but differs from this spec: page size 30/100 (spec 50/200), preview 400 characters (spec 600), `get` up to 30 (spec 50), `count` IDs capped at 200 (spec: all, paged), no `facets`, no `counterparty`, `entity`, `area` or `person` filters, no whitespace normalising, no name masking. Use it as a guide, not as the build.

## 9. Edge cases

| Case | Handling |
|---|---|
| Filter matches nothing | `total_matched: 0`, empty list; not an error |
| Bad regex | `{error: "bad_regex", reason}` |
| More than 200 asked | capped at 200; total still true |
| Unknown label value (e.g. `sender_type: "xyz"`) | `total_matched: 0` plus `hint: "not a value in this user's data; see facets"` |
| Hindi, Hinglish or garbled PDF text | returned as is; `text_quality: garbled` when N6 flagged it |
| Locked PDF never opened | not searchable; its existence is an item with `locked: true` |
| An ID from another user | `{error: "not_found"}`; never cross-user |
| Items after the cut-off | invisible to every operation |

## 10. Acceptance tests

Run on 13WF and 1Ztq (development users) and on made-up rows. Never tuned on sealed users.

| # | Test | Pass when |
|---|---|---|
| 1 | ESIC case (0jGg): ESIC sender, `count` with `distinct_by: month` | all 7 months (Dec, Jan, Feb, Mar, Apr, Jul, Aug), not 2 |
| 2 | Duplicate case (1LkC, 9 Sep): payments to the hospital | ₹1,285 and ₹400 once each; never ₹2,970 |
| 3 | 13WF challans: `text_any: ["challan", "e-challan"]` | the challans on 3 vehicles and the 10 Sep police SMS |
| 4 | 13WF Wi-Fi: `timeline` by month, Airtel Black sender, "barred / suspended" | cut-offs in 10 of 13 months |
| 5 | Truncation: a filter matching more than 200 items | true total; paging returns every item exactly once |
| 6 | Masking: results with account numbers, phones and a person's name | last 4 digits only; phones masked; names as stable tokens |
| 7 | Cut-off 1 Aug | no item after 1 Aug in any operation |
| 8 | Rerun the same calls | identical IDs and order |
| 9 | Made-up rows: 20 rows covering each source and filter | every filter returns exactly the expected rows |
| 10 | **13WF house tax:** `facets(by: sender_type)`, then `search(sender_type: govt_tax)` | `govt_tax` listed with 12; the search returns all 12 bills |
| 11 | **13WF Jar:** `facets(msg_type: mandate_upcoming, by: counterparty)` | Jar listed as a payee. **Fails today** (see §11, D3); passes once N7 v3 names payees in mandate messages |
| 12 | Made-up rows: phrase with a line break or double space inside | still matches |
| 13 | `facets` totals | the values' counts plus `other_count` add up to `total_items` |

## 11. Decided (20 Dec 2026)

| # | Decision | Evidence (13WF spike, Opus run) |
|---|---|---|
| D1 | Literal search only in v1; no semantic search | 71 T1 calls, 1 with zero results. Both misses shared by all three runs came from not knowing what to look for, not from word matching |
| D2 | Add `facets` | House tax: 12 messages labelled `govt_tax`; the agent searched an ITR/TDS/PAN regex (177 unrelated hits) and never filtered on the label. A word search for "house tax" finds 0. *That `facets` fixes it in an agent run: NOT TESTED* |
| D3 | Add the `counterparty` field and filter | Jar: 292 messages mention Jar, 274 sent by a bank. Today's pipeline names Jar as the payee on only **17 of 292** (FAILS TODAY). Payee coverage on messages with an amount: 76% (13WF), 78% (1Ztq), correctness not measured. N7 v3 must fix payees in mandate notices |
| D4 | Normalise case and spacing before matching | made-up test 12 |
| D5 | Keep the `area` and `person` filters; `unknown` until their nodes exist | — |
| D6 | Emails stay whole items, not split into paragraphs | `get` returns the full text; no need seen in the spike |

## 12. Dependencies and scope

- **Depends on:** the current pipeline outputs listed in §8 (v1); area discovery and "who is this about" for `area` and `person`; N7 v3 for good payees.
- **Out of scope for v1:** semantic or vector search; cross-user search; image understanding beyond N6 text; the LLM writing or tagging items.
- **Principles:** P1 (one tool for all raw access) · P8 (no silent truncation; copies removed) · P9 (every item has an ID) · P12 (same answer on rerun) · P13 (masked) · A4 · A7.

## 13. Notes for other nodes (not T1's job)

Keywords must be sharp, but T1 stays literal. Sharpness comes from three other places:
- **Investigator (node 6):** phase 1 opens with `facets`; search by labels and payees first, words second.
- **Area discovery (node 5):** each area carries a short reviewed word list (e.g. govt_tax: "house tax", "property tax", "nagar nigam", "jal kar") shown in the area brief. Generic words only, never a user's data. A word that would have caught a miss is added through review.
- **Coverage check (node 7):** a "checked, nothing" is accepted only if its searches include a label or payee filter for that area or the area's word list; otherwise one re-prompt.
- **N7 v3 (profile):** every money message, mandate notices included, gets its true payee.
