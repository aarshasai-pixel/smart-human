# T3 · Calculators: dev handover spec

**Status:** closed 20 Dec 2026, ready to build (v2; replaces the 19 Dec draft and `T3_review_notes_2026-12-20.md`) · **Built by:** devs · **Accepted by:** Anvesh + Claude · **Capability:** C11 · **Wave:** 1
**Read first:** `00_SYSTEM_v1.md` (rule A1, Claim §5.5, IDs §5.1), `T1_raw_evidence_query.md`, `T2_profile_memory_read.md`
**Examples use made-up data unless marked as measured.**

---

## 1. T3 in one paragraph

T3 is the agent's calculator box: **pure code** that computes every derived number (costs, rates, payoffs, savings, shares, calendars, trends). The LLM never does arithmetic (A1). It picks a calculator and gives inputs; each input is either a number **with the ID of the item it came from** (code checks the item really contains it) or a **filter** that code uses to pull every matching transaction itself. T3 returns the result under a `calc:` ID, with its formula and assumptions, and the finding quotes that ID.

**Why:** in Anushka's audit, 21–27% of issues per user were the wrong arithmetic model (the APR used where the running rate was needed; payoff without accrued interest; collateral value in the wrong direction), and over-time claims failed 47% of the time. In the spike (13WF), the treadmill number rested on 3 repayments the model picked by hand.

## 2. What is expected of it

| T3 must | So that |
|---|---|
| Compute every derived number, with formula and assumptions | the LLM never calculates (A1) |
| Check that every cited input is really in its source | no invented or mistyped inputs (P7) |
| Pull transaction lists itself, from a filter | no hand-picked samples (spike: 3 of 26 repayments) |
| Show the chance level next to any "within N days" result | a coincidence is never presented as a pattern |
| Refuse rather than guess when inputs are missing or inconsistent | no silent wrong answers |
| Give the same result for the same inputs, versioned | reproducible (P12) |

## 3. A worked example

Made-up user **TEST01**. The investigator suspects new app loans are paying old ones.

**Step 1. Flow of loan money, from a filter (code pulls the rows).**
```json
calc("loan_flow", {"from": "2026-07", "to": "2026-10"})
→ {"calc_id": "calc:R1/14", "calculator": "loan_flow", "version": 1,
   "result": {"months": [
       {"month": "2026-07", "new_loans_in": 39500, "repaid_out": 143327, "rows_in": 2, "rows_out": 41},
       {"month": "2026-08", "new_loans_in": 25500, "repaid_out": 90252, "rows_in": 1, "rows_out": 29}, "…"],
     "totals": {"new_loans_in": 120394, "repaid_out": 378261, "share_funded_by_new_loans": 0.32}, "unit": "INR"},
   "inputs": {"ledger": "events_txn_dedup (copies removed)", "rows_used": ["txn:…", "… all 126 rows …"]},
   "formula": "per month: sum of loan payouts in ÷ sum of loan repayments out",
   "warnings": [], "timing_view": {"window_days": 7, "share_within_window": 0.71, "chance_level": 0.68,
                                   "note": "not above chance: do not use timing as evidence"}}
```
The finding can say "July to October: ₹1.20L of new loans against ₹3.78L of repayments" and cite `calc:R1/14`. The timing view is shown but marked "not above chance", so it can't be used as proof.

**Step 2. The cost of one short loan, from cited inputs.**
```json
calc("short_loan_cost", {"net_received": {"value": 25500, "source": "doc:ea63…#p8"},
                         "total_repay": {"value": 36300, "source": "email:1a18…"},
                         "days": {"value": 21, "source": "email:1a18…"}})
→ {"calc_id": "calc:R1/15", "result": {"cost": 10800, "simple_yearly_rate": 7.36, "unit": "INR, rate per year (simple)"},
   "formula": "(repay − received) ÷ received × 365 ÷ days", "assumptions": ["simple rate, not compounded"]}
```

**Step 3. Which debt to clear first.**
```json
calc("cheapest_money_order", {"debts": [{"name": "app loan A", "yearly_rate": {"value": 7.36, "source": "calc:R1/15"}},
                                        {"name": "card", "yearly_rate": {"value": 0.42, "source": "ref:7"}}]})
→ {"calc_id": "calc:R1/16", "result": {"order": ["app loan A (736% simple)", "card (42%)"]}}
```

**Step 4. The 1st–10th crunch.**
```json
calc("cash_calendar", {"month": "2026-11"})
→ {"calc_id": "calc:R1/17", "result": {"days": [{"day": 4, "dues": 8104, "items": ["EMI, proven cycle"]}, "…"],
   "crunch": {"from_day": 1, "to_day": 10, "dues": 31400, "expected_in": 12000, "shortfall": 19400}},
   "warnings": ["expected money in is the median of the user's own days 1–10 over the last 6 months"]}
```

## 4. Two kinds of input

