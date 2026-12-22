# W2-02 · Area discovery: dev handover spec

**Status:** closed 20 Dec 2026, ready to build (v2; replaces the 20 Dec draft and Brief F) · **Built by:** devs · **Accepted by:** Anvesh + Claude · **Step:** 2 of the deep run
**Read first:** `00_SYSTEM_v1.md` (§5.4 AreaMap), `W2_01_run_prep.md`, `T1_raw_evidence_query.md`
**Rules table:** `build/agent/config/area_rules_v1.json` (copy in `build/agent_v2/config/`). **Reference code:** `area_map_reference.py` beside it.
**Examples use made-up data unless marked as measured.**

---

## 1. Area discovery in one paragraph

Before the investigator starts, area discovery sorts every item of the user's data (SMS, email, documents, bureau and app records) into **areas of life** (telecom, house tax, insurance, loans, savings… 34 in all) and hands the agent a one-page **AreaMap**: for each area, whether it has something, how much, and a few samples. It is **pure code, with no LLM**, and it does **not label messages again**: it looks up labels the pipeline already wrote, then a reviewed word list. The AreaMap is the investigator's starting brief and the **coverage contract**: every area with signal must end with a finding, a "checked, nothing" that says what was searched, or a question.

**Why:** in the spike, Haiku run 1 skipped about 20 areas and called them "checked"; all three runs missed house tax and Jar because nothing pointed the agent at them (13WF). 46% of expert insights needed raw data the profile doesn't model.

## 2. What is expected of it

| It must | So that |
|---|---|
| Put every item in exactly one of: one or more areas, `noise`, or `unmapped` | nothing is dropped silently (A8) |
| Say for each area whether it has a **fact**, only **offers**, or nothing | the agent knows which areas it must close |
| Give a few **samples** per area, one per kind of message first | a rare important message isn't buried under 1,000 reminders |
| Hand `unmapped` to the agent as an area of its own, with samples | gaps are looked at, not hidden |
| Carry each area's **search words** | the agent searches sharply (labels first, words second) |
| Use no LLM and give the same AreaMap on a rerun | cheap, checkable (P12) |

## 3. A worked example

Made-up user **TEST01**. Four of their messages go through the lookups (§5):

| Message (labels from the pipeline) | Lookup that decides | Result |
|---|---|---|
| sender type `govt_tax`, message type `bill_generated`: "Your house bill for House ID …9157 is ₹5,008" | 2b sender type | **govt_tax**, fact |
| sender type `bank`, message type `mandate_upcoming`: "₹10 will be debited tomorrow for your gold savings autopay" | 1 message type | **mandates_subscriptions**, fact |
| sender type `lender`, message type `promo`: "Get a gold loan at 0.9% a month" | 2a pair (lender, promo) → costly_loan; word "gold loan" adds **gold_loan** | **costly_loan + gold_loan**, offer |
| sender type `bank`, message type `debit`, no payee type: "₹2,000 debited from a/c …4417" | none | **unmapped** (money, payee unknown) |

The AreaMap the investigator receives:
```
AreaMap · TEST01 · cut-off 2026-11-04
area                    status       items  with ₹  dates             samples
govt_tax                has_signal   12     12      2025-10 → 2026-10  sms:…7731, sms:…8102 (+3)
mandates_subscriptions  has_signal   324    324     2025-08 → 2026-11  5 samples, one per kind
gold_loan               promo_only   40     0       …                  "checked, nothing" allowed: only offers
credit_overdue          partial      —      —       —                  bureau report missing → ask, don't conclude
education               no_data      0
unmapped                —            1,575  716     …                  label gap 380 · money, payee unknown 1,195 · 10 samples
words: govt_tax → property tax, house tax, nagar nigam, nagar palika, jal kar, water tax, house id, income tax, itr, tds …
```

## 4. Inputs

| Input | v1 source | Used fields |
|---|---|---|
| Labelled messages | `runs/smart-human/auto/<user>/phase2/labelled_messages.jsonl`, joined to `phase0/messages.jsonl` | `entity_type` (sender type), `type` (message type), `direction`, `counterparty_category` (payee type), `amount`, text |
| Bureau, app records, document pages | run prep's T1 index (W2-01) | record type, document type |
| `missing_sources[]` | run prep | which sources are missing |
| Profile | T2 (`profile_v1.json`) | which areas the profile models (profile join) |
| Rules | `area_rules_v1.json` | every table below |

