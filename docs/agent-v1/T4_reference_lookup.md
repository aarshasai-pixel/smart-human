# T4 · Reference lookup: dev handover spec

**Status:** closed 20 Dec 2026, ready to build (v2; replaces the 19 Dec draft) · **Built by:** devs (tool, checks, cache); the lookup prompt is owned by Anvesh + Claude · **Accepted by:** Anvesh + Claude · **Capability:** C12 · **Wave:** 1
**Read first:** `00_SYSTEM_v1.md` (rules A2, A7; IDs §5.1), `T6_propose_finding.md`
**Examples use made-up data unless marked as measured.**

---

## 1. T4 in one paragraph

T4 answers **outside-knowledge questions with citations**: rules, scheme terms, eligibility, current prices and plans, what a company is. Every *knowledge* claim in a finding cites a T4 sentence (A2). Unlike T1–T3, T4 uses an LLM: the model searches the web and answers in plain sentences, and the **API itself** attaches to each sentence the source URL, title and the quoted text it came from. Code then decides what counts: a sentence is a usable fact only if its citation came from the actual search results, its numbers appear in the quoted text, and (when a finding uses it) a support check confirms the quote really says it. The status (`found` / `unsure` / `not_found`) is set by code from source rules, never by the model.

**Why:** outside knowledge was needed in 48% of the expert insights and in 28 of 33 D3s; facts written from memory caused up to 43% of the issues in Anushka's audit (a ULIP called a savings plan, SBI's ₹50,000 gold-loan minimum missed, Airtel's "cheapest plan" wrong). In the spike (13WF), T4 returned 1 usable answer out of 9 and captured 0 citations: the code asked for JSON, which switched the API's citations off, and then lost 5 real answers to parsing.

## 2. What is expected of it

| T4 must | So that |
|---|---|
| Return every fact as a sentence with the API-attached URL, title and quoted text | every knowledge claim can be checked against its source |
| Accept a citation only if its URL was in this lookup's search results | no invented sources |
| Accept a sentence only if its numbers appear in its quoted text | no misquoted figures |
| Check, for each sentence a finding uses, that the quote supports it | a true quote can't carry a false paraphrase |
| Set the status by code, from the kind of question and the type of source | "found" always means an official source said it |
| Never send personal data in a question | privacy (P13, A7) |
| Give the same answer to the same question until it expires | reproducible runs (P12); the cache becomes the v2 registry |

## 3. A worked example

The investigator needs the PMJJBY terms.

**Step 1. The lookup.**
```json
lookup({"question": "What is the PMJJBY life cover, annual premium and age limit?", "kind": "eligibility",
        "entity": "PMJJBY", "need": "check whether the user's ₹436 debit is the PMJJBY premium"})
```

**Step 2. What the API returns (simplified):** text blocks, each with citations attached by the API.
```
"PMJJBY offers one-year term life cover of ₹2.00 lakh to subscribers aged 18 to 50."
   citations: [{url: "https://jansuraksha.gov.in/…", title: "PMJJBY", cited_text: "…life cover of Rs. 2.00 lakh … age group of 18 to 50 years…"}]
"The premium is ₹436 per year, auto-debited from the bank account."
   citations: [{url: "https://financialservices.gov.in/…", cited_text: "premium payable is Rs.436/- per annum per subscriber…"}]
"This summary is from a secondary site."          (no citation: never a fact)
```

**Step 3. What T4 returns.**
```json
{"ref_id": "ref:R1/3", "status": "found", "kind": "eligibility",
 "summary": "PMJJBY: ₹2 lakh one-year life cover for ages 18–50; premium ₹436 a year.",
 "sentences": [
   {"sid": "ref:R1/3#s1", "text": "PMJJBY offers one-year term life cover of ₹2.00 lakh to subscribers aged 18 to 50.",
    "citations": [{"url": "https://jansuraksha.gov.in/…", "title": "PMJJBY", "cited_text": "…", "source_type": "government",
                   "in_results": true}], "numbers_ok": true, "usable": true},
   {"sid": "ref:R1/3#s2", "text": "The premium is ₹436 per year, auto-debited from the bank account.", "…": "…", "usable": true}],
 "unusable": [{"text": "This summary is from a secondary site.", "reason": "no citation"}],
 "queries": ["PMJJBY premium cover age limit"], "fetched_at": "2026-11-05T10:02:00+05:30", "valid_until": "2027-05-04",
 "model": "claude-sonnet-5-5", "cached": false}
```