| Kind | When | How it is checked |
|---|---|---|
| **Cited number:** `{"value": 25500, "source": "<ID>"}` | single figures (an amount received, a rate, a limit) | code opens the source (T1 `get`, T2 `profile_fact`, another `calc:`) and confirms the number is in it; otherwise the call is rejected |
| **Ledger filter:** `{"direction": "debit", "payee_type": "lender", "from": "2026-10", "to": "2026-10"}` | anything that needs a list of transactions (sums, flows, cycles, calendars, unusual months) | code pulls **every** matching row from the de-duplicated ledger and lists the row IDs it used; the LLM never types a list of transactions |

**The ledger in v1:** `runs/smart-human/auto/<user>/phase3/events_txn_dedup.jsonl`, rows marked `dup_of` removed; fields `event_id`, `event_at`, `amount`, `direction`, `counterparty_category` (payee type), `entity`, `lender`. Rows are cited as `txn:<event_id>` (new ID prefix, added to 00_SYSTEM §5.1). **v3:** the N5B ledger view (rows from N5A's `n5a3/` outputs); same filter fields, same interface.

## 5. The library for v1

**Existing (`build/smart-human/agent/lib/calc.py`), audit tests pass (§10):** `days_between`, `age_at_send`, `monthly_rate_from_emi`, `apr_from_cashflows`, `short_loan_cost` (relabelled: simple yearly rate), `remaining_emis`, `payoff_amount`, `interest_saved_by_prepaying`, `collateral_after_margin_call`, `plan_cost_per_28_days`, `yearly_saving_switching`, `savings_gap`, `sweep_fd_gain`, `total_with_gst`, `base_from_gst_inclusive`, `share`.

**To build:**

| Calculator | Input | Answers | Notes |
|---|---|---|---|
| `sum_evidence` | ledger filter, or cited IDs | sum of amounts, with every row used | replaces the spike's `sum` |
| `fees_total` | ledger filter + fee kind | fees of a kind over a period | |
| `utilisation` | cited balance and limit per card | balance ÷ limit, per card and overall | |
| `cheapest_money_order` | cited yearly rates (from `calc:` or `ref:`) | debts ordered by real yearly cost | for "pay the dearest first" (D4) |
| `loan_flow` | period | per month: loan payouts in vs loan repayments out, share funded by new loans; plus the timing view with its chance level | **replaces `funded_by_new_loans_share`** (P2) |
| `proven_cycle` | ledger filter for one payment stream | whether it recurs on a fixed cycle, and the next date | needs ≥ 3 past dates on the same cycle; else `not_proven` |
| `cash_calendar` | month | day-by-day dues (proven cycles only) against expected money in; flags the crunch | expected money in = the user's own median for those days over the last 6 months |
| `balance_shortfall` | cited balance and next debit | whether the balance covers the debit | (1LkC: ₹2,105 against a ₹4,597 EMI) |
| `unusual_months` | category (or all) | months ranked by ₹ above the user's own median for that category, with ≥ 3 months of history and a ₹1,000 floor | **replaces `median_change`** (P3): a ranking, never a yes/no |
| `money_at_stake` | one or more `calc:` results | a finding's money at stake per year | |

New calculators are added only by review (candidates log → validation gate), never by the LLM during a run.

## 6. Result shape

`calc_id`, `calculator`, `version`, `inputs[]` (value, unit, source ID; or the filter and every row ID used), `result` (values with units), `formula`, `assumptions[]`, `warnings[]`. `calc_list` returns every calculator with its inputs, formula and assumptions.

## 7. Rules

1. **Inputs are cited or filtered** (§4). An uncited number is rejected; a list of transactions typed by the LLM is rejected.
2. **One formula per calculator**, written down, with its assumptions.
3. **Refuse rather than guess:** missing or inconsistent inputs return `{error, reason}` (e.g. EMI × months less than the amount received; fewer than 3 dates for a cycle).
4. **Timing views always carry their chance level:** the share of all days in the period that fall within the window after an event. A finding may use timing as evidence only when the observed share is clearly above chance (rule for the auditor: at least 15 points above).
5. **Short-loan rates are simple yearly rates**, labelled "(simple)"; never compounded.
6. **Rounding** only in the result: ₹ to the rupee, rates to one decimal place.
7. **Deterministic and versioned:** a changed formula gets a new version; old `calc:` IDs keep theirs (P12).
8. **Trace event per call.**

## 8. How to build

- A plain function library with a thin tool layer: validate cited inputs against their sources (T1 `get`, T2 `profile_fact`, stored `calc:`), or run the filter against the ledger; run the function; store the result under a `calc:` ID for the run; return it.
- Start from `calc.py` (keep its functions and their formulas); add §5's new calculators.
- The writer and the auditor read results by `calc:` ID; neither recomputes.
- **Reference:** `build/agent_v2/spike/tools.py` (`calc`, `CALCS`) shows input checking on 13WF but lets the LLM pass lists (`funded_by_new_loans_share`, `sum`), has no ledger filter, and has no chance level. Use it as a guide, not as the build.

## 9. Edge cases

| Case | Handling |
|---|---|
| Fee deducted at disbursal vs added to EMI | rate calculators take `amount_received` separately from `amount_sanctioned` |
| Loan terms partly known (no tenure) | return what can be computed, with `warnings`; never invent the missing term |
| Cycle with gaps or shifting dates | `proven_cycle` returns `not_proven`; the finding says "check the app" instead of a date |
| Ledger has no loan payouts in the period | `loan_flow` returns `warnings: ["loan payouts not captured in the ledger"]` and no share |
| Fewer than 3 months of history | `unusual_months` returns `not_enough_history` |
| Currency other than ₹ | rejected in v1 |
| Negative or zero inputs where impossible | rejected |

## 10. Acceptance tests

**Audit regression** (expected values from `claude/instinct-smart-human-audit-review-2026-11-13.md` §1). Run against today's `calc.py` on 20 Dec: all pass.

| # | Case | Expected | Today |
|---|---|---|---|
| 1 | Gold margin call: outstanding ₹74,750, max LTV 85% | value **below** ₹87,941 | VALIDATED |
| 2 | KreditBee: ₹28,000 received, 9 EMIs of ₹3,484 | ≈ 2.33% a month (≈ 27.9% a year) | VALIDATED |
| 3 | KreditBee payoff for the last 2 EMIs | ≈ ₹6,732 | VALIDATED |
| 4 | KreditBee: prepaying **one EMI** (principal ≈ ₹3,405) one month early | ≈ ₹79 saved (on the full ₹6,732 the same formula gives ₹157) | VALIDATED |
| 5 | JioHome ₹352.82 including 18% GST | base ₹299.00 | VALIDATED |
| 6 | Jio ₹198 / 14 days vs ₹349 / 28 days | ₹396 vs ₹349 per 28 days; ≈ ₹613 a year saving | VALIDATED |
| 7 | Short loan ₹25,500 → ₹36,300 in 21 days | cost ₹10,800; 736% a year, labelled simple | VALIDATED (label to add) |
| 8 | 1LkC: balance ₹2,104.83, EMI ₹4,597 | shortfall ₹2,492 | to build |

**New behaviour:**

| # | Case | Expected | Today |
|---|---|---|---|
| 9 | Input cited to an item that doesn't contain the number | rejected | VALIDATED in the spike |
| 10 | The LLM passes a list of transactions | rejected; asked for a filter | to build |
| 11 | 13WF, ledger filter: lender repayments, Oct 2026 | 26 rows, ₹75,607, every row ID listed (measured 20 Dec) | to build |
| 12 | `loan_flow` timing view, made-up: 4 payouts in a 31-day month, 7-day window | chance level ≈ 45%; a share near chance is flagged "not above chance" | to build |
| 13 | `loan_flow` on 13WF today | `warnings: loan payouts not captured`: today's ledger records ₹11–₹145 a month of loan payouts in most of Apr–Oct 2026 while emails show ₹14,994–₹25,500 payouts (measured) | **FAILS TODAY** (by design: warns until N5A v3's disbursals feed the ledger) |
| 14 | `unusual_months` on made-up data | months ranked by ₹ above median; same order on rerun; nothing returned with < 3 months | to build |
| 15 | `proven_cycle` with 2 past dates / 4 dates on the 4th–5th | `not_proven` / proven with next date | to build |
| 16 | `cash_calendar` on made-up data with 3 proven dues in days 1–10 | the crunch window and shortfall as computed by hand | to build |
| 17 | Every calculator | unit tests on made-up values; rerun gives identical results | to build |