v3 later: the same steps on v3 labels (66 institution types from S1, N4 kinds, N7 categories); only the rules file changes (§11).

## 5. The mapping: four lookups, in order

Every item goes down this list; the first lookup that decides wins.

| Step | Rule | Example | Rows (v1) |
|---|---|---|---|
| 0 | **Noise types** (`otp`, `wallet_topup`, `order_update`) → `noise` | OTP | 3 |
| 1 | **Message type → area**, whatever the sender | `emi_overdue` → credit_overdue + due_soon; `mandate_upcoming` → mandates_subscriptions; `recharge_due` → telecom | 21 |
| 2a | **Sender type + message type pair** | (bank, `balance_alert`) → bank_fees; (lender, `promo`) → costly_loan; (bank, `promo`) → noise | 13 |
| — | Bills from a sender with no area of its own → due_soon | `bill_generated` from a bank | 3 |
| 3 | **Payee type of a money message** | debit to `medical` → health; credit from `person` → people_flows + income + business_income | 23 |
| 2b | **Sender type → area** | `telecom` → telecom; `govt_tax` → govt_tax; `govt_alert` → scams_fraud | 24 |
| 4 | **Words** (only if nothing above decided, or the item is an offer from an unknown sender): the area of the most specific classify-word found, at most 2 areas | "electricity bill" → utilities; "nagar nigam" → govt_tax | 203 words |
| + | **Word-only areas added:** if an item already has an area from labels and contains a classify-word of an area labels never reach (gold_loan, savings, govt_tax, utilities, vehicle_legal, health, education, rentals, trading_platforms, rewards, scams_fraud, account_freeze, bank_limits, income, business_income, employer_contributions), that area is added (at most 1) | a lender promo saying "gold loan" → costly_loan **+ gold_loan** | — |
| end | **Unknown-sender offers** with no area word and no fact word → `noise`; everything else left → `unmapped`, tagged `money_no_payee` (a money message whose payee is unknown) or `label_gap` | — | — |

- A row may give several areas; the item counts in each.
- Every row in the file is generic: no sender, lender, brand or user is named.
- **Why this order:** a message type like "overdue" means the same thing from any sender, so it goes first; the payee beats the sender because a bank sends messages about every area; words come last because labels are more reliable, and they never override a label.

## 6. Fact, offer or noise

- **Offer:** message type `promo`, `loan_offer` or `card_offer`, **unless** the text has a fact word (debited, credited, overdue, bounced, unpaid, outstanding, penalty, rejected, failed, suspended, barred, disconnected, expired, lapsed, due on, due date, amount due, paid, received, generated).
- **Noise:** noise types and noise rows.
- **Fact:** everything else.
- **Why the fact-word override (measured on build users):** messages labelled `promo` from unknown senders often aren't promotions. On one build user, 1,063 of 1,298 such messages carry fact words (bank debit and card-use alerts).

## 7. Status per area

| Status | Rule | The investigator must |
|---|---|---|
| `has_signal` | at least one fact item | investigate; end with a finding or "checked, nothing" saying what it searched |
| `promo_only` | only offers | may end "checked, nothing" with that reason |
| `partial` | a source the area needs is in `missing_sources[]` (e.g. credit areas without a bureau report) | ask, not conclude |
| `no_data` | nothing | nothing; recorded |

Derived areas (`unusual_month`, `synthesis`, `praise`) get no items; the investigator covers them from other areas and calculators.

## 8. Samples

5 per area (10 for `unmapped`): first one per distinct template (message type × sender type), then newest, oldest, and different senders; facts and items with amounts before offers. IDs only; the agent reads them with T1 `get`.

## 9. Search words per area

Each area carries two reviewed word lists in `area_rules_v1.json`:

| List | Used for | v1 size | How chosen |
|---|---|---|---|
| `lookup_4_words_classify` | lookup 4 and word-only areas (§5) | 203 words | specific phrases only; candidates mined from the 7 build users' label-mapped messages and from domain sources; kept if they don't hit boilerplate (share of hits in noise) |
| `word_guide` | shown in the AreaMap as search hints, with T1 `facets` | 282 words | the classify list plus broader words that are good search terms but too loose to classify (e.g. "salary", "kyc") |

- **No sender, lender or brand names** (those are found through labels and T1 `facets`). Allowed: regulator, scheme and bureau names that are concepts in India (EPFO, ESIC, PMJJBY, CIBIL, Parivahan, Sanchar Saathi).
- **Research behind non-English and official terms:** Nagar Nigam house tax is the municipal property tax ([Bajaj Finserv](https://bajajfinserv.in/know-about-house-tax-nagar-nigam)); e-challans come by SMS through the Parivahan system ([Autocar India](https://www.autocarindia.com/auto-features/how-to-check-and-pay-e-challan-online-and-what-happens-if-you-dont-pay-441218)); ECS/NACH returns are bounces mostly for insufficient funds ([Bank of Baroda](https://bankofbaroda.bank.in/banking-mantra/digital/articles/ecs-nach-return-charges)); EPFO sends SMS on monthly PF contribution credits ([EPFO press release](https://www.epfindia.gov.in/site_docs/PDFs/EPFO_PRESS_RELEASES/PressRelease_25042018.pdf)).
- **Words removed because the data showed them misleading** (build users): "toll" (4,215 hits, mostly "toll free"), "do not share" (12,194, mostly OTP footers), "credit card" (6,636, mostly promotions), "dispute" (1,400, footers), "business" (4,307, wallet promotions), "charges" (5,123), "policy" (3,586).
- **Changes go through review** (Anvesh or Anushka); a word that would have caught a miss is added with the miss as its evidence.

## 10. Output: AreaMap

Per area (plus `unmapped`): `area`, `status`, `evidence_count`, `amount_count` (items with a ₹ figure), `fact_vs_offer` (counts), `date_range`, `senders[]` (sender types and top entities), `sample_ids[]`, `required_sources`, `in_profile`, `profile_facts[]`, `search_words[]`, plus `person_tags` and `checker_findings[]` filled later in the run. `unmapped` also carries `label_gap` and `money_no_payee` counts.

Trace report, e.g.: "31 areas: 26 with signal, 1 offers only, 2 partial, 2 no data; unmapped 1,575 (label gap 380, money with unknown payee 1,195)".

**Coverage contract:** every `has_signal` area, `unmapped` if it holds facts, and every `partial` area (as a question) ends with a finding, a "checked, nothing" with what was searched, or a question. The coverage check (node 7) enforces it.

## 11. How to build

- Load `area_rules_v1.json`; implement §5–§8 exactly; read nothing else for rules. `area_map_reference.py` shows the mapping (`label_area`, `area_of`) and is a guide, not the build.
- Write each item's areas back to the T1 index (`area` field), so T1's `area` filter and `facets(by: area)` work.
- Count, sample, set statuses, join the profile (`in_profile`, `profile_facts[]` from T2's outline).
- v3 switch: a new rules file on v3 labels (institution types, N4 kinds, N7 categories); the code does not change.

## 12. Measured (20 Dec 2026)

Rules and words were built on 7 users (0QgC, 0jGg, 1LkC, 1NCv, CbI1, P8aD, YG4u; 72,743 messages) and tested on 13WF and 1Ztq, held out. None is a profile v3 sealed user. Only counts and word frequencies were read out; no message text was printed.

| User | Messages | Label gap | Money, payee unknown | Areas with signal | Offers only |
|---|---|---|---|---|---|
| 0QgC | 2,987 | 4.4% | 1.2% | 23 | credit_cards |
| 0jGg | 2,148 | 11.7% | 15.8% | 21 | savings |
| 1LkC | 4,641 | 4.4% | 42.0% | 23 | 4 areas |
| 1NCv | 5,844 | 12.0% | 8.5% | 28 | 2 areas |
| CbI1 | 26,707 | 4.1% | 4.0% | 30 | — |
| P8aD | 12,682 | 4.0% | 6.1% | 27 | gold_loan, rentals |
| YG4u | 17,734 | 13.7% | 10.5% | 29 | rentals |
| **13WF (test)** | 12,550 | **3.0%** | 2.7% | 28 | rentals |
| **1Ztq (test)** | 10,962 | **15.4%** | 3.2% | 29 | — |

- **Messages with an amount left unmapped for a label reason: 0% on all 9 users.** Every money message gets an area or is `money_no_payee`; that share (0.4%–60% of money messages, 6.2% on 13WF, 10.1% on 1Ztq) is N7's payee gap, not area discovery's.
- **Expert insights (test users):** the areas of all **25** non-derived 13WF insights and all **16** 1Ztq insights have signal, including house tax (govt_tax, 12 bills) and Jar (mandates_subscriptions).
- **Honest note on the test:** the first test run missed two: 13WF business_income and 1Ztq rentals. Two generic fixes followed (money in from people also maps to business_income; rental words added from domain knowledge, without reading 1Ztq's messages). The final numbers above are after those fixes, so the test is no longer fully blind for those two areas.
- **Data-backed rule changes from the draft:** sender type `govt_alert` maps to **scams_fraud** (its messages are Sanchar Saathi / telecom-department fraud campaigns), not govt_tax; wallet credits map to people_flows + income + business_income (the build users' wallet credits are mostly "received" business-app receipts).

## 13. Acceptance tests

Run on 13WF and 1Ztq and on made-up rows. Never tuned on sealed users.

| # | Test | Pass when | Today |
|---|---|---|---|
| 1 | 13WF: telecom, utilities, vehicle_legal, insurance, mandates_subscriptions, govt_tax | all `has_signal` | VALIDATED |
| 2 | 13WF gold_loan | `promo_only` | **FAILS TODAY:** 9 lender messages typed `loan_application` mention a gold loan, so the area has signal. A person should check whether they are real applications or mislabelled promotions; the table follows the labels. |
| 3 | A user with no bureau report | credit areas `partial` | NOT TESTED |
| 4 | 13WF auto-debit notices (including the membership and gold-savings ones) | in mandates_subscriptions | VALIDATED at area level (the gold-savings notices are `mandate_upcoming`, so lookup 1 places them) |
| 5 | Rerun | identical AreaMap | NOT TESTED (code is deterministic by design) |
| 6 | Counts | every item in an area, noise or unmapped; counts add up | NOT TESTED in the build |
| 7 | Unmapped report | label gap and money-no-payee reported separately, every run | design |
| 8 | Expert insight areas, 13WF and 1Ztq | every non-derived insight's area `has_signal` | VALIDATED (25/25, 16/16; see the note in §12) |
| 9 | Made-up rows: one row per lookup step and per edge (unknown-sender promo with and without a fact word; word-only area added to a labelled item) | each lands as §5 says | to build |
| 10 | Spot check | Anvesh or Anushka review 30 rules and 30 words | open |

The old target "unmapped items with an amount < 1%" is replaced by test 7: today's labels can't reach it because of the payee gap, and a target set now would block the node for N7's reason. A target is set after N7 v3.

## 14. Decided (20 Dec 2026)

| # | Decision |
|---|---|
| A1 | A small ordered table on today's labels (84 label rows) plus a reviewed classify-word list; not the full sender type × message type grid of Brief F, and no v3 crosswalk document now |
| A2 | `unmapped` stays its own area, handed to the agent with 10 samples; its two parts reported every run |
| A3 | The "< 1%" target becomes "report it"; target after N7 v3 |
| A4 | Each area carries its reviewed search words |
| A5 | Rebuilt once on v3 labels when they land; code unchanged |
| A6 | Brief F is replaced by this spec and its rules file |
| — | No LLM in this step; samples 5 per area, 10 for unmapped; new areas only through review |

## 15. Open

- `govt_alert` messages are mostly fraud-awareness campaigns; check in review whether any carry tax or scheme facts.
- Test 2 (13WF gold loan): look at the 9 `loan_application` messages.
- Spot check (test 10).

## 16. Deferred to the daily run

Counts on items since the watermark only; the list of changed areas for the investigator's "changes" mode.