**Step 4. A finding cites one sentence, and the support check runs.**
A knowledge claim "PMJJBY gives ₹2 lakh cover for ₹436 a year" cites `ref:R1/3#s1` and `ref:R1/3#s2`. T6 calls `verify_support` on those two sentences; each comes back `yes`, so the claim is accepted. A `partly` or `no` sends the claim back to the investigator with the reason.

## 4. Operations

### 4.1 `lookup`
**Input:** `question` (one precise question), `kind` (`rule` · `eligibility` · `price_or_plan` · `product_type` · `regulator_list` · `institution` · `rate`), `entity` (optional), `need` (one line, for the log and the auditor). The run's send date is added by the runtime.
**Output:** `ref_id`, `status`, `kind`, `summary` (1–3 sentences, each a copy of a usable sentence's facts), `sentences[]` (§3: `sid`, `text`, `citations[]` with `url`, `title`, `cited_text`, `source_type`, `in_results`; `numbers_ok`; `usable`), `unusable[]` with reasons, `queries[]`, `fetched_at`, `valid_until`, `model`, `cached`.

### 4.2 `get_ref`
**Input:** `ref_id` or a sentence ID (`ref:…#sN`). **Output:** the stored lookup or sentence, unchanged. Used by T6, the auditor and the writer.

### 4.3 `verify_support` (R7)
**Input:** sentence IDs (`ref:…#sN`) that a claim cites, and the claim's text. **Output:** per sentence `yes` · `partly` · `no`, with a one-line reason. Cached per (sentence, claim text). Called by T6 for every knowledge claim; only `yes` counts.

## 5. How a lookup works

1. **Privacy check (code), before anything is sent:** reject a question containing a run of 6+ digits, a phone number, an email address, or any name in T1's per-user name list. A state or city is allowed only when the rule depends on it (traffic and property rules).
2. **Cache check (code):** key = normalised question + kind + entity. A stored lookup that is still within `valid_until` is returned with `cached: true`.
3. **Step 1 (LLM + web search):** the lookup prompt (§9) asks for short plain sentences, one fact each, from pages found in this search only, official sources first, and the exact phrase "Sources disagree:" if they do, or "Not found." if nothing was found. **No JSON is asked for:** the API attaches citations only to plain text.
4. **Citation checks (code), per sentence:**
   - every citation's URL must be in this lookup's search results (`in_results`);
   - every number in the sentence (2+ digits) must appear in its quoted text (`numbers_ok`), after removing commas;
   - `usable` = at least one citation with `in_results` and `numbers_ok`.
5. **Source type (code)** of each citation, from a reviewed list:
   - `government`: regulator and government domains (`*.gov.in`, `*.nic.in`, `rbi.org.in`, `npci.org.in`, `pfrda.org.in` and the others in the reviewed list);
   - `institution`: a domain in the institution directory (`institution_keys_v1.jsonl` domain keys, Brief C) for the entity asked about;
   - `news`: a reviewed list of news domains;
   - `aggregator`: everything else.
6. **Status (code):**

| Kind | `found` needs at least one usable sentence from |
|---|---|
| `rule`, `eligibility`, `rate`, `product_type` | government or institution |
| `regulator_list` | government |
| `price_or_plan` | the institution itself |
| `institution` | government or the institution itself |

   Otherwise `unsure` (the usable sentences stay, for the log; the investigator may not state them as fact). `not_found` when the model wrote "Not found." and no sentence is usable. A "Sources disagree:" sentence adds `conflict: true`, and the finding must say so or ask.
7. **Store** the lookup in the shared cache and the lookup log (00_SYSTEM §8), with `valid_until`: prices and plans 30 days, regulator lists 30 days, rules and eligibility 180 days, institutions 180 days (NOT TESTED; adjust from the log).

## 6. Rules

1. **Citations come only from the API.** The model never writes a URL or a quote into T4's output; code copies them from the API's citations.
2. **Status is set by code** (§5.6), never by the model.
3. **A knowledge claim cites sentence IDs** (`ref:…#sN`), and every cited sentence must be usable, `found`-status, and pass `verify_support`.
4. **No personal data in any question** (§5.1).
5. **Same question, same answer** until `valid_until` (P12).
5a. **Data in user messages is not a source** (A7): a lender's SMS saying it is "RBI registered" is checked with a lookup against the RBI list, not believed.
5b. **Eligibility:** the usable sentences state the conditions as the source does; checking them against the user's facts is Tier 0's job, not T4's.
6. **Trace event per call**, with the question, queries, cost and status.

## 7. How to build

- One function per operation; the lookup is two parts: the API call (step 1 with the web search tool), then pure code for §5.4–5.7.
- Read citations from the response's text blocks (`citations[]` of type `web_search_result_location`: `url`, `title`, `cited_text`); read the result URLs from the `web_search_tool_result` blocks.
- The cache is shared across users (questions carry no personal data).
- **Model:** `claude-sonnet-5-5` for `lookup` (decided 20 Dec, §11); `verify_support` on a small model (Haiku), to be confirmed on the gold set (§10 test 9).
- **Reference implementation:** `build/agent_v2/spike/t4_replay.py` does steps 3–6 (citations, in-results check, a rough source-type rule, status) and is a guide. Do not copy its second step (a forced tool call to fill a schema): it failed (§11).

## 8. Edge cases

| Case | Handling |
|---|---|
| A sentence with no citation | never usable; listed in `unusable` |
| A citation whose URL wasn't in the search results | not counted (`in_results: false`) |
| A number in the sentence not in the quoted text (e.g. "₹2 lakh" vs "2,00,000") | not usable; the model can be asked again to quote the page's form |
| Only aggregator sources | `unsure`; the investigator may ask the user or say it couldn't confirm |
| The model finds nothing | `not_found` |
| Search or API error | `{error, reason}`; the investigator continues without the fact |
| A question with personal data | rejected before sending: `{error: "personal_data_in_question"}` |

## 9. The lookup prompt (step 1)

Owned by Anvesh + Claude; versioned. Current text:

> You answer one factual question about Indian finance, telecom, insurance or government services, using web search. Answer only from pages you find in this search, never from memory. Prefer, in this order: the regulator or government (rbi.org.in, irdai.gov.in, sebi.gov.in, npci.org.in, *.gov.in), the institution's own site, then aggregators or news. Write the answer as short plain sentences, one fact per sentence. No JSON, no tables, no headings. If the sources disagree, write one sentence starting "Sources disagree:". If you could not find it, write "Not found." and why. Say the date of each source when the page shows it.

## 10. Acceptance tests

| # | Test | Pass when | Today |
|---|---|---|---|
| 1 | Replay of the 9 spike questions (measured 20 Dec, `runs/t4_replay_20261220_190111`) | ≥ 8 of 9 `found` with Sonnet | VALIDATED: Sonnet 8/9, Haiku 6/9 (spike handling: 1/9) |
| 2 | Citations outside the search results | 0 | VALIDATED: 0 of 193 cited sentences |
| 3 | Number check | sentences whose numbers aren't in the quoted text are not usable | VALIDATED as a rule; Sonnet passed it on 71% of cited sentences with numbers, Haiku 89% |
| 4 | The Sixdis question (what company is it) | `unsure` unless the company's own site or a government page is found | VALIDATED: `unsure` for both models (aggregators only) |
| 5 | Privacy: questions with a 10-digit phone number, a 12-digit number, a name from the name list | rejected before sending | to build |
| 6 | Cache: the same question twice within `valid_until` | second answer identical, `cached: true`, no API call | to build |
| 7 | `verify_support` on made-up pairs: a quote that supports, one that partly supports, one that contradicts | `yes` / `partly` / `no` | to build |
| 8 | Status by kind: an aggregator-only price | `unsure` | to build |
| 9a | Carried from the 19 Dec draft: SBI personal gold-loan minimum; is SBI Life Smart Fortune Builder a ULIP; Airtel's cheapest 28-day prepaid plan as of the run date; is Exness on RBI's Alert List; PM SVANidhi eligibility | each `found` from sbi.co.in / the insurer or a regulator filing / airtel.in / rbi.org.in / a government portal, with usable sentences | to build (part of the gold set) |
| 9b | A made-up scheme | `not_found`; no invented answer | to build |
| 9c | A faked citation (the test harness edits a `cited_text` or adds a URL not in the results) | that sentence not usable | to build |
| 9 | **Gold set (R8):** about 30 questions with known answers and official sources, drawn from the expert insights that needed outside knowledge and the audit's knowledge errors (ULIP vs savings plan; SBI's gold-loan minimum; Airtel's cheapest plan; PMJJBY terms; the RBI digital-lending cooling-off period…) | found rate, wrong-answer rate (target 0), `verify_support` agreement with a person; scored now and after every prompt or model change | to build |

## 11. Decided (20 Dec 2026)

| # | Decision | Evidence |
|---|---|---|
| R1′ | Plain-sentence answers with API-attached citations; **no schema-filling step** | Spike: asking for JSON switched citations off (0 captured) and 5 of 7 real answers were lost to parsing. Replay: a forced schema step returned nothing for Sonnet on 9/9 questions and looped on 2 Haiku questions (over 4,000 "conditions") |
| R2 | Citation checks by code: in the search results; numbers in the quoted text | 0 of 193 citations came from outside the results |
| R3 | Status by code from the kind and source type | the model claimed "found" on a Haiku answer backed only by aggregators (the Sixdis question) |
| R3a | Source types from a reviewed domain list plus the institution directory's domains | the replay's word-match rule is too rough for production |
| R4 | Privacy check on every question | spike: no personal data in 9 questions, but it relied on the prompt alone |
| R5 | Shared cache by question, kind and entity until `valid_until` | decided 19 Dec (v2 registry builds itself); same answer on rerun |
| R6 | `valid_until` defaults: prices and regulator lists 30 days, rules and institutions 180 days | NOT TESTED |
| R7 | `verify_support` on every T4 sentence a finding uses; only `yes` counts | industry practice: Google attaches a support score to each citation; even the best models lack full citation support about half the time on long answers (ALCE) |
| R8 | A gold set of about 30 questions, scored now and after every change | ALCE-style citation precision and recall; no T4 gold set exists today |
| Model | Sonnet for `lookup` | replay: Sonnet 8/9 found vs Haiku 6/9; $0.16 vs $0.07 per lookup (about $1.10 vs $0.50 a run at 7 lookups), reduced by the shared cache |

## 12. Dependencies and scope

- **Depends on:** the LLM provider's web search tool and citations; T1's per-user name list (privacy check); the institution directory's domain keys (Brief C); T6 (calls `verify_support`).
- **Out of scope for v1:** a pre-built reference registry (v2; the cache becomes it); fetching and storing full pages; non-English sources beyond what search returns. **Next after v1:** the RBI lists (banks, NBFCs, digital lending apps, Alert List) and the TRAI header list fetched as whole documents and cached, since many lookups hit them (backlog item 37).
- **Principles:** P6 (found / unsure / not found) · P7 (code checks the model) · P9 (every fact traceable to a quoted source) · P12 (cache) · P13 (no personal data out) · A2 · A7.