## 11. Decided (20 Dec 2026)

| # | Decision | Evidence (13WF, measured) |
|---|---|---|
| P1 | Transaction lists come from code, via a ledger filter; the LLM never types them | Opus's treadmill calc used 3 repayments (₹39,020); the de-duplicated ledger has 26 lender repayments in Oct (₹75,607); one repayment was 73% of Opus's total |
| P2 | `loan_flow` (monthly payouts in vs repayments out) replaces `funded_by_new_loans_share`; the timing view stays, always with its chance level | with Opus's own 4 October payouts, a random day falls within 7 days after one 45% of the time (11 days: 65%); 7 and 11 days both gave 85% |
| P3 | `unusual_months` (a ranking) replaces `median_change` (yes/no) | the 1.5× rule flagged 95 category-months in 15 months (71 at ≥ ₹5,000) |
| P4 | Build `cash_calendar` and `proven_cycle` | the 1st–10th crunch was missed by all three spike runs |
| P5 | Defaults: 7-day timing window (with chance level), ₹1,000 floor for the ranking | NOT TESTED until the ledger has real loan payouts |
| P6 | Short-loan rates labelled "simple yearly rate", never compounded | compounding a 21-day loan gives a meaningless five-digit percentage |

## 12. Dependencies and scope

- **Depends on:** T1 and T2 (to check cited inputs); the de-duplicated ledger (v1: the pipeline's `events_txn_dedup.jsonl`; v3: N5B, with loan payouts from N5A S8); `00_SYSTEM_v1.md` §5.1 for the `txn:` prefix.
- **Out of scope for v1:** market-rate lookups inside calculators (rates come in as cited inputs, from T4); tax beyond GST; investment projections.
- **Principles:** P1 (one library) · P2 (general formulas, tests on made-up values) · P7 (code checks inputs) · P8 (every row used is listed) · P9 (traceable) · P12 (deterministic, versioned) · A1.
